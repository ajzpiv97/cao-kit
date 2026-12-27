import json
import os
import subprocess
import unittest
from unittest import mock

from caokit import tasklist
from caokit.config import Binding, Config
from caokit.install import render_agents, render_all

from .test_cleanup import CompanyCase
from .test_worktrees import git


class TaskListCase(CompanyCase):
    def setUp(self):
        super().setUp()
        self.tasks = self.repo / ".caokit" / "tasks"
        self.tasks.mkdir()
        self.list = self.repo / ".caokit" / "TASKS.md"

    def task(self, number, state="APPROVED", title="Do it", extra=""):
        path = self.tasks / f"TASK-{number:04}-do-it.md"
        path.write_text(f"# TASK-{number:04}: {title}\n\n- **State:** {state}\n{extra}")
        return path

    def written(self):
        tasklist.write_list(self.repo)
        return self.list.read_text()


class RenderTests(TaskListCase):
    def test_open_tasks_are_listed_and_finished_ones_are_not(self):
        self.task(1, "ACCEPTED (2026-12-27, merged)")
        self.task(2, "IN_PROGRESS", "Photos | videos")
        self.task(3, "PROPOSED", extra="- **Depends on:** TASK-0001, TASK-0002\n")
        rows = [line for line in self.written().splitlines() if line.startswith("| TASK")]
        self.assertEqual(
            rows,
            [
                "| TASK-0002 | IN_PROGRESS | Photos \\| videos | - | `tasks/TASK-0002-do-it.md` |",
                "| TASK-0003 | PROPOSED | Do it | TASK-0002 | `tasks/TASK-0003-do-it.md` |",
            ],
        )

    def test_a_task_file_that_cannot_be_read_is_named_not_left_out(self):
        self.task(1, "ALMOST_DONE")
        (self.tasks / "TASK-0002-x.md").write_text("notes\n")
        (self.tasks / "TASK_TEMPLATE.md").write_text("# <TASK-ID>: <Title>\n")
        text = self.written()
        self.assertIn("`tasks/TASK-0001-do-it.md` is not listed: it has no line", text)
        self.assertIn("`tasks/TASK-0002-x.md` is not listed: it has no `# TASK-NNNN", text)
        self.assertNotIn("TEMPLATE", text)

    def test_a_loop_is_a_problem_and_the_tasks_are_still_listed(self):
        self.task(1, extra="- **Depends on:** TASK-0002\n")
        self.task(2, extra="- **Depends on:** TASK-0001\n")
        text = self.written()
        self.assertIn("dependency loop", text)
        self.assertEqual(text.count("| APPROVED |"), 2)

    def test_the_file_is_replaced_whole_and_nothing_else_is_left_behind(self):
        self.list.write_text("edited by hand")
        self.assertIn("No open tasks.", self.written())
        self.assertEqual(list((self.repo / ".caokit").glob(".TASKS*")), [])


class HookTests(TaskListCase):
    def save(self, path):
        return tasklist.on_save({"tool_input": {"file_path": str(path)}}, self.repo)

    def test_saving_a_task_file_updates_the_list(self):
        path = self.task(1, "PROPOSED")
        self.assertIsNone(self.save(path))
        self.assertIn("| PROPOSED |", self.list.read_text())
        self.assertIsNone(self.save(self.task(1, "ACCEPTED")))
        self.assertIn("No open tasks.", self.list.read_text())

    def test_the_general_hears_about_the_broken_file_it_saved_and_only_that_one(self):
        broken = self.task(1, "`APPROVED`")
        self.assertIn("TASK-0001-do-it.md is missing", self.save(broken) or "")
        self.assertIsNone(self.save(self.repo / "a.txt"))

    def test_a_folder_without_tasks_is_left_alone(self):
        self.tasks.rmdir()
        self.assertIsNone(self.save(self.repo / "a.txt"))
        self.assertFalse(self.list.exists())

    def test_the_installed_command_works(self):
        path = self.task(1, "`APPROVED`")
        # The test's own Python has no caokit installed, so drop -I to let PYTHONPATH work.
        r = subprocess.run(
            ["sh", "-c", tasklist.list_command().replace(" -I ", " ")],
            input=json.dumps({"tool_input": {"file_path": str(path)}}),
            env={**os.environ, "CLAUDE_PROJECT_DIR": str(self.repo)},
            capture_output=True,
            text=True,
        )
        self.assertEqual((r.returncode, "Fix the file" in r.stderr), (2, True), r.stderr)
        self.assertTrue(self.list.exists())

    def test_only_the_general_has_the_hook(self):
        roles = {
            "general": Binding("claude", "sonnet"),
            "engineer": Binding("claude", "opus", claude_servers=("x",)),
        }
        cfg = Config(roles=roles)
        agents = render_agents(cfg, render_all(cfg))
        self.assertEqual(agents["general-claude"].count("  PostToolUse:"), 1)
        self.assertEqual(agents["general-claude"].count("caokit.tasklist"), 1)
        self.assertEqual(agents["general-claude"].count("caokit.guard"), 2)
        self.assertNotIn("caokit.tasklist", agents["engineer-claude"])


class CommandTests(TaskListCase):
    def test_a_launch_accepts_merged_tasks_archives_them_and_writes_the_list(self):
        self.commit(self.add_folder("aaaa1111"))
        head = git(self.repo, "rev-parse", "cao/aaaa1111").strip()
        lines = f"- **Branch:** cao/aaaa1111\n- **Commit:** {head}\n- **Review:** CLEAN {head}\n"
        self.task(1, "REVIEW_READY", extra=lines)
        self.task(2, "REVIEW_READY", extra=lines.replace("CLEAN " + head, "PENDING"))
        self.task(3, "CANCELLED")
        self.task(4, "PROPOSED")
        git(self.repo, "merge", "-q", "cao/aaaa1111")
        code, _, err = self.run_cli("launch", str(self.repo))
        self.assertEqual(code, 0)
        self.assertIn("Accepted TASK-0001", err)
        self.assertIn("TASK-0002 is merged but not accepted", err)
        self.assertEqual(
            sorted(p.name[:9] for p in (self.tasks / "archive").iterdir()),
            ["TASK-0001", "TASK-0003"],
        )
        text = self.list.read_text()
        self.assertEqual([n for n in "1234" if f"| TASK-000{n} |" in text], ["2", "4"])

    def test_caokit_tasks_writes_the_list_too(self):
        self.task(1, "PROPOSED")
        self.run_cli("tasks", str(self.repo))
        self.assertIn("TASK-0001", self.list.read_text())

    def test_a_list_that_cannot_be_written_does_not_stop_a_launch(self):
        self.task(1)
        with mock.patch("caokit.cli.write_list", side_effect=OSError("disk full")):
            code, _, err = self.run_cli("launch", str(self.repo))
        self.assertEqual((code, [c[1] for c in self.calls]), (0, ["launch"]))
        self.assertIn("disk full", err)

    def test_a_project_without_tasks_launches_without_a_word(self):
        self.tasks.rmdir()
        code, _, err = self.run_cli("launch", str(self.repo))
        self.assertEqual((code, err), (0, ""))

    def test_a_dry_run_changes_nothing(self):
        self.task(1, "CANCELLED")
        self.run_cli("restart", str(self.repo), "--dry-run")
        self.assertFalse(self.list.exists())
        self.assertFalse((self.tasks / "archive").exists())

    def test_long_notes_are_reported_at_launch(self):
        notes = self.repo / ".caokit" / "BACKLOG.md"
        notes.write_text("x" * 9_000)
        self.assertNotIn("BACKLOG", self.run_cli("launch", str(self.repo))[1])
        notes.write_text("x" * 33_000)
        self.assertIn("BACKLOG.md is long (33 KB)", self.run_cli("launch", str(self.repo))[1])


if __name__ == "__main__":
    unittest.main()
