"""Accept tasks whose work the human has merged.

A merge counts only for a task that records the engineer's branch and commit. The task is
accepted only when it is REVIEW_READY with a clean review of that same commit (or a review
the plan skipped); any other merged task is reported and left for the General.
"""

import json
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .adapters import Runner, default_runner
from .tasks import TERMINAL, Task, load_tasks, set_state

_HEADER = "# Decision Log\n\n| Date | Decision | Evidence | Human approval |\n|---|---|---|---|\n"


@dataclass(frozen=True)
class Merged:
    """A task whose recorded commit has been merged.

    Attributes:
        task: The task as it was before any change.
        evidence: How the merge was seen.
        held: Why the task was not accepted; empty when it was.
    """

    task: Task
    evidence: str
    held: str = ""


def _output(runner: Runner, argv: Sequence[str]) -> str | None:
    """Return the command's stripped stdout, or None if it could not run or failed."""
    try:
        r = runner(argv)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (r.stdout or "").strip() if r.returncode == 0 else None


def _default_branch(git: list[str], runner: Runner) -> str:
    head = _output(runner, [*git, "symbolic-ref", "--short", "refs/remotes/origin/HEAD"])
    if head:
        return head.removeprefix("origin/")
    main = _output(runner, [*git, "rev-parse", "--verify", "--quiet", "refs/heads/main"])
    return "main" if main else "master"


def _merged_pr(git: list[str], task: Task, runner: Runner) -> str:
    url = _output(runner, [*git, "remote", "get-url", "origin"])
    if not url:
        return ""
    argv = ["gh", "pr", "list", "--repo", url, "--head", task.branch, "--state", "merged"]
    out = _output(runner, [*argv, "--json", "number,headRefOid"])
    try:
        for pr in json.loads(out or "[]"):
            if pr["headRefOid"].startswith(task.commit):
                return f"PR #{int(pr['number'])} merged"
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    return ""


def merge_evidence(repo: Path, task: Task, runner: Runner = default_runner) -> str:
    """Say how the task's commit was merged, or return "" if it was not seen to be.

    A local merge counts only into the default branch. A pull request merged on GitHub
    (which covers squash and rebase merges) is looked up with ``gh``.
    """
    if not (task.branch and task.commit):
        return ""
    git = ["git", "-C", str(repo)]
    tip = _output(runner, [*git, "rev-parse", "--verify", "--quiet", f"refs/heads/{task.branch}"])
    if tip and not tip.startswith(task.commit):
        return ""  # the branch holds later work that the recorded commit does not cover
    default = _default_branch(git, runner)
    for ref in (f"refs/heads/{default}", f"refs/remotes/origin/{default}"):
        ancestor = [*git, "merge-base", "--is-ancestor", task.commit, ref]
        if _output(runner, ancestor) is not None:
            return f"commit {task.commit[:12]} is in {default}"
    return _merged_pr(git, task, runner)


def _hold_reason(task: Task) -> str:
    if task.state != "REVIEW_READY":
        return f"state is {task.state}"
    if task.review == "SKIPPED":
        return ""
    if task.review != "CLEAN":
        return f"review is {task.review or 'not recorded'}"
    a, b = task.reviewed, task.commit
    if not (a and (a.startswith(b) or b.startswith(a))):
        return "the clean review does not name this commit"
    return ""


def _record(repo: Path, task: Task, evidence: str, today: str) -> None:
    """Log the approval once, then set the state, so a crash between the two is repaired."""
    log = repo / ".caokit" / "DECISIONS.md"
    text = log.read_text(encoding="utf-8") if log.exists() else _HEADER
    marker = f"{task.id} accepted on merge"
    if marker not in text:
        row = (
            f"| {today} | {marker}; acceptance checks not recorded as passed are waived "
            f"| {evidence} | The human's merge |"
        )
        log.write_text(f"{text.rstrip()}\n{row}\n", encoding="utf-8")
    set_state(task.path, "ACCEPTED")


def accept_merged(
    repo: Path, runner: Runner = default_runner, today: str | None = None
) -> list[Merged]:
    """Accept every eligible merged task.

    Args:
        repo: Project root.
        runner: Command runner for git and gh (injectable for tests).
        today: Date for the decision log, ``YYYY-MM-DD``; defaults to today.

    Returns:
        One entry per open task whose work was merged, accepted or held.

    Raises:
        TaskError: The project has no tasks folder.
    """
    found = []
    for task in load_tasks(repo):
        if task.archived or task.state in TERMINAL:
            continue
        evidence = merge_evidence(repo, task, runner)
        if not evidence:
            continue
        held = _hold_reason(task)
        if not held:
            _record(repo, task, evidence, today or date.today().isoformat())
        found.append(Merged(task, evidence, held))
    return found
