"""What the desktop pet knows: one look at the session, and what to show for it.

The pet's window (``data/pet/window.swift``) only draws. Everything it says is decided here, so
it can be tested without a screen.
"""

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

MOODS = ("working", "question", "done", "problem", "asleep")
_CALLS = ("question", "done", "problem")  # moods that open the bubble and make a sound
_SOUNDS = {"question": "Ping", "done": "Glass", "problem": "Basso"}
_FREE = ("completed", "idle")  # the CAO states of an agent that finished its turn

# How long an answer that may be the old message has to stay before it is believed.
_SETTLE_SECONDS = 4.0

# Sends a method and path to the CAO server and returns the parsed answer, or None if the server
# refuses. Raises OSError if there is no server.
Fetch = Callable[[str, str], Any]


@dataclass(frozen=True)
class Look:
    """One look at the session.

    Attributes:
        mood: One of :data:`MOODS`.
        title: What the pet says.
        text: A line or two more.
        full: The General's last message, when it finished its turn.
        window: The tmux window of the agent this is about.
        free: Whether the General finished its turn.
    """

    mood: str
    title: str
    text: str = ""
    full: str = ""
    window: str = ""
    free: bool = False


def role_of(profile: str) -> str:
    """Return the role in a profile name: ``engineer`` for ``myapp_engineer-claude``."""
    found = re.search(r"(?:^|_)([a-z0-9]+)-[a-z0-9]+$", profile)
    return found[1] if found else profile


def paragraphs(message: str) -> list[str]:
    """Split a message at its blank lines and undo the terminal's line breaks."""
    parts = (" ".join(p.split()) for p in re.split(r"\n\s*\n", message))
    return [p for p in parts if p]


def find_question(message: str) -> str | None:
    """Return the last question in the last two paragraphs, or None.

    A General often adds a sentence after its question, so the end of the message is not enough.
    """
    sentences = [s for p in paragraphs(message)[-2:] for s in re.split(r"(?<=[.!?])\s+", p)]
    asked = [s for s in sentences if s.rstrip("*_`\"')”’").endswith("?")]
    return asked[-1] if asked else None


def last_message(fetch: Fetch, terminal: str) -> str:
    """Return the last message of an agent, or an empty string."""
    got = fetch("GET", f"/terminals/{terminal}/output?mode=last")
    return str(got.get("output") or "").strip() if isinstance(got, dict) else ""


def agents(fetch: Fetch, session: str) -> list[dict[str, str]]:
    """Return the ``id``, ``role``, ``status`` and tmux ``window`` of each agent of a session."""
    listed = fetch("GET", f"/sessions/{session}/terminals")
    out = []
    for t in listed if isinstance(listed, list) else []:
        # The list has no states, so ask for each agent. One that just closed has none.
        one = fetch("GET", f"/terminals/{t['id']}")
        if isinstance(one, dict):
            out.append(
                {
                    "id": str(t["id"]),
                    "role": role_of(str(t.get("agent_profile") or "agent")),
                    "status": str(one.get("status") or "unknown"),
                    "window": str(t.get("tmux_window") or ""),
                }
            )
    return out


def take_look(fetch: Fetch, session: str) -> Look:
    """Look at the session once. Reads only."""
    try:
        team = agents(fetch, session)
        general = next((a for a in team if a["role"] == "general"), None)
        free = general is not None and general["status"] in _FREE
        last = last_message(fetch, general["id"]) if general and free else ""
    except OSError:
        return Look("asleep", "Zzz…", "The CAO server is not running.")
    if not team:
        return Look("asleep", "Zzz…", "No General is running.")
    if general is None:
        return Look("problem", "Where is the General?", "The session runs without it.")
    home = general["window"]
    if general["status"] == "waiting_user_answer":
        return Look("question", "I have a question", "Pick an answer in my terminal.", window=home)
    for a in team:
        if a["status"] == "waiting_user_answer":
            title, text = f"The {a['role']} has a question", "It waits in its terminal."
            return Look("question", title, text, last, a["window"], free)
    for a in team:
        if a["status"] == "error":
            text = f"The {a['role']} stopped with an error."
            return Look("problem", "Something went wrong", text, last, a["window"], free)
    if not free:
        return Look("working", "Working on it", window=home)
    if asked := find_question(last):
        return Look("question", "I have a question", asked, last, home, True)
    if busy := [a["role"] for a in team if a["status"] == "processing"]:
        return Look("working", "Working", ", ".join(busy), last, home, True)
    first = re.split(r"(?<=[.!?])\s+", paragraphs(last)[0])[0] if last else ""
    return Look("done", "I'm done. What next?", first, last, home, True)


class Conversation:
    """Decides what the pet shows, from one look after another and what the human does.

    It speaks up when the General has a question, finished, or something failed, and stays quiet
    while a worker is busy. An answer to a message sent from the pet is always shown.

    Attributes:
        look: What is on screen.
        open: Whether the bubble shows.
        expanded: Whether the bubble shows the whole message.
        note: Why a message was not sent.
        sending: Whether a message is on its way.
        waiting: Whether the human wrote from here and has no answer yet.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        """Start asleep.

        Args:
            clock: Returns seconds (injectable for tests).
        """
        self.look = Look("asleep", "Zzz…")
        self.open = self.expanded = self.sending = self.waiting = False
        self.note = ""
        self._clock = clock
        self._sound = ""
        self._give_back = ""
        self._last: Look | None = None  # the last look, counted or not
        self._counted: Look | None = None  # the last look that counted
        self._answering = False  # the bubble shows an answer
        self._before = ""  # the General's last message when the human wrote
        self._worked = False  # the General was seen working since then
        self._free_since: float | None = None
        self._saved = (self.look, False, False)

    def state(self) -> dict[str, Any]:
        """Return what the window draws. A sound and a returned text are in it only once."""
        out = {
            "mood": self.look.mood,
            "title": self.look.title,
            "text": self.look.text,
            "full": self.look.full,
            "open": self.open,
            "expanded": self.expanded,
            "note": self.note,
            "sending": self.sending,
            "sound": self._sound,
            "giveBack": self._give_back,
        }
        self._sound = self._give_back = ""
        return out

    def see(self, look: Look) -> None:
        """Take in one look. It counts when two in a row agree, so short gaps stay quiet."""
        same, self._last = look == self._last, look
        if self.sending:
            return
        answered = self.waiting and self._is_answer(look)
        if not answered and (not same or look == self._counted):
            return
        if self.waiting and not answered and look.mood == "done":
            return  # that is the message from before
        self._counted = look
        if answered:
            self.waiting, self._answering = False, True
            self.look, self.note, self.open, self.expanded = _as_answer(look), "", True, True
            self._sound = "Ping" if look.mood == "question" else "Glass"
        elif look.mood in _CALLS:
            self.expanded = self.expanded and self.open
            self.look, self.note, self.open, self._answering = look, "", True, False
            self._sound = _SOUNDS[look.mood]
        elif self._answering and self.open and look.free:
            self.look = _as_answer(look)  # the General wrote more
        elif not (self.open and self.expanded):  # never take away what is being read
            self.look, self.open = look, self.open and self.waiting

    def _is_answer(self, look: Look) -> bool:
        """Return True if ``look`` holds the answer to the human's message."""
        if not look.free:
            self._worked, self._free_since = True, None
            return False
        if self._free_since is None:
            self._free_since = self._clock()
        new = bool(look.full) and look.full != self._before
        # The General can be too quick to be seen working, or say the same words again. Then only
        # time tells the answer from the message before it.
        settled = self._clock() - self._free_since >= _SETTLE_SECONDS
        return (self._worked and new) or (settled and (self._worked or new))

    def send(self, message: str) -> None:
        """Show ``message`` as on its way. CAO needs about two seconds to deliver it."""
        self._saved = (self.look, self.expanded, self._answering)
        self.sending, self.open, self.expanded, self._answering = True, True, False, False
        self.note = ""
        self.look = Look("working", "Sending…", f"“{message}”", window=self.look.window)

    def sent(self, before: str) -> None:
        """Wait for the answer. ``before`` is the General's last message before the human's."""
        self.sending, self.waiting, self._worked = False, True, False
        self._before, self._free_since = before, None
        self.look = replace(self.look, title="Got it. Working on it")

    def refused(self, why: str, message: str) -> None:
        """Show why ``message`` was not sent, and hand it back."""
        self.sending = False
        self.look, self.expanded, self._answering = self._saved
        self.note, self._give_back = why, message

    def toggle(self) -> None:
        """Open or close the bubble."""
        self.open = not self.open
        if not self.open:
            self.expanded = self._answering = False
            self.note = ""
            if self._counted and not (self.waiting or self.sending):
                self.look = self._counted

    def expand(self, on: bool) -> None:
        """Show the whole message, or only its gist."""
        self.expanded = on and bool(self.look.full)


def _as_answer(look: Look) -> Look:
    """Return ``look`` as an answer, also while workers are still busy."""
    if look.mood != "working":
        return look
    return replace(look, mood="done", title="Here's my answer", text=f"Still working: {look.text}")
