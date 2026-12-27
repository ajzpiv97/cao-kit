"""Ask whether an agent still runs."""

import subprocess

from .adapters import Runner, default_runner
from .launch import SESSION_PREFIX, api_base


def is_running(terminal: str, runner: Runner = default_runner) -> bool:
    """Return True if the agent ``terminal`` runs, or if that cannot be ruled out."""
    argv = ["curl", "-s", "-m", "10", "-o", "/dev/null", "-w", "%{http_code}"]
    try:
        status = str(runner([*argv, f"{api_base()}/terminals/{terminal}"]).stdout)
    except (OSError, subprocess.TimeoutExpired):
        status = ""
    if status in ("200", "404"):
        return status == "200"
    # No answer from the server. Agents live in tmux and outlive it, so look there.
    try:
        listed = runner(["tmux", "list-sessions", "-F", "#{session_name}"]).stdout or ""
    except (OSError, subprocess.TimeoutExpired):
        return False
    return any(name.startswith(SESSION_PREFIX) for name in listed.splitlines())
