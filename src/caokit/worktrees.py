"""Per-task git worktrees through CAO's ``use_worktree``.

CAO gives one engineer terminal its own ``git worktree`` at ``<repo>/.cao/worktrees/<terminal-id>``
on branch ``cao/<terminal-id>``, cut from the repo's HEAD. When the terminal is deleted, CAO
force-deletes the folder with everything in it that is not committed. The agents do the
dispatching (see the role files). This module is what caokit itself knows about the folders:
whether a repo can use them, which ones there are, and how to keep CAO from deleting them.
"""

import os
import shutil
import subprocess
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from .adapters import Runner, default_runner

BRANCH_PREFIX = (
    "cao/"  # CAO's own branch naming; see cli_agent_orchestrator.services.worktree_service
)
WORKTREE_SUBDIR = ".cao/worktrees"


# Installed packages: huge, and a ``.env`` file in there is not the user's.
_PACKAGES = {"node_modules", ".venv", "venv"}

_LOCK = "caokit: kept, was on "  # followed by the branch, which `release` detaches


class ProtectError(Exception):
    """A worker's folder could not be protected, so its worker must not be stopped."""


@dataclass(frozen=True)
class Folder:
    """One folder under ``.cao/worktrees``, with what deleting it would lose.

    Attributes:
        id: The folder's name, which is the ID of the terminal it was made for.
        path: Where it is. It may be missing if someone deleted it by hand.
        branch: The branch its work belongs to, also after ``release``. None if unknown.
        lock: Why git refuses to delete it, or None if it is not locked.
        unsaved: Files with changes that are in no commit, new files included.
        ignored: Git-ignored files and folders, which no commit can hold.
        env_files: The git-ignored files that hold settings or secrets by convention (``.env*``).
        inside: Other worktrees that lie inside this folder and would be deleted with it.
        loose: True if its last commit is on no branch, so only this folder keeps it.
        readable: False if git does not know the folder or cannot read it.
    """

    id: str
    path: Path
    branch: str | None = None
    lock: str | None = None
    unsaved: tuple[str, ...] = ()
    ignored: tuple[str, ...] = ()
    env_files: tuple[str, ...] = ()
    inside: tuple[str, ...] = ()
    loose: bool = False
    readable: bool = True

    @property
    def locked_by_human(self) -> bool:
        """True if the lock is not one of caokit's."""
        return self.lock is not None and not self.lock.startswith(_LOCK)


@dataclass(frozen=True)
class Branch:
    """One ``cao/*`` branch. ``ahead`` counts commits HEAD does not have; None if git failed."""

    name: str
    ahead: int | None


@dataclass
class _Entry:
    """One record of ``git worktree list --porcelain``."""

    path: Path
    head: str = ""
    branch: str | None = None
    lock: str | None = None


def _git(runner: Runner, repo: Path, *args: str) -> tuple[int, str]:
    try:
        r = runner(["git", "-C", str(repo), *args])
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    # Leading spaces stay: in `git status` output the first one is a column.
    return r.returncode, ((r.stdout or "") if r.returncode == 0 else (r.stderr or "")).rstrip()


def problems(repo: Path, runner: Runner = default_runner) -> tuple[list[str], list[str]]:
    """Check that ``repo`` can give each engineer a worktree.

    Args:
        repo: Project root.
        runner: Command runner (injectable for tests).

    Returns:
        ``(errors, warnings)``. Errors mean CAO's ``use_worktree`` would fail or lose work;
        warnings are things the human should know first.
    """
    errors: list[str] = []
    warnings: list[str] = []
    code, out = _git(runner, repo, "rev-parse", "--show-toplevel")
    if code != 0:
        return [f"{repo} is not a git repository, so there is nothing to make worktrees from"], []
    if Path(out).resolve() != Path(repo).resolve():
        errors.append(f"{repo} is inside the repository at {out}; run caokit on its root")
    if _git(runner, repo, "rev-parse", "--verify", "HEAD")[0] != 0:
        errors.append("the repository has no commits yet; a worktree is cut from HEAD")
    code, out = _git(runner, repo, "status", "--porcelain", "--untracked-files=no")
    if code == 0 and out:
        warnings.append(
            "uncommitted changes in the main checkout are not in a new worktree "
            "(it starts from the last commit)"
        )
    return errors, warnings


def _entries(repo: Path, runner: Runner) -> list[_Entry]:
    """Return git's own list of worktrees, the main checkout included.

    Raises:
        ProtectError: git could not list them.
    """
    code, out = _git(runner, repo, "worktree", "list", "--porcelain")
    if code != 0:
        raise ProtectError(out)
    found: list[_Entry] = []
    for line in out.splitlines():
        key, _, value = line.partition(" ")
        if key == "worktree":
            found.append(_Entry(Path(value)))
        elif found and key == "HEAD":
            found[-1].head = value
        elif found and key == "branch":
            found[-1].branch = value.removeprefix("refs/heads/")
        elif found and key == "locked":
            found[-1].lock = value
    return found


def _is_caos(path: Path) -> bool:
    return path.parent.as_posix().endswith("/" + WORKTREE_SUBDIR)


def _status(path: Path, runner: Runner) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    """Return the ``(unsaved, ignored)`` files of a checkout, or None if git cannot read it."""
    code, out = _git(
        runner, path, "status", "--porcelain", "-z", "--untracked-files=all", "--ignored=matching"
    )
    if code != 0:
        return None
    unsaved: list[str] = []
    ignored: list[str] = []
    fields = iter(out.split("\0"))
    for field in fields:
        if not field:
            continue
        state, name = field[:2], field[3:]
        (ignored if state == "!!" else unsaved).append(name)
        if "R" in state or "C" in state:
            next(fields, None)  # the old name of a rename follows as its own field
    # `git status` is silent about files marked skip-worktree or assume-unchanged. Whoever marks a
    # file means to edit it, so each one that is there counts as unsaved.
    code, out = _git(runner, path, "ls-files", "-v", "-z")
    if code != 0:
        return None
    for field in out.split("\0"):
        mark, name = field[:1], field[2:]
        if (mark == "S" or mark.islower()) and name not in unsaved and os.path.lexists(path / name):
            unsaved.append(name)
    return tuple(unsaved), tuple(ignored)


def _env_files(path: Path, ignored: Collection[str]) -> tuple[str, ...]:
    """Return the ``.env*`` files among ``ignored``, also those inside an ignored folder."""
    found = []
    for name in ignored:
        if Path(name).name.startswith(".env"):
            found.append(name)
        elif name.endswith("/") and Path(name).name not in _PACKAGES:
            for top, folders, files in os.walk(path / name):
                folders[:] = [d for d in folders if d not in _PACKAGES]
                here = Path(top).relative_to(path)
                found += [(here / f).as_posix() for f in files if f.startswith(".env")]
    return tuple(sorted(found))


def _inside(path: Path, entries: Collection[_Entry]) -> tuple[str, ...]:
    """Return the names of the worktrees that lie inside ``path``."""
    outer = path.resolve()
    return tuple(e.path.name for e in entries if outer in e.path.parents and e.path.exists())


def _is_loose(repo: Path, head: str, runner: Runner) -> bool:
    """Return True unless some branch or tag is known to hold the commit ``head``."""
    refs = ("refs/heads", "refs/remotes", "refs/tags")
    code, out = _git(runner, repo, "for-each-ref", "--count=1", "--contains", head, *refs)
    return code != 0 or not out


def list_folders(
    repo: Path, ids: Collection[str] | None = None, runner: Runner = default_runner
) -> list[Folder]:
    """Return the folders CAO made for workers in ``repo``, sorted by ID.

    Args:
        repo: Project root.
        ids: Only these folders, or all if None.
        runner: Command runner (injectable for tests).

    Returns:
        One entry per folder git knows, plus one for each stray folder it does not.
    """
    try:
        every = _entries(repo, runner)
    except ProtectError:
        every = []
    entries = [e for e in every if _is_caos(e.path)]
    found = {}
    for e in entries:
        if ids is not None and e.path.name not in ids:
            continue
        kept_branch = e.lock.removeprefix(_LOCK) if e.lock and e.lock.startswith(_LOCK) else None
        status = _status(e.path, runner) if e.path.exists() else ((), ())
        unsaved, ignored = status or ((), ())
        found[e.path] = Folder(
            id=e.path.name,
            path=e.path,
            branch=e.branch or kept_branch,
            lock=e.lock,
            unsaved=unsaved,
            ignored=ignored,
            env_files=_env_files(e.path, ignored),
            inside=_inside(e.path, every),
            loose=e.branch is None and _is_loose(repo, e.head, runner),
            readable=status is not None,
        )
    known = {e.path for e in entries}
    root = Path(repo) / WORKTREE_SUBDIR
    for path in root.iterdir() if root.is_dir() else ():
        wanted = ids is None or path.name in ids
        if wanted and path.is_dir() and not path.is_symlink() and path.resolve() not in known:
            inside = _inside(path, every)
            found[path] = Folder(id=path.name, path=path, inside=inside, readable=False)
    return sorted(found.values(), key=lambda f: f.id)


def list_branches(repo: Path, runner: Runner = default_runner) -> list[Branch]:
    """Return every ``cao/*`` branch of ``repo``, sorted by name; empty if git fails."""
    code, out = _git(runner, repo, "for-each-ref", "--format=%(refname:short)", "refs/heads/cao/")
    if code != 0:
        return []
    found = []
    for name in sorted(out.split()):
        code, n = _git(runner, repo, "rev-list", "--count", f"HEAD..refs/heads/{name}")
        found.append(Branch(name, int(n) if code == 0 and n.isdigit() else None))
    return found


def current_branch(repo: Path, runner: Runner = default_runner) -> str | None:
    """Return the branch checked out in ``repo`` itself, or None."""
    code, out = _git(runner, repo, "symbolic-ref", "--short", "-q", "HEAD")
    return out if code == 0 else None


def protect(
    repo: Path, ids: Collection[str] | None = None, runner: Runner = default_runner
) -> None:
    """Lock the workers' folders of ``repo``, so that CAO cannot delete them.

    CAO runs ``git worktree remove --force`` when it stops a worker, which git refuses for a
    locked folder. CAO only logs that. Folders that are locked already are left as they are.

    Args:
        repo: Project root.
        ids: Only these folders, or all if None. An ID without a folder is ignored.
        runner: Command runner (injectable for tests).

    Raises:
        ProtectError: A folder could not be locked. Its worker must not be stopped.
    """
    try:
        entries = _entries(repo, runner)
    except ProtectError as err:
        if not (Path(repo) / WORKTREE_SUBDIR).is_dir():
            return
        raise ProtectError(
            f"could not list the worker folders of {repo}\n  git said: {err}"
        ) from err
    for e in entries:
        wanted = ids is None or e.path.name in ids
        if not wanted or not _is_caos(e.path) or e.lock is not None or not e.path.exists():
            continue
        reason = _LOCK + (e.branch or "no branch")
        code, said = _git(runner, repo, "worktree", "lock", "--reason", reason, str(e.path))
        if code != 0 and "already locked" not in said:
            raise ProtectError(f"could not protect {e.path}\n  git said: {said}")


def release(repo: Path, ids: Collection[str], runner: Runner = default_runner) -> None:
    """Free the branches of stopped workers, so that a replacement can check them out.

    The folder stays locked and none of its files change; only its ``HEAD`` stops naming the
    branch. ``git checkout --detach`` would do the same but refuses during a merge. If git fails
    here, nothing is lost: the replacement's checkout then says which folder holds the branch.

    Args:
        repo: Project root.
        ids: The stopped workers. Never pass one that still runs.
        runner: Command runner (injectable for tests).
    """
    try:
        entries = _entries(repo, runner)
    except ProtectError:
        return
    for e in entries:
        ours = e.lock is not None and e.lock.startswith(_LOCK)
        if e.path.name not in ids or not _is_caos(e.path) or not e.branch or not ours:
            continue
        # The lock must name the branch first, or nothing would remember it afterwards. It can be
        # older than the worker's last change of branch.
        reason = _LOCK + e.branch
        if e.lock != reason:
            _git(runner, repo, "worktree", "unlock", str(e.path))
            if _git(runner, repo, "worktree", "lock", "--reason", reason, str(e.path))[0] != 0:
                continue
        _git(runner, e.path, "update-ref", "--no-deref", "HEAD", e.head)


def remove(
    repo: Path, folder: Folder, discard: bool = False, runner: Runner = default_runner
) -> str | None:
    """Delete one folder and return None, or keep it and return git's reason.

    Args:
        repo: Project root.
        folder: The folder, freshly listed.
        discard: Also delete unsaved work. Without it, git itself refuses to.
        runner: Command runner. Needs a long timeout: a folder can hold gigabytes.
    """
    if not folder.readable and discard:
        try:
            shutil.rmtree(folder.path)
        except OSError as e:
            return str(e)
        _git(runner, repo, "worktree", "prune")
        return None
    if folder.lock is not None:
        code, said = _git(runner, repo, "worktree", "unlock", str(folder.path))
        if code != 0:
            return said
    # git's own check would follow a user setting that hides new files.
    argv = ["-c", "status.showUntrackedFiles=all", "worktree", "remove", str(folder.path)]
    code, said = _git(runner, repo, *argv, *(["--force"] if discard else []))
    if code == 0:
        return None
    if folder.lock is not None:
        _git(runner, repo, "worktree", "lock", "--reason", folder.lock, str(folder.path))
    return said


def delete_branch(repo: Path, name: str, runner: Runner = default_runner) -> str | None:
    """Delete a merged branch and return None, or keep it and return git's reason."""
    code, said = _git(runner, repo, "branch", "-d", name)
    return None if code == 0 else said
