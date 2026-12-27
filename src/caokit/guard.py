"""The General's hook that keeps CAO from deleting a worker's folder.

Claude Code runs this module after the General assigns a worker, and before and after it closes
one. After an ``assign`` the new folder is locked, so it stays whoever closes the worker, the worker
itself included. Before a close it is locked if it is not yet; if that fails, the call is blocked.
After a close, the folder's branch is freed for a replacement.
A ``handoff`` with ``use_worktree`` is always blocked: CAO deletes that folder by itself as soon as
the handoff ends, before anyone could lock it.

Exit code 2 blocks the call, and stderr tells the General why.
"""

import json
import os
import shlex
import sys
from pathlib import Path
from typing import Any

from .adapters import Runner, default_runner
from .sessions import is_running
from .worktrees import ProtectError, protect, release

MATCHER = "^mcp__cao-mcp-server__(assign|delete_terminal|handoff)$"

_USE_ASSIGN = (
    "Use `assign` for a worker with its own folder. `handoff` deletes the folder when it ends."
)


def guard_command() -> str:
    """Return the shell command of the hook.

    Any failure to run it blocks the call too: a folder that may be unprotected must not go.
    """
    return f"{shlex.quote(sys.executable)} -I -m caokit.guard || exit 2"


def check(event: dict[str, Any], repo: Path, runner: Runner = default_runner) -> str | None:
    """Handle one hook event.

    Args:
        event: What Claude Code sends: ``hook_event_name``, ``tool_name`` and ``tool_input``.
        repo: The project root.
        runner: Command runner (injectable for tests).

    Returns:
        Why the call must not happen, or None to let it pass.
    """
    tool = str(event["tool_name"]).rpartition("__")[2]
    given = event.get("tool_input") or {}
    before = event["hook_event_name"] == "PreToolUse"
    if tool == "handoff":
        wants_folder = str(given.get("use_worktree", False)).lower() not in ("false", "none", "")
        return _USE_ASSIGN if before and wants_folder else None
    if tool == "assign":
        if before:
            return None
        try:
            protect(repo, None, runner)
        except ProtectError as e:
            return f"A new worker's folder could not be protected. Tell the owner.\n{e}"
        return None
    if tool != "delete_terminal":
        return None
    # `target_host` can name this machine too. An ID without a folder here is ignored anyway.
    worker = str(given.get("terminal_id", ""))
    if not before:
        if not is_running(worker, runner):
            release(repo, {worker}, runner)
        return None
    try:
        protect(repo, {worker}, runner)
    except ProtectError as e:
        return (
            f"Not closed: the folder of worker {worker} could not be protected. "
            f"Tell the owner.\n{e}"
        )
    return None


def main() -> int:
    """Run the hook: 0 lets the call pass, 2 blocks it with the reason on stderr."""
    repo = Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
    why = check(json.load(sys.stdin), repo)
    if why is None:
        return 0
    print(why, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
