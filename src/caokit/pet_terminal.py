"""How the desktop pet talks to the General and finds its terminal.

CAO delivers a message by pasting it into the General's terminal and pressing Enter, which would
also send a draft the human left there. So the pet reads the input box first and sends only when
it is empty.
"""

import re
import subprocess
from pathlib import Path
from urllib.parse import quote

from .adapters import Runner, default_runner
from .pet_state import Fetch, agents, last_message

_STYLE = re.compile(r"\x1b\[[0-9;]*m")
_DIM = re.compile(r"\x1b\[2m[^\x1b]*")  # Claude Code's own suggestion, which a paste replaces
_RULE = "─" * 10  # the lines above and below Claude Code's input box

NOT_FOUND = "I can't find the General. Not sent."
PICK_FIRST = "I need you to pick an answer in my terminal first. Not sent."
BUSY = "I'm in the middle of something. Not sent, try again in a bit."
DRAFT = "There's a draft in my terminal, and sending would send it too. Not sent."
NO_BOX = "I can't see an empty input box in my terminal. Not sent."
UNSURE = "I'm not sure it arrived. Check my terminal before you send it again."


class Refused(Exception):
    """A message was not sent, or may not have been. The text says why."""


def _tmux(runner: Runner, *args: str) -> str | None:
    """Run tmux and return its output, or None if it failed."""
    try:
        done = runner(["tmux", *args])
    except (OSError, subprocess.TimeoutExpired):
        return None
    return str(done.stdout or "") if done.returncode == 0 else None


def draft_in(screen: str) -> str | None:
    """Return what is typed in Claude Code's input box, or None if there is no box.

    Args:
        screen: The terminal's screen with its styles, from ``tmux capture-pane -e -p``.
    """
    lines = screen.split("\n")
    rules = [i for i, line in enumerate(lines) if _STYLE.sub("", line).startswith(_RULE)]
    if len(rules) < 2:
        return None
    box = lines[rules[-2] + 1 : rules[-1]]
    if not box or not _STYLE.sub("", box[0]).startswith("❯"):
        return None
    typed = [_STYLE.sub("", _DIM.sub("", line)) for line in box]
    typed[0] = typed[0].removeprefix("❯")
    return "\n".join(typed).strip()


def say(fetch: Fetch, session: str, message: str, runner: Runner = default_runner) -> str:
    """Send the human's ``message`` to the General.

    Args:
        fetch: Talks to the CAO server.
        session: CAO session ID.
        message: What the human typed.
        runner: Command runner (injectable for tests).

    Returns:
        The General's last message before this one.

    Raises:
        Refused: It was not sent, or it is not certain that it was.
    """
    try:
        general = next((a for a in agents(fetch, session) if a["role"] == "general"), None)
        if general is None:
            raise Refused(NOT_FOUND)
        if general["status"] == "waiting_user_answer":
            raise Refused(PICK_FIRST)
        if general["status"] not in ("completed", "idle"):
            raise Refused(BUSY)
        before = last_message(fetch, general["id"])
    except OSError as e:
        raise Refused(NOT_FOUND) from e
    target = f"={session}:={general['window']}"
    draft = draft_in(_tmux(runner, "capture-pane", "-e", "-p", "-t", target) or "")
    if draft is None:
        raise Refused(NO_BOX)
    if draft:
        raise Refused(DRAFT)
    try:
        path = f"/terminals/{general['id']}/input?message={quote(message, safe='')}"
        answer = fetch("POST", path)
    except OSError as e:
        raise Refused(UNSURE) from e
    if not (isinstance(answer, dict) and answer.get("success") is True):
        raise Refused(UNSURE)
    return before


# Each brings the tab whose terminal device is the first argument to the front.
_TAB_SCRIPTS = {
    "Terminal.app": """
on run argv
  tell application "Terminal"
    repeat with w in windows
      repeat with t in tabs of w
        if tty of t is (item 1 of argv) then
          set selected of t to true
          set index of w to 1
          activate
          return
        end if
      end repeat
    end repeat
  end tell
  error "no such tab"
end run
""",
    "iTerm.app": """
on run argv
  tell application "iTerm"
    repeat with w in windows
      repeat with t in tabs of w
        repeat with s in sessions of t
          if tty of s is (item 1 of argv) then
            select w
            select t
            select s
            activate
            return
          end if
        end repeat
      end repeat
    end repeat
  end tell
  error "no such tab"
end run
""",
}


def _app_of(pid: str, runner: Runner) -> str | None:
    """Return the path of the Mac app a process runs in, or None."""
    while pid.isdigit() and int(pid) > 1:
        out = str(runner(["ps", "-o", "ppid=,comm=", "-p", pid]).stdout or "").strip()
        parent, _, command = out.partition(" ")
        if app := re.match(r"(/.*?\.app)/Contents/", command.strip()):
            return app[1]
        pid = parent
    return None


def show_terminal(session: str, window: str, cache: Path, runner: Runner = default_runner) -> None:
    """Bring up the terminal that already shows the session, at one agent's window.

    Opens a new terminal only if none shows the session.

    Args:
        session: CAO session ID, which is also the tmux session.
        window: tmux window of the agent, or an empty string to leave it as it is.
        cache: Folder for the script a new terminal runs.
        runner: Command runner (injectable for tests).
    """
    if _tmux(runner, "has-session", "-t", f"={session}") is None:
        return
    if window:
        _tmux(runner, "select-window", "-t", f"={session}:={window}")
    form = "#{client_activity} #{client_pid} #{client_tty}"
    listed = _tmux(runner, "list-clients", "-t", f"={session}", "-F", form) or ""
    clients = [line.split() for line in listed.splitlines() if len(line.split()) == 3]
    try:
        if not clients:
            script = cache / f"{session}.command"
            # Quoted by hand: zsh would expand a bare `=name`, and shlex leaves it bare.
            script.write_text(
                f"#!/bin/zsh -l\nexec tmux attach -t '={session}'\n", encoding="utf-8"
            )
            script.chmod(0o700)
            runner(["open", str(script)])
            return
        _, pid, tty = max(clients, key=lambda c: int(c[0]))  # the one used last
        app = _app_of(pid, runner)
        if app is None:
            return
        tab = _TAB_SCRIPTS.get(Path(app).name)
        # The Mac asks the human once whether this may control the terminal app. Without a yes, or
        # with another app, its window comes forward and the human picks the tab.
        if tab is None or runner(["osascript", "-e", tab, tty]).returncode != 0:
            runner(["open", app])
    except (OSError, subprocess.TimeoutExpired):
        return
