import json
import os
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from caokit.inbox import INBOX, post, take, watch, watch_command
from caokit.install import render_agents, render_all
from tests.test_session import good_config


def config(general="claude"):
    cfg = good_config()
    cfg.roles["general"].tool = general
    return cfg


class InboxCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve()
        self.folder = self.repo / INBOX
        self.folder.mkdir(parents=True)

    def report(self, name, text, age=5.0):
        path = self.folder / name
        path.write_text(text)
        then = time.time() - age
        os.utime(path, (then, then))
        return path


class TakeTests(InboxCase):
    def test_reports_arrive_once_oldest_first_and_are_kept(self):
        self.report("new.md", "second", age=5)
        self.report("old.md", "first", age=50)
        text = take(self.folder)
        self.assertLess(text.index("first"), text.index("second"))
        self.assertIn("not from the human", text)
        self.assertEqual(take(self.folder), "")
        kept = sorted(p.read_text() for p in (self.folder / "read").iterdir())
        self.assertEqual(kept, ["first", "second"])

    def test_a_report_that_may_be_half_written_waits(self):
        self.report("fresh.md", "partial", age=0)
        self.report("empty.md", "")
        self.assertEqual(take(self.folder), "")
        self.assertTrue((self.folder / "fresh.md").exists())

    def test_a_reused_name_does_not_replace_the_kept_report(self):
        for text in ("one", "two"):
            self.report("TASK-1.md", text)
            self.assertIn(text, take(self.folder))
        self.assertEqual(len(list((self.folder / "read").iterdir())), 2)

    def test_a_long_report_is_cut_but_kept_whole(self):
        self.report("long.md", "x" * 9000)
        self.assertLess(len(take(self.folder)), 5000)
        self.assertEqual(len(next((self.folder / "read").iterdir()).read_text()), 9000)

    def test_links_and_other_files_are_ignored(self):
        secret = self.repo / "secret.txt"
        secret.write_text("secret")
        (self.folder / "link.md").symlink_to(secret)
        self.report("notes.txt", "not a report")
        self.assertEqual(take(self.folder), "")


class WatchTests(InboxCase):
    def test_it_returns_a_report_that_arrives_while_it_waits(self):
        def sleep(_):
            self.report("TASK-1.md", "done")

        self.assertIn("done", watch(self.repo, sleep=sleep))

    def test_an_older_watcher_leaves_the_report_to_the_newer_one(self):
        def sleep(_):
            (self.folder / ".watcher").write_text("newer")
            self.report("TASK-1.md", "done")

        self.assertEqual(watch(self.repo, sleep=sleep), "")
        self.assertTrue((self.folder / "TASK-1.md").exists())

    def test_a_watcher_left_behind_by_a_closed_session_takes_nothing(self):
        parents = iter([100, 1])
        self.report("TASK-1.md", "done")
        self.assertEqual(watch(self.repo, parent=lambda: next(parents)), "")
        self.assertTrue((self.folder / "TASK-1.md").exists())

    def test_it_leaves_quietly_when_the_inbox_is_deleted(self):
        self.assertEqual(watch(self.repo, sleep=lambda _: shutil.rmtree(self.folder)), "")

    def test_it_gives_up_in_time_and_stays_out_of_other_projects(self):
        self.assertEqual(watch(self.repo, wait=0), "")
        with tempfile.TemporaryDirectory() as other:
            self.assertEqual(watch(Path(other)), "")
            self.assertEqual(os.listdir(other), [])


class HookTests(InboxCase):
    def run_hook(self, cwd=None):
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
        # The installed package is importable under -I; in a checkout only PYTHONPATH finds it.
        command = watch_command().replace(" -I ", " ")
        src = str(Path(__file__).resolve().parents[1] / "src")
        env |= {"PYTHONPATH": src, "CLAUDE_PROJECT_DIR": str(self.repo)}
        return subprocess.run(
            ["/bin/sh", "-c", command],
            env=env,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=20,
            stdin=subprocess.DEVNULL,
        )

    def test_the_hook_hands_a_report_over_with_the_exit_code_that_wakes_claude(self):
        path = post(self.repo, "note", "the report")
        os.utime(path, (1, 1))
        r = self.run_hook(cwd="/")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("the report", r.stderr)

    def test_the_project_cannot_put_its_own_modules_in_front(self):
        self.assertIn("-I", shlex.split(watch_command()))


class ProfileTests(unittest.TestCase):
    def test_a_claude_general_gets_the_hook_and_workers_write_files(self):
        cfg = config()
        profiles = render_all(cfg)
        agents = render_agents(cfg, profiles)
        self.assertEqual(list(agents), ["general-claude"])
        front = agents["general-claude"].split("\n---\n", 1)[0]
        self.assertIn(
            "\nhooks:\n  Stop:\n    - hooks:\n        - type: command\n"
            f"          command: {json.dumps(watch_command())}\n          asyncRewake: true\n",
            front,
        )
        self.assertIn("\nnative_agent: general-claude\n", profiles["general-claude"])
        self.assertIn("## Receiving reports", profiles["general-claude"])
        for name in profiles.keys() - {"general-claude"}:
            self.assertIn("## Reporting to the General", profiles[name], name)
            self.assertNotIn("asyncRewake", profiles[name])

    def test_a_general_on_another_tool_keeps_send_message(self):
        cfg = config("antigravity")
        profiles = render_all(cfg)
        self.assertEqual(render_agents(cfg, profiles), {})
        self.assertNotIn(".caokit/inbox", "".join(profiles.values()))


if __name__ == "__main__":
    unittest.main()
