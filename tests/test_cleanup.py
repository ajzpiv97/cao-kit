import contextlib
import io
import json
import re
import subprocess
import unittest
from unittest import mock

from caokit import cleanup, cli, guard, worktrees
from caokit.adapters import default_runner
from caokit.config import Binding, Config, dump_config
from caokit.install import render_agents, render_all
from caokit.render import load_role
from caokit.sessions import is_running

from .test_worktrees import FolderCase, git


class CompanyCase(FolderCase):
    """A project with workers' folders and a stand-in CAO that deletes them like the real one."""

    GENERAL = "00000000"

    def setUp(self):
        super().setUp()
        self.cfg = self.repo.parent / "caokit.toml"
        roles = {
            "general": Binding("claude", "sonnet"),
            "engineer": Binding("claude", "opus"),
            "scout": Binding("antigravity", "gemini-3.8-flash-medium"),
            "inspector": Binding("antigravity", "gemini-4-argon-high"),
        }
        self.cfg.write_text(dump_config(Config(roles=roles)))
        (self.repo / ".caokit").mkdir()
        (self.repo / ".caokit" / "caokit.toml").write_text(
            'schema = 1\n[project]\nname = "pj"\n[tasks]\nworktrees = true\n'
        )
        (self.repo / ".gitignore").write_text(".cao/\n.caokit/\n.env*\nnode_modules/\n")
        git(self.repo, "commit", "-qam", "ignore caokit")
        self.running: set[str] = set()
        self.calls: list[list[str]] = []
        self.shutdown_code = 0
        self.delete_status = "200"
        self.tmux_sessions = ""
        for target in ("cli", "cleanup", "guard"):
            patcher = mock.patch(f"caokit.{target}.is_running", side_effect=self.is_running)
            patcher.start()
            self.addCleanup(patcher.stop)

    def is_running(self, terminal, runner=None):
        return terminal in self.running

    def worker(self, name, running=True):
        if running:
            self.running.add(name)
        return self.add_folder(name)

    def cao(self, argv):
        """Stand in for ``cli._run``: only CAO is fake, its git commands are real."""
        self.calls.append(list(argv))
        if argv[:2] == ["cao", "shutdown"] and self.shutdown_code == 0:
            for name in sorted(self.running):
                self.cao_deletes(name)
            self.running.clear()
        return self.shutdown_code if argv[1] == "shutdown" else 0

    def http(self, argv):
        """Stand in for ``cli._capture``."""
        if "DELETE" in argv:
            self.calls.append(list(argv))
            if self.delete_status == "200":
                name = argv[-1].rpartition("/")[2]
                self.cao_deletes(name)
                self.running.discard(name)
            return 0, self.delete_status
        if argv[0] == "curl":
            ids = [self.GENERAL, *sorted(self.running)] if self.running else []
            return 0, json.dumps([{"id": i} for i in ids])
        return 0, self.tmux_sessions if argv[:2] == ["tmux", "list-sessions"] else ""

    def run_cli(self, *argv, answer=None):
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch("caokit.cli._run", side_effect=self.cao),
            mock.patch("caokit.cli._capture", side_effect=self.http),
            mock.patch("sys.stdin") as stdin,
            mock.patch("builtins.input", return_value=answer or ""),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            stdin.isatty.return_value = answer is not None
            code = cli.main(["--config", str(self.cfg), *argv])
        return code, out.getvalue(), err.getvalue()

    def snapshot(self):
        """Everything a dry run must not change: files, branches, locks and agents."""
        files = {
            str(p.relative_to(self.repo)): p.read_bytes()
            for p in self.repo.rglob("*")
            if p.is_file() and p.name != "index"  # `git status` refreshes its own cache
        }
        listed = git(self.repo, "worktree", "list", "--porcelain")
        return files, git(self.repo, "for-each-ref"), listed, set(self.running)


class StopTests(CompanyCase):
    def test_stop_keeps_every_folder_and_says_which_hold_unsaved_work(self):
        a, b = self.worker("aaaa1111"), self.worker("bbbb2222")
        self.commit(b)
        (a / "new.txt").write_text("precious")
        code, out, _ = self.run_cli("stop", str(self.repo))
        self.assertEqual((code, self.running), (0, set()))
        self.assertEqual((a / "new.txt").read_text(), "precious")
        self.assertTrue(b.exists())
        self.assertIn("Stopping 3 agents", out)
        self.assertIn("Kept 2 folders:", out)
        self.assertIn("aaaa1111  cao/aaaa1111  1 UNSAVED file\n", out)
        self.assertIn("bbbb2222  cao/bbbb2222  everything committed\n", out)

    def test_after_a_stop_a_new_worker_can_take_the_branch(self):
        self.commit(self.worker("aaaa1111"))
        self.run_cli("stop", str(self.repo))
        git(self.worker("bbbb2222"), "checkout", "-q", "cao/aaaa1111")

    def test_nothing_is_stopped_if_a_folder_cannot_be_protected(self):
        a = self.worker("aaaa1111")
        error = worktrees.ProtectError(f"could not protect {a}\n  git said: disk full")
        for argv in (["stop"], ["restart"], ["stop", "--worker", "aaaa1111"]):
            with mock.patch("caokit.worktrees.protect", side_effect=error):
                code, _, err = self.run_cli(argv[0], str(self.repo), *argv[1:])
            self.assertEqual((code, self.calls), (1, []), argv)
            self.assertIn("nothing was stopped", err)
            self.assertIn("disk full", err)

    def test_a_stop_that_fails_leaves_the_folders_protected(self):
        # CAO may still be tearing the session down when its client gives up.
        self.worker("aaaa1111")
        self.shutdown_code = 1
        code, out, err = self.run_cli("stop", str(self.repo))
        self.assertEqual(code, 1)
        self.assertNotIn("Stopped.", out)
        self.assertIn("may still be running", err)
        f = self.folder("aaaa1111")
        self.assertIsNotNone(f.lock)
        self.assertEqual(git(f.path, "branch", "--show-current").strip(), "cao/aaaa1111")

    def test_stop_worker_keeps_its_folder_and_leaves_the_others_alone(self):
        a = self.worker("aaaa1111")
        self.worker("bbbb2222")
        (a / "new.txt").write_text("precious")
        code, out, _ = self.run_cli("stop", str(self.repo), "--worker", "aaaa1111")
        self.assertEqual((code, self.running), (0, {"bbbb2222"}))
        self.assertTrue((a / "new.txt").exists())
        self.assertIn("Its folder was kept", out)
        self.assertIn("1 UNSAVED file", out)
        self.assertIsNone(self.folder("bbbb2222").lock)

    def test_a_worker_the_server_refuses_to_stop_stays_protected(self):
        self.worker("aaaa1111")
        self.delete_status = "409"
        code, _, err = self.run_cli("stop", str(self.repo), "--worker", "aaaa1111")
        self.assertEqual((code, "409" in err), (1, True))
        self.assertIsNotNone(self.folder("aaaa1111").lock)


class RestartTests(CompanyCase):
    def test_restart_stops_then_launches_and_keeps_the_files(self):
        a = self.worker("aaaa1111")
        (a / "new.txt").write_text("precious")
        code, out, _ = self.run_cli("restart", str(self.repo))
        self.assertEqual((code, [c[1] for c in self.calls]), (0, ["shutdown", "launch"]))
        self.assertTrue((a / "new.txt").exists())
        self.assertIn("1 kept folder has UNSAVED work:\n  aaaa1111", out)

    def test_restart_does_not_launch_after_a_failed_stop(self):
        self.shutdown_code = 1
        code, _, err = self.run_cli("restart", str(self.repo))
        self.assertEqual((code, [c[1] for c in self.calls]), (1, ["shutdown"]))
        self.assertIn("nothing was started", err)

    def test_a_wrong_prompt_file_is_found_before_anything_is_stopped(self):
        code, _, err = self.run_cli("restart", str(self.repo), "--prompt-file", "/nope.md")
        self.assertEqual((code, self.calls, "nope.md" in err), (1, [], True))


class LaunchNoticeTests(CompanyCase):
    def notes(self):
        return [p.read_text() for p in (self.repo / ".caokit" / "inbox").glob("*.md")]

    def test_a_claude_general_gets_the_list_in_its_inbox_once(self):
        (self.worker("aaaa1111", running=False) / "new.txt").write_text("x")
        self.add_folder("bbbb2222")  # nothing unsaved, so nothing to say
        with mock.patch("caokit.cli.watches_inbox", return_value=True):
            self.run_cli("launch", str(self.repo))
            _, out, _ = self.run_cli("launch", str(self.repo))
        self.assertIn("The General gets this list too", out)
        (note,) = self.notes()
        self.assertIn(str(self.folder("aaaa1111").path), note)
        self.assertNotIn("bbbb2222", note)

    def test_the_list_goes_with_the_first_message_if_there_is_one(self):
        (self.worker("aaaa1111", running=False) / "new.txt").write_text("x")
        prompt = self.repo.parent / "p.md"
        prompt.write_text("do the thing")
        self.run_cli("launch", str(self.repo), "--prompt-file", str(prompt))
        sent = self.calls[0][-1]
        self.assertTrue(sent.startswith("do the thing\n"))
        self.assertIn("aaaa1111", sent)

    def test_the_human_is_asked_to_pass_it_on_to_another_general(self):
        (self.worker("aaaa1111", running=False) / "new.txt").write_text("x")
        with mock.patch("caokit.cli.watches_inbox", return_value=False):
            _, out, _ = self.run_cli("launch", str(self.repo))
        self.assertIn("Tell the General about it", out)
        self.assertEqual(self.notes(), [])

    def test_nothing_is_said_without_unsaved_work_or_about_a_running_worker(self):
        self.worker("aaaa1111", running=False)
        (self.worker("bbbb2222") / "new.txt").write_text("x")
        _, out, _ = self.run_cli("launch", str(self.repo))
        self.assertNotIn("UNSAVED", out)


class TeamFileTests(CompanyCase):
    """``TEAM.md`` lists the workers of one session, so a new session starts without rows."""

    OLD = "# Active Team\n\n| `engineer-claude` | claude | `aaaa1111` | TASK-0009 |\n"

    def setUp(self):
        super().setUp()
        self.team = self.repo / ".caokit" / "TEAM.md"
        self.previous = self.repo / ".caokit" / "TEAM-previous.md"
        self.team.write_text(self.OLD)

    def test_a_new_session_starts_with_an_empty_team_and_keeps_the_last_one(self):
        for command in ("launch", "restart"):
            self.team.write_text(self.OLD)
            _, out, _ = self.run_cli(command, str(self.repo))
            self.assertNotIn("aaaa1111", self.team.read_text(), command)
            self.assertIn("| Profile |", self.team.read_text(), command)
            self.assertEqual(self.previous.read_text(), self.OLD, command)
            self.assertIn("TEAM-previous.md", out, command)

    def test_an_unused_team_file_does_not_replace_the_last_one(self):
        self.run_cli("launch", str(self.repo))
        _, out, _ = self.run_cli("launch", str(self.repo))
        self.assertEqual(self.previous.read_text(), self.OLD)
        self.assertNotIn("TEAM", out)

    def test_the_team_of_a_running_session_is_left_alone(self):
        self.tmux_sessions = "mine\ncao-pj\n"
        self.run_cli("launch", str(self.repo))
        self.assertEqual(self.team.read_text(), self.OLD)

    def test_nothing_changes_on_a_dry_run_or_a_failed_stop(self):
        self.run_cli("restart", str(self.repo), "--dry-run")
        self.shutdown_code = 1
        self.run_cli("restart", str(self.repo))
        self.assertEqual(self.team.read_text(), self.OLD)

    def test_a_project_without_the_file_can_launch(self):
        self.team.unlink()
        code, _, _ = self.run_cli("launch", str(self.repo))
        self.assertEqual((code, self.previous.exists()), (0, False))


class DryRunTests(CompanyCase):
    def test_a_dry_run_changes_nothing(self):
        (self.worker("aaaa1111") / "new.txt").write_text("x")
        self.worker("bbbb2222", running=False)
        before = self.snapshot()
        for argv, says in (
            (["stop"], "Would stop 2 agents."),
            (["stop", "--worker", "aaaa1111"], "Would stop worker aaaa1111."),
            (["restart"], "Then a new General would start."),
            (["cleanup"], "Would delete:\n  folder bbbb2222"),
        ):
            code, out, _ = self.run_cli(argv[0], str(self.repo), *argv[1:], "--dry-run")
            self.assertEqual((code, self.calls), (0, []), argv)
            self.assertIn(says, out)
            self.assertIn("Dry run: nothing was", out)
            self.assertEqual(self.snapshot(), before, argv)


class CleanupTests(CompanyCase):
    def test_deletes_finished_work_and_keeps_everything_else(self):
        self.worker("aaaa1111", running=False)  # finished
        self.commit(self.worker("bbbb2222", running=False))  # committed, not merged
        (self.worker("cccc3333", running=False) / "new.txt").write_text("x")
        (self.worker("dddd4444", running=False) / ".env.local").write_text("S=1")
        self.worker("eeee5555")  # running
        (self.repo / ".cao/worktrees/ffff6666").mkdir()  # broken
        self.add_folder("gggg7777")
        git(self.repo, "worktree", "lock", str(self.repo / ".cao/worktrees/gggg7777"))
        code, out, err = self.run_cli("cleanup", str(self.repo), "--yes")
        self.assertEqual((code, err), (0, ""))
        left = {f.id for f in worktrees.list_folders(self.repo)}
        self.assertEqual(left, {"cccc3333", "dddd4444", "eeee5555", "ffff6666", "gggg7777"})
        branches = {b.name for b in worktrees.list_branches(self.repo)}
        kept = ("bbbb2222", "cccc3333", "dddd4444", "eeee5555", "gggg7777")
        self.assertEqual(branches, {f"cao/{i}" for i in kept})
        for line in (
            "branch cao/bbbb2222  1 unmerged commit",
            "folder cccc3333  1 UNSAVED file",
            "folder dddd4444  holds .env.local",
            "folder eeee5555  its agent is still running",
            "folder ffff6666  broken, can't check for unsaved work",
            "folder gggg7777  you locked it",
        ):
            self.assertIn(line, out)

    def test_works_on_the_folders_a_stop_kept(self):
        a = self.worker("aaaa1111")
        self.run_cli("stop", str(self.repo))
        self.run_cli("cleanup", str(self.repo), "--yes")
        self.assertFalse(a.exists())
        self.assertEqual(worktrees.list_branches(self.repo), [])

    def test_asks_first_and_enter_means_no(self):
        a = self.worker("aaaa1111", running=False)
        for answer in ("", "n", "what"):
            _, out, _ = self.run_cli("cleanup", str(self.repo), answer=answer)
            self.assertIn("Nothing was deleted.", out)
            self.assertTrue(a.exists())
        self.run_cli("cleanup", str(self.repo), answer="y")
        self.assertFalse(a.exists())

    def test_deletes_nothing_when_nobody_can_answer(self):
        a = self.worker("aaaa1111", running=False)
        code, out, _ = self.run_cli("cleanup", str(self.repo))
        self.assertEqual((code, a.exists()), (0, True))
        self.assertIn("nobody can answer", out)

    def test_unsaved_work_goes_only_when_named_with_discard(self):
        a = self.worker("aaaa1111", running=False)
        b = self.worker("bbbb2222", running=False)
        self.commit(a)
        for path in (a, b):
            (path / "new.txt").write_text("x")
        self.run_cli("cleanup", str(self.repo), "--yes", "--only", "aaaa1111")
        self.assertTrue(a.exists())
        code, _, err = self.run_cli("cleanup", str(self.repo), "--yes", "--discard")
        self.assertEqual((code, "--only" in err, a.exists()), (2, True, True))
        argv = ["cleanup", str(self.repo), "--yes", "--only", "aaaa1111", "--discard"]
        _, out, _ = self.run_cli(*argv)
        self.assertIn("folder aaaa1111", out)
        self.assertIn("1 UNSAVED file", out)
        self.assertEqual((a.exists(), b.exists()), (False, True))
        self.assertIn("cao/aaaa1111", git(self.repo, "branch"))  # its commit is not merged

    def test_discard_never_touches_a_running_worker(self):
        a = self.worker("aaaa1111")
        self.run_cli("cleanup", str(self.repo), "--yes", "--only", "aaaa1111", "--discard")
        self.assertTrue(a.exists())

    def test_a_broken_folder_can_be_named_and_an_unknown_one_is_an_error(self):
        stray = self.repo / ".cao/worktrees/ffff6666"
        stray.mkdir(parents=True)
        (stray / "x").write_text("x")
        self.run_cli("cleanup", str(self.repo), "--yes", "--only", "ffff6666", "--discard")
        self.assertFalse(stray.exists())
        for name in ("ffff6666", "..", "../.."):
            argv = ["cleanup", str(self.repo), "--yes", "--only", name, "--discard"]
            code, _, err = self.run_cli(*argv)
            self.assertEqual((code, "no worker folder" in err), (1, True))
        self.assertTrue((self.repo / "a.txt").exists())

    def test_work_saved_after_the_list_was_made_is_kept(self):
        a = self.worker("aaaa1111", running=False)
        b = self.worker("bbbb2222", running=False)
        (b / "new.txt").write_text("x")
        plan = cleanup.plan_cleanup(self.repo)
        named = cleanup.plan_cleanup(self.repo, ["bbbb2222"], discard=True)
        (a / "late.txt").write_text("x")
        (b / "late.txt").write_text("x")
        deleted, failed = cleanup.apply_cleanup(self.repo, plan)
        self.assertEqual((deleted, len(failed)), ([], 2))  # the folder and its branch
        _, failed = cleanup.apply_cleanup(self.repo, named, ["bbbb2222"], discard=True)
        self.assertIn("changed after it was listed", failed[0][1])
        self.assertTrue((a / "late.txt").exists() and (b / "late.txt").exists())

    def test_hidden_new_files_are_still_kept_by_git_itself(self):
        a = self.worker("aaaa1111", running=False)
        git(self.repo, "config", "status.showUntrackedFiles", "no")
        worktrees.protect(self.repo)
        clean = self.folder("aaaa1111")
        (a / "late.txt").write_text("x")
        said = worktrees.remove(self.repo, clean)
        self.assertIn("untracked", said or "")
        self.assertTrue((a / "late.txt").exists())
        self.assertEqual(self.folder("aaaa1111").lock, clean.lock)

    def test_a_folder_deleted_by_hand_is_forgotten(self):
        a = self.worker("aaaa1111", running=False)
        worktrees.protect(self.repo)
        subprocess.run(["rm", "-r", str(a)], check=True)
        code, _, err = self.run_cli("cleanup", str(self.repo), "--yes")
        self.assertEqual((code, err), (0, ""))
        self.assertNotIn("aaaa1111", git(self.repo, "worktree", "list"))
        self.assertEqual(worktrees.list_branches(self.repo), [])

    def test_nothing_counts_as_merged_while_no_branch_is_checked_out(self):
        self.commit(self.worker("aaaa1111", running=False))
        git(self.repo, "checkout", "-q", "--detach", "cao/aaaa1111")  # to look at the work
        _, out, _ = self.run_cli("cleanup", str(self.repo), "--yes")
        self.assertIn("cao/aaaa1111", git(self.repo, "branch"))
        self.assertIn("branch cao/aaaa1111  no branch is checked out", out)

    def test_an_env_file_inside_an_ignored_folder_is_kept(self):
        a = self.worker("aaaa1111", running=False)
        for name in ("local/deep/.env", "node_modules/pkg/.env"):
            (a / name).parent.mkdir(parents=True)
            (a / name).write_text("S=1")
        (self.repo / ".git" / "info" / "exclude").write_text("local/\n")
        self.assertEqual(self.folder("aaaa1111").env_files, ("local/deep/.env",))
        self.run_cli("cleanup", str(self.repo), "--yes")
        self.assertTrue((a / "local/deep/.env").exists())

    def test_a_folder_with_another_worktree_inside_is_kept(self):
        outer = self.worker("aaaa1111", running=False)
        inner = outer / ".cao" / "worktrees" / "bbbb2222"
        git(outer, "worktree", "add", "-q", "-b", "cao/bbbb2222", str(inner))
        (inner / "new.txt").write_text("precious")
        for extra in ([], ["--only", "aaaa1111", "--discard"]):
            _, out, _ = self.run_cli("cleanup", str(self.repo), "--yes", *extra)
            self.assertIn("folder aaaa1111  bbbb2222 is inside it", out)
            self.assertTrue((inner / "new.txt").exists())

    def test_edits_git_was_told_to_ignore_count_as_unsaved(self):
        for name, flag in (("aaaa1111", "--skip-worktree"), ("bbbb2222", "--assume-unchanged")):
            path = self.worker(name, running=False)
            git(path, "update-index", flag, "a.txt")
            (path / "a.txt").write_text("local edit")
            self.assertEqual(self.folder(name).unsaved, ("a.txt",), flag)
        self.run_cli("cleanup", str(self.repo), "--yes")
        self.assertEqual(len(worktrees.list_folders(self.repo)), 2)

    def test_a_branch_git_cannot_compare_is_kept(self):
        self.worker("aaaa1111", running=False)

        def runner(argv):
            if "rev-list" in argv:
                return subprocess.CompletedProcess(argv, 128, "", "fatal: bad object")
            return default_runner(argv)

        plan = cleanup.plan_cleanup(self.repo, runner=runner)
        self.assertEqual(plan.branches, [])


class ContinueTests(CompanyCase):
    """The commands the engineer's instructions give for taking over a kept folder."""

    def test_the_documented_commands_copy_everything_whatever_was_staged(self):
        old = self.worker("aaaa1111")
        (old / "bin.dat").write_bytes(bytes(range(256)))
        self.commit(old)
        (old / "a.txt").write_text("staged\n")
        (old / "bin.dat").write_bytes(bytes(reversed(range(256))))
        (old / "pkg").mkdir()
        (old / "pkg" / "staged.py").write_text("1\n")
        git(old, "add", "-A")
        (old / "pkg" / "staged.py").write_text("2\n")
        (old / "work.txt").unlink()
        (old / "new dir").mkdir()
        (old / "new dir" / "n.txt").write_text("n\n")
        self.run_cli("stop", str(self.repo))
        new = self.worker("bbbb2222")
        text = load_role("engineer").split("### Continuing a kept folder")[1].split("\n## ")[0]
        commands = [
            c.replace("<kept folder>", str(old)).replace("<branch>", "cao/aaaa1111")
            for c in re.findall(r"`(git [^`]+)`", text)
        ]

        def sh(command):
            r = subprocess.run(
                command, shell=True, cwd=new, check=True, capture_output=True, text=True
            )
            return r.stdout.splitlines()

        checkout, _detach, copy, new_files, add, mine, theirs = commands
        sh(checkout)
        sh(copy)
        names = sh(new_files)
        self.assertEqual(names, ["new dir/n.txt"])
        for name in names:
            (new / name).parent.mkdir(parents=True, exist_ok=True)
            (new / name).write_bytes((old / name).read_bytes())
        sh(add)
        self.assertEqual(sorted(sh(mine)), sorted(sh(theirs) + names))
        for name in ("a.txt", "bin.dat", "pkg/staged.py", "new dir/n.txt"):
            self.assertEqual((new / name).read_bytes(), (old / name).read_bytes(), name)
        self.assertFalse((new / "work.txt").exists())


class GuardTests(CompanyCase):
    def event(self, tool, when="PreToolUse", **given):
        name = f"mcp__cao-mcp-server__{tool}"
        return {"hook_event_name": when, "tool_name": name, "tool_input": given}

    def test_closing_a_worker_keeps_its_folder_and_frees_the_branch(self):
        a = self.worker("aaaa1111")
        self.commit(a)
        (a / "new.txt").write_text("precious")
        self.assertIsNone(
            guard.check(self.event("delete_terminal", terminal_id="aaaa1111"), self.repo)
        )
        self.cao_deletes("aaaa1111")
        self.running.clear()
        after = self.event("delete_terminal", "PostToolUse", terminal_id="aaaa1111")
        self.assertIsNone(guard.check(after, self.repo))
        self.assertTrue((a / "new.txt").exists())
        git(self.worker("bbbb2222"), "checkout", "-q", "cao/aaaa1111")

    def test_a_worker_that_did_not_stop_keeps_its_branch(self):
        a = self.worker("aaaa1111")
        guard.check(self.event("delete_terminal", terminal_id="aaaa1111"), self.repo)
        after = self.event("delete_terminal", "PostToolUse", terminal_id="aaaa1111")
        guard.check(after, self.repo)
        self.assertEqual(git(a, "branch", "--show-current").strip(), "cao/aaaa1111")

    def test_a_worker_is_protected_from_the_moment_it_is_assigned(self):
        # Then it does not matter who closes it: itself, `cao shutdown` or CAO's web page.
        a = self.worker("aaaa1111")
        (a / "new.txt").write_text("precious")
        after = self.event("assign", "PostToolUse", use_worktree=True)
        self.assertIsNone(guard.check(self.event("assign", use_worktree=True), self.repo))
        self.assertIsNone(guard.check(after, self.repo))
        self.cao_deletes("aaaa1111")
        self.assertTrue((a / "new.txt").exists())

    def test_a_target_host_does_not_switch_the_protection_off(self):
        for host in ("localhost", "127.0.0.1", " "):
            a = self.add_folder("aaaa1111")
            given = {"terminal_id": "aaaa1111", "target_host": host}
            guard.check(self.event("delete_terminal", **given), self.repo)
            self.cao_deletes("aaaa1111")
            self.assertTrue(a.exists(), host)
            git(self.repo, "worktree", "remove", "-f", "-f", str(a))
            git(self.repo, "branch", "-D", "cao/aaaa1111")

    def test_a_folder_that_cannot_be_protected_blocks_the_call(self):
        self.worker("aaaa1111")
        with mock.patch("caokit.guard.protect", side_effect=worktrees.ProtectError("disk full")):
            why = guard.check(self.event("delete_terminal", terminal_id="aaaa1111"), self.repo)
        self.assertIn("Not closed", why or "")
        self.assertIn("disk full", why or "")

    def test_only_a_handoff_with_its_own_folder_is_blocked(self):
        self.assertIsNone(guard.check(self.event("handoff"), self.repo))
        self.assertIsNone(guard.check(self.event("handoff", use_worktree=False), self.repo))
        self.assertIn(
            "assign", guard.check(self.event("handoff", use_worktree=True), self.repo) or ""
        )

    def test_the_installed_command_blocks_on_bad_input_and_on_a_missing_caokit(self):
        def run(command, text):
            return subprocess.run(["sh", "-c", command], input=text, capture_output=True, text=True)

        self.assertEqual(run("/no/such/python -m caokit.guard || exit 2", "{}").returncode, 2)
        # The test's own Python has no caokit installed, so drop -I to let PYTHONPATH work.
        command = guard.guard_command().replace(" -I ", " ")
        self.assertEqual(run(command, "not json").returncode, 2)
        r = run(command, json.dumps(self.event("handoff", use_worktree=True)))
        self.assertEqual((r.returncode, "assign" in r.stderr), (2, True))
        self.assertEqual(run(command, json.dumps(self.event("handoff"))).returncode, 0)

    def test_the_general_has_the_hook_and_other_roles_do_not(self):
        roles = {
            "general": Binding("claude", "sonnet"),
            "engineer": Binding("claude", "opus", claude_servers=("x",)),
        }
        cfg = Config(roles=roles)
        agents = render_agents(cfg, render_all(cfg))
        self.assertIn("caokit.guard", agents["general-claude"])
        self.assertNotIn("caokit.guard", agents["engineer-claude"])


class RunningTests(unittest.TestCase):
    def ask(self, status, tmux=""):
        def runner(argv):
            text = status if argv[0] == "curl" else tmux
            return subprocess.CompletedProcess(argv, 0, text, "")

        return is_running("aaaa1111", runner)

    def test_the_server_decides_and_silence_counts_as_running_while_sessions_exist(self):
        self.assertTrue(self.ask("200"))
        self.assertFalse(self.ask("404", "cao-pj\n"))
        self.assertTrue(self.ask("000", "mine\ncao-pj\n"))
        self.assertFalse(self.ask("000", "mine\n"))


if __name__ == "__main__":
    unittest.main()
