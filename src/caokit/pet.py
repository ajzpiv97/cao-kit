"""`caokit pet`: a small general on the desktop that says when the General needs you.

Two processes: this module runs in the background and does the thinking, and a window built from
``data/pet/window.swift`` draws it. They exchange one JSON object per line: what to show goes to
the window, what the human did comes back. When either ends, so does the other.
"""

import argparse
import fcntl
import hashlib
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from importlib import resources
from pathlib import Path
from typing import IO, Any

from .adapters import ProcessResult, Runner, default_runner
from .config import default_path
from .launch import api_base
from .pet_state import Conversation, Fetch, Look, take_look
from .pet_terminal import Refused, say, show_terminal

_LOOK_SECONDS = 1.5
_LOOK_SECONDS_WAITING = 0.5  # while the human waits for an answer
_BUILD_SECONDS = 300
_START_SECONDS = 2.0  # a pet that lives this long has started

DEMO = (
    Look("working", "Working", "engineer"),
    Look("question", "I have a question", "Which do you prefer, A or B?", "A or B?"),
    Look("done", "I'm done. What next?", "All tests pass.", "All tests pass."),
    Look("problem", "Something went wrong", "The engineer stopped with an error."),
    Look("asleep", "Zzz…", "No General is running."),
)
_DEMO_SECONDS = 4.0
_DEMO_NOTE = "This is only the demo. Not sent."


class PetError(Exception):
    """The pet cannot start; the message is for the human."""


def cache_dir() -> Path:
    """Return the folder for the built window, the log and other files that can be made again."""
    return Path.home() / "Library" / "Caches" / "caokit"


def art_dir() -> Path:
    """Return the folder for the human's own drawings of the pet."""
    return default_path().parent / "pet"


def fetch(method: str, path: str) -> Any:
    """Send one request to the CAO server.

    Returns:
        The parsed answer, or None if the server refused.

    Raises:
        OSError: There is no server, or its answer made no sense.
    """
    request = urllib.request.Request(api_base() + path, method=method)
    # The server is on this machine, so a proxy from the environment must not get the request.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=5 if method == "GET" else 30) as answer:
            return json.load(answer)
    except urllib.error.HTTPError:
        return None
    except ValueError as e:
        raise OSError(f"not a CAO server: {e}") from e


def build_window(cache: Path, runner: Runner = default_runner) -> Path:
    """Return the window program, building it first if this version was not built yet.

    Raises:
        PetError: The Mac has no Swift compiler, or the build failed.
    """
    source = resources.files("caokit") / "data" / "pet" / "window.swift"
    code = source.read_bytes()
    program = cache / f"pet-{hashlib.sha256(code).hexdigest()[:12]}" / "caokit-pet"
    if program.is_file():
        return program
    # Without the tools, `swiftc` itself would open a dialog and hang.
    if runner(["xcode-select", "-p"]).returncode != 0:
        raise PetError(
            "the pet's window is built on your Mac, which needs Apple's command line tools. "
            "Install them with `xcode-select --install`, then run `caokit pet` again."
        )
    program.parent.mkdir(parents=True, exist_ok=True)
    script = program.with_name("main.swift")
    script.write_bytes(code)
    fresh = program.with_name(f"caokit-pet.{os.getpid()}")
    argv = ["swiftc", "-O", "-swift-version", "5", str(script), "-o", str(fresh)]
    done = runner(argv)
    if done.returncode != 0:
        raise PetError(f"could not build the pet's window:\n{str(done.stderr)[-2000:]}")
    fresh.replace(program)  # whole or not at all
    return program


def _build_runner(argv: Sequence[str]) -> ProcessResult:
    """Run a command with time for a slow first build."""
    return default_runner(argv, timeout=_BUILD_SECONDS)


def lock(cache: Path, session: str) -> IO[str] | None:
    """Claim the session's pet, or return None if it already has one.

    The claim ends when the returned file closes, at the latest with the process.
    """
    cache.mkdir(parents=True, exist_ok=True)
    held = (cache / f"pet-{session}.lock").open("w", encoding="utf-8")
    try:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        held.close()
        return None
    return held


def start(session: str, demo: bool = False, runner: Runner = _build_runner) -> str:
    """Start the pet in the background.

    Args:
        session: CAO session ID.
        demo: Show every mood in turn, without a session.
        runner: Command runner (injectable for tests).

    Returns:
        What to tell the human.

    Raises:
        PetError: It could not start.
    """
    if sys.platform != "darwin":
        raise PetError("the pet needs macOS")
    cache = cache_dir()
    name = f"{session}-demo" if demo else session
    held = lock(cache, name)
    if held is None:
        return "The pet is already on your screen."
    window = build_window(cache, runner)
    held.close()
    log = cache / f"pet-{name}.log"
    # -P keeps the current folder's files from being imported.
    argv = [sys.executable, "-P", "-m", "caokit.pet", str(window), session]
    with log.open("w", encoding="utf-8") as err:
        pet = subprocess.Popen(
            argv + (["--demo"] if demo else []),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=err,
            start_new_session=True,  # it stays when the terminal closes
        )
    try:
        pet.wait(_START_SECONDS)
    except subprocess.TimeoutExpired:
        return "The pet is on your screen. Click it to talk, right-click it to quit."
    raise PetError(f"the pet closed right away:\n{log.read_text(encoding='utf-8')[-2000:]}")


class Pet:
    """Runs one pet: looks at the session, talks to the window and sends messages."""

    def __init__(
        self,
        session: str,
        window: "subprocess.Popen[str]",
        cache: Path,
        fetch: Fetch = fetch,
        runner: Runner = default_runner,
        demo: bool = False,
    ) -> None:
        """Prepare the pet.

        Args:
            session: CAO session ID.
            window: The running window program, with text pipes.
            cache: Folder for files that can be made again.
            fetch: Talks to the CAO server (injectable for tests).
            runner: Command runner (injectable for tests).
            demo: Show every mood in turn and send nothing.
        """
        self._session, self._window, self._cache = session, window, cache
        self._fetch, self._runner, self._demo = fetch, runner, demo
        self._talk = Conversation()
        # Everything that happens goes through here, so only `run` touches the conversation.
        self._events: queue.Queue[Callable[[], None] | None] = queue.Queue()
        self._failure: Exception | None = None

    def run(self) -> None:
        """Run until the window closes.

        Raises:
            Exception: Whatever stopped the pet from looking at the session.
        """
        for work in (self._listen, self._watch):
            threading.Thread(target=self._guard, args=(work,), daemon=True).start()
        shown: dict[str, Any] = {}
        while (happened := self._events.get()) is not None:
            happened()
            state = self._talk.state()
            if state == shown:
                continue
            if not self._draw(state):
                break
            shown = {**state, "sound": "", "giveBack": ""}  # these two are for once only
        if self._failure:
            raise self._failure

    def _draw(self, state: dict[str, Any]) -> bool:
        """Send ``state`` to the window. Returns False if the window is gone."""
        assert self._window.stdin is not None
        try:
            self._window.stdin.write(json.dumps(state) + "\n")
            self._window.stdin.flush()
        except OSError:
            return False
        return True

    def _guard(self, work: Callable[[], None]) -> None:
        """Run ``work`` and end the pet with it, so a pet on screen is never a stale one."""
        try:
            work()
        except Exception as e:
            self._failure = e
        self._events.put(None)

    def _watch(self) -> None:
        """Look at the session again and again."""
        turn = 0
        while True:
            if self._demo:
                look = DEMO[turn // 2 % len(DEMO)]  # twice each, because a look has to repeat
                turn += 1
            else:
                look = take_look(self._fetch, self._session)
            self._events.put(lambda look=look: self._talk.see(look))  # type: ignore[misc]
            eager = self._talk.waiting or self._talk.sending
            pause = _LOOK_SECONDS_WAITING if eager else _LOOK_SECONDS
            time.sleep(_DEMO_SECONDS / 2 if self._demo else pause)

    def _listen(self) -> None:
        """Pass on what the human does in the window, until it closes."""
        assert self._window.stdout is not None
        for line in self._window.stdout:
            did = json.loads(line)
            self._events.put(lambda did=did: self._do(did))  # type: ignore[misc]

    def _do(self, did: dict[str, Any]) -> None:
        """Carry out one thing the human did."""
        what = did.get("do")
        if what == "toggle":
            self._talk.toggle()
        elif what == "expand":
            self._talk.expand(bool(did.get("on")))
        elif what == "terminal":
            args = (self._session, self._talk.look.window, self._cache, self._runner)
            threading.Thread(target=show_terminal, args=args, daemon=True).start()
        elif what == "send" and not self._talk.sending:
            message = str(did.get("text") or "")
            if message.strip():
                self._talk.send(message.strip())
                threading.Thread(target=self._deliver, args=(message,), daemon=True).start()

    def _deliver(self, message: str) -> None:
        """Send ``message`` and report how it went."""
        try:
            if self._demo:
                raise Refused(_DEMO_NOTE)
            before = say(self._fetch, self._session, message.strip(), self._runner)
        except Refused as e:
            why = str(e)
            self._events.put(lambda: self._talk.refused(why, message))
        else:
            self._events.put(lambda: self._talk.sent(before))


def main() -> int:
    """Run one pet in the foreground. ``start`` runs this in the background."""
    ap = argparse.ArgumentParser(prog="python -m caokit.pet")
    ap.add_argument("window", help="the built window program")
    ap.add_argument("session", help="CAO session ID")
    ap.add_argument("--demo", action="store_true")
    a = ap.parse_args()
    cache = cache_dir()
    held = lock(cache, f"{a.session}-demo" if a.demo else a.session)
    if held is None:
        return 0
    window = subprocess.Popen(
        [a.window, a.session, str(art_dir())],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        Pet(a.session, window, cache, demo=a.demo).run()
    finally:
        window.terminate()
        held.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
