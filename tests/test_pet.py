import contextlib
import io
import json
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from importlib import resources
from pathlib import Path
from typing import Any, cast
from unittest import mock

from caokit import cli, pet, pet_terminal
from caokit.pet_state import Conversation, Look, find_question, role_of, take_look
from caokit.pet_terminal import Refused, draft_in, say, show_terminal

RULE = "─" * 40


def box(*lines):
    return "\n".join(["earlier text", RULE, *lines, RULE, "  status line"])


EMPTY = box("❯\u00a0")


class Done:
    def __init__(self, stdout="", returncode=0, stderr=""):
        self.stdout, self.returncode, self.stderr = stdout, returncode, stderr


class Server:
    """A CAO server with one session. ``team`` maps a role to its state."""

    def __init__(self, last="All done.", **team):
        self.last, self.team, self.posted = last, team, []
        self.accept: Any = {"success": True}

    def __call__(self, method, path):
        if method == "POST":
            self.posted.append(path)
            if isinstance(self.accept, Exception):
                raise self.accept
            return self.accept
        if path.endswith("/terminals"):
            return [
                {"id": r, "agent_profile": f"app_{r}-claude", "tmux_window": f"w-{r}"}
                for r in self.team
            ]
        if "/output" in path:
            return {"output": self.last}
        state = self.team[path.rsplit("/", 1)[1]]
        return {"status": state} if state else None


class LookTests(unittest.TestCase):
    def look(self, last="All tests pass. Nothing else.", **team):
        return take_look(Server(last, **team), "cao-app")

    def test_a_finished_general_says_so_with_its_first_sentence(self):
        look = self.look(general="completed")
        self.assertEqual((look.mood, look.text), ("done", "All tests pass."))
        self.assertEqual((look.full, look.window), ("All tests pass. Nothing else.", "w-general"))

    def test_a_question_counts_when_a_sentence_follows_it(self):
        look = self.look("I checked.\n\nWhich one,\nA or B? I'd pick A.", general="idle")
        self.assertEqual((look.mood, look.text), ("question", "Which one, A or B?"))

    def test_an_old_question_does_not_count(self):
        self.assertIsNone(find_question("Why did it fail?\n\nA typo.\n\nIt is fixed now."))
        self.assertEqual(find_question("Done.\n\n**Shall I merge it?**"), "**Shall I merge it?**")

    def test_who_needs_the_human_comes_first(self):
        waits = self.look(general="processing", engineer="error", scout="waiting_user_answer")
        self.assertEqual((waits.mood, waits.window), ("question", "w-scout"))
        broken = self.look(general="completed", engineer="error")
        self.assertEqual((broken.mood, broken.window), ("problem", "w-engineer"))
        menu = self.look(general="waiting_user_answer", engineer="error")
        self.assertEqual((menu.mood, menu.window), ("question", "w-general"))

    def test_a_busy_worker_is_quiet_but_the_general_can_still_be_read(self):
        look = self.look(general="completed", engineer="processing")
        self.assertEqual((look.mood, look.text), ("working", "engineer"))
        self.assertTrue(look.free and look.full)

    def test_a_busy_general_shows_no_old_message(self):
        look = self.look(general="processing")
        self.assertEqual((look.mood, look.full, look.free), ("working", "", False))

    def test_no_session_no_server_and_a_worker_that_just_closed(self):
        self.assertEqual(self.look().mood, "asleep")
        down = mock.Mock(side_effect=ConnectionRefusedError)
        self.assertIn("not running", take_look(down, "cao-app").text)
        self.assertEqual(self.look(general="completed", engineer=None).mood, "done")
        self.assertEqual(self.look(engineer="completed").mood, "problem")

    def test_role_names(self):
        self.assertEqual(role_of("familyapp_engineer-claude"), "engineer")
        self.assertEqual(role_of("my_app_general-antigravity"), "general")
        self.assertEqual(role_of("something"), "something")


BUSY = Look("working", "Working on it")
OLD = Look("done", "I'm done. What next?", "Old.", "Old.", "g", True)
NEW = Look("done", "I'm done. What next?", "New.", "New.", "g", True)
NEW_BUT_WORKER_BUSY = Look("working", "Working", "engineer", "New.", "g", True)


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.c = Conversation(clock=lambda: self.now)

    def see(self, *looks):
        for look in looks:
            self.c.see(look)
        return self.c.state()

    def ask(self, message="go"):
        self.c.send(message)
        self.c.sent("Old.")

    def test_a_state_counts_when_two_looks_agree(self):
        self.assertFalse(self.see(OLD)["open"])
        shown = self.see(OLD)
        self.assertEqual((shown["open"], shown["sound"]), (True, "Glass"))
        self.assertEqual(self.c.state()["sound"], "")  # once, not at every drawing

    def test_a_short_gap_between_turns_stays_quiet(self):
        self.see(BUSY, BUSY)
        self.assertFalse(self.see(OLD, BUSY, OLD, BUSY)["open"])

    def test_a_closed_bubble_stays_closed_until_something_new(self):
        self.see(OLD, OLD)
        self.c.toggle()
        self.assertFalse(self.see(OLD, OLD)["open"])
        self.assertFalse(self.see(BUSY, BUSY)["open"])
        self.assertTrue(self.see(NEW, NEW)["open"])

    def test_the_message_shows_as_on_its_way_at_once(self):
        self.see(OLD, OLD)
        self.c.send("which one?")
        shown = self.see(OLD, OLD)  # looks during the delivery change nothing
        self.assertEqual((shown["title"], shown["text"]), ("Sending…", "“which one?”"))
        self.assertTrue(shown["sending"] and shown["open"])

    def test_the_answer_shows_at_once_and_in_full(self):
        self.see(OLD, OLD)
        self.ask()
        self.assertEqual(self.see(OLD)["title"], "Got it. Working on it")
        shown = self.see(BUSY, NEW)
        self.assertEqual((shown["full"], shown["expanded"]), ("New.", True))
        self.assertEqual(shown["sound"], "Glass")

    def test_the_answer_shows_while_a_worker_is_still_busy(self):
        self.ask()
        shown = self.see(BUSY, NEW_BUT_WORKER_BUSY)
        self.assertEqual(shown["title"], "Here's my answer")
        self.assertEqual((shown["text"], shown["open"]), ("Still working: engineer", True))

    def test_an_answer_too_quick_to_see_the_general_work(self):
        self.ask()
        self.assertFalse(self.see(NEW)["expanded"])
        self.now += 5
        self.assertTrue(self.see(NEW)["expanded"])

    def test_the_same_words_again_are_an_answer_but_the_old_message_is_not(self):
        self.ask()
        self.see(OLD)
        self.now += 60
        self.assertTrue(self.see(OLD)["title"].startswith("Got it"))
        self.see(BUSY, OLD)
        self.now += 5
        self.assertEqual(self.see(OLD)["full"], "Old.")
        self.assertFalse(self.c.waiting)

    def test_more_from_the_general_updates_the_answer_and_reading_is_not_disturbed(self):
        self.ask()
        self.see(BUSY, NEW_BUT_WORKER_BUSY)
        more = Look("working", "Working", "engineer", "New. And more.", "g", True)
        self.assertEqual(self.see(more, more)["full"], "New. And more.")
        self.assertEqual(self.see(BUSY, BUSY)["full"], "New. And more.")

    def test_a_refused_message_comes_back_with_the_reason(self):
        self.see(OLD, OLD)
        self.c.expand(True)
        self.c.send("go")
        self.c.refused("Not sent.", "go")
        shown = self.c.state()
        self.assertEqual((shown["note"], shown["giveBack"]), ("Not sent.", "go"))
        self.assertEqual((shown["full"], shown["expanded"]), ("Old.", True))
        self.assertEqual(self.c.state()["giveBack"], "")

    def test_closing_an_answer_shows_the_present_again(self):
        self.ask()
        self.see(BUSY, NEW_BUT_WORKER_BUSY)
        self.c.toggle()
        self.c.toggle()
        shown = self.c.state()
        self.assertEqual((shown["mood"], shown["expanded"]), ("working", False))


class SayTests(unittest.TestCase):
    def say(self, server, screen=EMPTY, message="go"):
        self.ran: list[list[str]] = []

        def runner(argv):
            self.ran.append(list(argv))
            return Done(screen)

        return say(server, "cao-app", message, runner)

    def refused(self, server, screen=EMPTY):
        with self.assertRaises(Refused) as e:
            self.say(server, screen)
        return str(e.exception)

    def test_a_message_arrives_whole_and_the_last_answer_is_returned(self):
        server = Server("Old.", general="completed")
        self.assertEqual(self.say(server, message='A & B + ¿qué? 100% "ok" #1'), "Old.")
        self.assertEqual(
            server.posted,
            [
                "/terminals/general/input?message="
                "A%20%26%20B%20%2B%20%C2%BFqu%C3%A9%3F%20100%25%20%22ok%22%20%231"
            ],
        )
        self.assertEqual(self.ran[0][-1], "=cao-app:=w-general")

    def test_nothing_is_sent_when_it_could_do_harm(self):
        cases = [
            (Server(general="waiting_user_answer"), EMPTY, pet_terminal.PICK_FIRST),
            (Server(general="processing"), EMPTY, pet_terminal.BUSY),
            (Server(general="error"), EMPTY, pet_terminal.BUSY),
            (Server(engineer="completed"), EMPTY, pet_terminal.NOT_FOUND),
            (Server(general="completed"), box("❯ half a draft"), pet_terminal.DRAFT),
            (Server(general="completed"), "Pick one\n 1. Yes\n 2. No", pet_terminal.NO_BOX),
            (Server(general="completed"), "", pet_terminal.NO_BOX),
        ]
        for server, screen, why in cases:
            with self.subTest(why=why):
                self.assertEqual(self.refused(server, screen), why)
                self.assertEqual(server.posted, [])

    def test_an_unclear_delivery_is_not_called_unsent(self):
        for accept in (TimeoutError(), None, {"success": False}):
            server = Server(general="completed")
            server.accept = accept
            self.assertEqual(self.refused(server), pet_terminal.UNSURE)

    def test_no_server(self):
        self.assertEqual(self.refused(mock.Mock(side_effect=OSError)), pet_terminal.NOT_FOUND)


class DraftTests(unittest.TestCase):
    def test_what_is_typed_is_told_from_what_is_suggested(self):
        self.assertEqual(draft_in(EMPTY), "")
        self.assertEqual(draft_in(box("❯\u00a0\x1b[2mTry a suggestion\x1b[0m")), "")
        self.assertEqual(draft_in(box("❯\u00a0\x1b[1mhalf\x1b[0m a draft")), "half a draft")
        self.assertEqual(draft_in(box("❯\u00a0", "  second line only")), "second line only")

    def test_only_the_last_box_is_the_input_box(self):
        self.assertEqual(draft_in(box("❯ said before") + "\n" + EMPTY), "")

    def test_no_box(self):
        for screen in ("", "text", RULE, box("? Pick one"), RULE + "\n" + RULE):
            self.assertIsNone(draft_in(screen))


class TerminalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)

    def show(self, clients="", app="/Applications/Terminal.app", script=0, session=0):
        ran = []

        def runner(argv):
            ran.append(list(argv))
            if argv[1] == "has-session":
                return Done("", session)
            if argv[1] == "list-clients":
                return Done(clients)
            if argv[0] == "ps":
                # tmux runs in a shell, which runs in the terminal app
                steps = {"70": "60 tmux", "60": f"50 {app}/Contents/MacOS/x"}
                return Done(steps[argv[-1]])
            return Done("", script if argv[0] == "osascript" else 0)

        show_terminal("cao-app", "eng-1", self.cache, runner)
        return ran

    def test_the_tab_that_shows_the_session_comes_forward(self):
        ran = self.show("100 11 /dev/ttys001\n200 70 /dev/ttys002\n")
        self.assertIn(["tmux", "select-window", "-t", "=cao-app:=eng-1"], ran)
        self.assertEqual((ran[-1][0], ran[-1][-1]), ("osascript", "/dev/ttys002"))
        self.assertIn('"Terminal"', ran[-1][2])

    def test_the_app_comes_forward_when_its_tab_cannot(self):
        ran = self.show("200 70 /dev/ttys002", script=1)
        self.assertEqual(ran[-1], ["open", "/Applications/Terminal.app"])
        ran = self.show("200 70 /dev/ttys002", app="/Applications/Ghostty.app")
        self.assertEqual(ran[-1], ["open", "/Applications/Ghostty.app"])
        self.assertNotIn("osascript", [argv[0] for argv in ran])

    def test_a_new_terminal_opens_only_if_none_shows_the_session(self):
        script = Path(self.show("")[-1][1])
        self.assertIn("exec tmux attach -t '=cao-app'", script.read_text())
        self.assertTrue(script.stat().st_mode & 0o100)

    def test_nothing_opens_without_a_session(self):
        self.assertEqual([argv[1] for argv in self.show(session=1)], ["has-session"])


class FakeWindow:
    """The window's side of the pipes: ``act`` is the human, ``until`` waits for a drawing."""

    def __init__(self):
        self.lines: queue.Queue[str | None] = queue.Queue()
        self.drawn: queue.Queue[dict[str, Any]] = queue.Queue()
        self.stdin = self
        self.stdout = iter(self.lines.get, None)

    def write(self, line):
        self.drawn.put(json.loads(line))

    def flush(self):
        pass

    def act(self, what, **more):
        self.lines.put(json.dumps({"do": what, **more}) + "\n")

    def close(self):
        self.lines.put(None)

    def until(self, **wanted):
        while True:
            state = self.drawn.get(timeout=5)
            if all(state[k] == v for k, v in wanted.items()):
                return state


class PetTests(unittest.TestCase):
    def run_pet(self, fetch, demo=False, runner=lambda argv: Done(EMPTY)):
        window = FakeWindow()
        fast = mock.patch.multiple(
            pet, _LOOK_SECONDS=0.01, _LOOK_SECONDS_WAITING=0.01, _DEMO_SECONDS=0.05
        )
        fast.start()
        self.addCleanup(fast.stop)
        self.pet = pet.Pet("cao-app", cast(Any, window), Path("unused"), fetch, runner, demo)
        self.failure = None

        def run():
            try:
                self.pet.run()
            except Exception as e:
                self.failure = e

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        self.addCleanup(window.close)
        return window

    def test_a_whole_conversation(self):
        server = Server("Old.", general="completed")
        window = self.run_pet(server)
        window.until(mood="done", full="Old.", open=True)
        window.act("send", text="  go on ")
        window.until(title="Sending…", text="“go on”")
        window.until(title="Got it. Working on it")
        server.team["general"], server.last = "processing", "New."
        while not self.pet._talk._worked:
            time.sleep(0.01)
        server.team["general"] = "completed"
        window.until(full="New.", expanded=True)
        self.assertEqual(server.posted, ["/terminals/general/input?message=go%20on"])
        window.close()
        self.thread.join(5)
        self.assertFalse(self.thread.is_alive())
        self.assertIsNone(self.failure)

    def test_a_refused_message_is_handed_back_as_typed(self):
        window = self.run_pet(Server(general="completed"), runner=lambda argv: Done("menu"))
        window.act("send", text="go ")
        self.assertEqual(window.until(giveBack="go ")["note"], pet_terminal.NO_BOX)

    def test_the_demo_shows_every_mood_and_sends_nothing(self):
        window = self.run_pet(mock.Mock(side_effect=AssertionError("asked the server")), demo=True)
        for mood in ("working", "question", "done", "problem", "asleep"):
            window.until(mood=mood)
        window.act("send", text="hello")
        window.until(note=pet._DEMO_NOTE)

    def test_a_pet_that_cannot_look_ends_instead_of_showing_old_news(self):
        self.run_pet(mock.Mock(side_effect=KeyError("id")))
        self.thread.join(5)
        self.assertIsInstance(self.failure, KeyError)


class StartTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.ran: list[str] = []

    def lock(self, session):
        held = pet.lock(self.cache, session)
        assert held is not None
        return held

    def compiler(self, argv):
        self.ran.append(argv[0])
        if argv[0] == "swiftc":
            Path(argv[-1]).write_text("program")
        return Done()

    def test_the_window_is_built_once(self):
        first = pet.build_window(self.cache, self.compiler)
        self.assertEqual(first.read_text(), "program")
        self.assertEqual(pet.build_window(self.cache, self.compiler), first)
        self.assertEqual(self.ran, ["xcode-select", "swiftc"])

    def test_missing_tools_and_a_failed_build_say_what_to_do(self):
        with self.assertRaisesRegex(pet.PetError, "xcode-select --install"):
            pet.build_window(self.cache, lambda argv: Done(returncode=2))
        broken = lambda argv: Done("", int(argv[0] == "swiftc"), "error: no such module")  # noqa: E731
        with self.assertRaisesRegex(pet.PetError, "no such module"):
            pet.build_window(self.cache, broken)
        self.assertEqual(list(self.cache.rglob("caokit-pet*")), [])

    def test_a_session_has_one_pet(self):
        held = self.lock("cao-app")
        self.assertIsNone(pet.lock(self.cache, "cao-app"))
        self.lock("cao-other").close()
        with (
            mock.patch.object(pet, "cache_dir", return_value=self.cache),
            mock.patch.object(sys, "platform", "darwin"),
        ):
            said = pet.start("cao-app", runner=mock.Mock(side_effect=AssertionError))
        self.assertIn("already", said)
        held.close()
        self.lock("cao-app").close()

    def test_a_pet_that_closes_right_away_is_reported_with_its_error(self):
        with (
            mock.patch.object(pet, "cache_dir", return_value=self.cache),
            mock.patch.object(pet, "build_window", return_value=Path("/no/such/window")),
            mock.patch.object(pet, "_START_SECONDS", 20),
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.dict("os.environ", {"HOME": str(self.cache)}),
            self.assertRaisesRegex(pet.PetError, "closed right away(.|\n)*/no/such/window"),
        ):
            pet.start("cao-app")

    def test_the_command_reports_a_failure(self):
        err = io.StringIO()
        with (
            mock.patch.object(cli, "_session_of", return_value=(self.cache, "general", "app")),
            mock.patch.object(cli, "start_pet", side_effect=pet.PetError("no tools")) as start,
            contextlib.redirect_stderr(err),
        ):
            self.assertEqual(cli.main(["pet", str(self.cache), "--demo"]), 1)
        start.assert_called_once_with("cao-app", True)
        self.assertEqual(err.getvalue(), "error: no pet: no tools\n")


class WindowSourceTests(unittest.TestCase):
    source = resources.files("caokit") / "data" / "pet" / "window.swift"

    def test_both_sides_use_the_same_names(self):
        code = self.source.read_text(encoding="utf-8")
        shown = code[code.index("struct Shown") : code.index("}\n", code.index("struct Shown"))]
        self.assertEqual(set(re.findall(r"var (\w+)", shown)), set(Conversation().state()))
        done = set(re.findall(r'tell\("(\w+)"', code))
        self.assertEqual(done, {"toggle", "expand", "terminal", "send"})

    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs Swift")
    def test_the_window_compiles_without_warnings(self):
        argv = ["swiftc", "-typecheck", "-swift-version", "5", str(self.source)]
        done = subprocess.run(argv, capture_output=True, text=True, timeout=300)
        self.assertEqual((done.returncode, done.stderr), (0, ""))


if __name__ == "__main__":
    unittest.main()
