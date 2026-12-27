"""`caokit cleanup`: delete what finished workers left behind, and never any unsaved work.

:func:`plan_cleanup` decides, :func:`apply_cleanup` deletes. A dry run is the plan alone, so the
two cannot disagree, and every folder is looked at again just before it is deleted.
"""

import functools
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path

from .adapters import Runner, default_runner
from .sessions import is_running
from .worktrees import (
    BRANCH_PREFIX,
    Folder,
    current_branch,
    delete_branch,
    list_branches,
    list_folders,
    remove,
)

# Deleting a folder can mean deleting gigabytes of installed packages.
_patient_runner = functools.partial(default_runner, timeout=1800)


class CleanupError(Exception):
    """The request names a folder that does not exist."""


@dataclass
class Plan:
    """What a cleanup would do.

    Attributes:
        folders: Folders to delete.
        branches: Branches to delete, all merged into the current branch.
        kept: What stays, as ``(name, reason)``.
    """

    folders: list[Folder] = field(default_factory=list)
    branches: list[str] = field(default_factory=list)
    kept: list[tuple[str, str]] = field(default_factory=list)


def count(n: int, noun: str, plural: str | None = None) -> str:
    """Return ``1 folder`` or ``2 folders``."""
    return f"{n} {noun if n == 1 else plural or noun + 's'}"


def losses(f: Folder) -> list[str]:
    """Return what deleting ``f`` would lose, in words; empty if every bit of it is committed."""
    out = []
    if not f.readable:
        out.append("broken, can't check for unsaved work")
    if f.unsaved:
        out.append(count(len(f.unsaved), "UNSAVED file"))
    if f.loose:
        out.append("has commits that are on no branch")
    if f.env_files:
        out.append("holds " + ", ".join(f.env_files))
    return out


def _why_kept(f: Folder, discard: bool, runner: Runner) -> str | None:
    """Return why ``f`` must stay, or None if it may be deleted."""
    if f.locked_by_human:
        return f"you locked it: {f.lock or 'no reason given'}"
    if is_running(f.id, runner):
        return "its agent is still running"
    if f.inside:  # not even with `discard`, which names only this folder
        return f"{', '.join(f.inside)} is inside it"
    return None if discard else "; ".join(losses(f)) or None


def _plan_branches(
    repo: Path, staying: Collection[Folder], only: Collection[str], runner: Runner
) -> tuple[list[str], list[tuple[str, str]]]:
    """Return the branches to delete, and the kept ones with a reason.

    Args:
        repo: Project root.
        staying: The folders that are not deleted; their branches stay too.
        only: Terminal IDs whose branches to look at; empty means all.
        runner: Command runner.
    """
    current = current_branch(repo, runner)
    in_use = {current}
    for f in staying:
        in_use |= {f.branch, BRANCH_PREFIX + f.id}
    delete, kept = [], []
    for b in list_branches(repo, runner):
        terminal = b.name.removeprefix(BRANCH_PREFIX)
        if only and terminal not in only:
            continue
        if current is None:  # "merged" would only mean merged into whatever commit is looked at
            why = "no branch is checked out, so git can't tell if it is merged"
        elif b.ahead is None:
            why = "git can't tell if it is merged"
        elif b.ahead:
            why = count(b.ahead, "unmerged commit")
        elif b.name in in_use:
            why = "merged, but in use"
        elif is_running(terminal, runner):
            why = "its agent is still running"
        else:
            delete.append(b.name)
            continue
        kept.append((f"branch {b.name}", why))
    return delete, kept


def plan_cleanup(
    repo: Path,
    only: Collection[str] = (),
    discard: bool = False,
    runner: Runner = default_runner,
) -> Plan:
    """Decide what a cleanup of ``repo`` deletes and what it keeps.

    Args:
        repo: Project root.
        only: Folder IDs to look at; empty means everything.
        discard: Also delete folders with unsaved work or ``.env`` files.
        runner: Command runner (injectable for tests).

    Raises:
        CleanupError: ``only`` names a folder that does not exist.
    """
    plan = Plan()
    folders = list_folders(repo, runner=runner)
    if unknown := sorted(set(only) - {f.id for f in folders}):
        there = ", ".join(f.id for f in folders) or "none"
        raise CleanupError(f"no worker folder {', '.join(unknown)}. Folders: {there}")
    staying = []
    for f in folders:
        chosen = not only or f.id in only
        why = _why_kept(f, discard, runner) if chosen else "not named"
        if why is None:
            plan.folders.append(f)
            continue
        staying.append(f)
        if chosen:
            plan.kept.append((f"folder {f.id}", why))
    plan.branches, kept = _plan_branches(repo, staying, only, runner)
    plan.kept += kept
    return plan


def apply_cleanup(
    repo: Path,
    plan: Plan,
    only: Collection[str] = (),
    discard: bool = False,
    runner: Runner = _patient_runner,
) -> tuple[list[str], list[tuple[str, str]]]:
    """Delete what ``plan`` lists, unless it changed since the plan was made.

    Args:
        repo: Project root.
        plan: The result of :func:`plan_cleanup` for the same ``only`` and ``discard``.
        only: As for the plan.
        discard: As for the plan.
        runner: Command runner (injectable for tests).

    Returns:
        ``(deleted, failed)``: names, and names with the reason they were kept after all.
    """
    deleted: list[str] = []
    failed: list[tuple[str, str]] = []
    for planned in plan.folders:
        name = f"folder {planned.id}"
        now = next(iter(list_folders(repo, {planned.id}, runner)), None)
        if now is None:
            continue  # already gone, which is what was asked for
        why = _why_kept(now, discard, runner)
        if why is None and (now.unsaved, losses(now)) != (planned.unsaved, losses(planned)):
            why = "it changed after it was listed"
        why = why or remove(repo, now, discard, runner)
        if why:
            failed.append((name, why))
        else:
            deleted.append(name)
    still = _plan_branches(repo, list_folders(repo, runner=runner), only, runner)[0]
    for branch in plan.branches:
        ok = branch in still
        why = delete_branch(repo, branch, runner) if ok else "it changed after it was listed"
        if why:
            failed.append((f"branch {branch}", why))
        else:
            deleted.append(f"branch {branch}")
    return deleted, failed
