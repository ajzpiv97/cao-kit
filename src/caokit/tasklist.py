"""``.caokit/TASKS.md``: the open tasks, written by caokit from the task files.

The General writes the task files. Copying their states into a list is left to code, so the list
cannot disagree with them. ``caokit launch`` and ``caokit tasks`` write it, and so does a Claude
Code hook each time a Claude General saves a file.
"""

import json
import os
import shlex
import sys
from pathlib import Path
from typing import Any

from .tasks import TERMINAL, Task, TaskError, load_tasks, parse_task, tasks_dir, with_blockers

LIST_FILE = Path(".caokit") / "TASKS.md"
MATCHER = "^(Write|Edit)$"

STATES = TERMINAL | {
    "PROPOSED",
    "APPROVED",
    "ASSIGNED",
    "IN_PROGRESS",
    "BLOCKED",
    "REVIEW_READY",
    "CHANGES_REQUESTED",
}

_HEADER = """# Open tasks

Written by caokit from the task files. Do not edit it: change the task file and this list follows.
"""


def list_command() -> str:
    """Return the shell command of the General's hook."""
    return f"exec {shlex.quote(sys.executable)} -I -m caokit.tasklist"


def problem(path: Path) -> str | None:
    """Return why the task file ``path`` cannot be listed, or None if it can."""
    task = parse_task(path)
    if task is None:
        return "it has no `# TASK-NNNN: <title>` heading"
    if task.state not in STATES:
        return "it has no line `- **State:** <STATE>` with a state from STATE_CONTRACT.md"
    return None


def _row(task: Task, root: Path) -> str:
    title = task.title.replace("|", "\\|")
    waits = ", ".join(task.blocked_by) or "-"
    file = task.path.relative_to(root.parent).as_posix()
    return f"| {task.id} | {task.state} | {title} | {waits} | `{file}` |"


def render_list(repo: Path) -> str:
    """Return the text of ``TASKS.md``.

    Raises:
        TaskError: The project has no tasks folder.
    """
    root = tasks_dir(repo)
    problems = []
    for path in sorted(root.glob("TASK-*.md")):
        if why := problem(path):
            problems.append(f"- `tasks/{path.name}` is not listed: {why}.")
    tasks = load_tasks(repo)
    try:
        tasks = with_blockers(tasks)
    except TaskError as e:
        problems.append(f"- What waits for what is unknown: {e}.")
    rows = [_row(t, root) for t in tasks if t.state in STATES - TERMINAL]
    out = [_HEADER]
    if rows:
        out += ["| Task | State | Title | Waits for | File |", "|---|---|---|---|---|", *rows]
    else:
        out.append("No open tasks.")
    if problems:
        out += ["", "## Problems", "", *problems]
    return "\n".join(out) + "\n"


def write_list(repo: Path) -> None:
    """Bring ``TASKS.md`` in line with the task files.

    Raises:
        TaskError: The project has no tasks folder.
    """
    path = Path(repo) / LIST_FILE
    text = render_list(repo)
    if path.exists() and path.read_text(encoding="utf-8", errors="replace") == text:
        return
    new = path.with_name(f".{path.name}.{os.getpid()}")
    new.write_text(text, encoding="utf-8")
    new.replace(path)  # in one step, so that nobody reads half a list


def on_save(event: dict[str, Any], repo: Path) -> str | None:
    """Handle one hook event: update the list.

    Args:
        event: What Claude Code sends after a file was saved, with ``tool_input.file_path``.
        repo: The project root.

    Returns:
        What to tell the General about the task file it just saved, or None if it is fine.
    """
    root = Path(repo) / ".caokit" / "tasks"
    if not root.is_dir():
        return None
    write_list(repo)
    saved = Path(str((event.get("tool_input") or {}).get("file_path", "")))
    is_task = saved.match("TASK-*.md") and saved.parent.resolve() == root.resolve()
    if is_task and saved.is_file() and (why := problem(saved)):
        return f"{saved.name} is missing from .caokit/TASKS.md: {why}. Fix the file."
    return None


def main() -> int:
    """Run the hook: 0 is silent, 2 hands the message on stderr to the General."""
    repo = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    why = on_save(json.load(sys.stdin), repo)
    if why is None:
        return 0
    print(why, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
