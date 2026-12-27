import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from caokit import cli, worktrees
from caokit.adapters import default_runner
from caokit.config import ConfigError
from caokit.project import (
    dump_overrides,
    load_overrides,
    parse_overrides,
    set_worktrees,
    worktrees_enabled,
)

GIT_ID = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]


def git(repo, *args):
    return subprocess.run(
        ["git", *GIT_ID, "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


def make_repo(root: Path, commit=True) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q", "-b", "main")
    if commit:
        (root / "a.txt").write_text("a")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "init")
    return root


class ProjectSettingTests(unittest.TestCase):
    def test_worktrees_round_trips_and_defaults_off(self):
        d = {"schema": 1, "project": {"name": "pj"}}
        self.assertFalse(parse_overrides(d).worktrees)
        on = parse_overrides({**d, "tasks": {"worktrees": True, "keep_archived_days": 7}})
        again = parse_overrides(__import__("tomllib").loads(dump_overrides(on)))
        self.assertEqual((again.worktrees, again.keep_archived_days), (True, 7))
        self.assertNotIn("worktrees", dump_overrides(parse_overrides(d)))

    def test_worktrees_must_be_a_boolean(self):
        with self.assertRaises(ConfigError):
            parse_overrides({"schema": 1, "project": {"name": "pj"}, "tasks": {"worktrees": "on"}})

    def test_enabled_is_false_without_a_project_file(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertFalse(worktrees_enabled(Path(t)))


class RepoChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()

    def test_not_a_git_repo(self):
        errors, _ = worktrees.problems(self.root)
        self.assertTrue(errors and "not a git repository" in errors[0])

    def test_repo_without_commits_is_an_error(self):
        make_repo(self.root / "r", commit=False)
        errors, _ = worktrees.problems(self.root / "r")
        self.assertTrue(any("no commits" in e for e in errors))

    def test_subdirectory_of_a_repo_is_an_error(self):
        repo = make_repo(self.root / "r")
        (repo / "sub").mkdir()
        errors, _ = worktrees.problems(repo / "sub")
        self.assertTrue(any("run caokit on its root" in e for e in errors))

    def test_clean_repo_is_fine_and_dirty_repo_warns(self):
        repo = make_repo(self.root / "r")
        self.assertEqual(worktrees.problems(repo), ([], []))
        (repo / "a.txt").write_text("changed")
        errors, warnings = worktrees.problems(repo)
        self.assertEqual((errors, len(warnings)), ([], 1))

    def test_missing_git_binary_is_reported_not_raised(self):
        def runner(argv):
            raise FileNotFoundError("git")

        errors, _ = worktrees.problems(self.root, runner)
        self.assertTrue(errors)


class FolderCase(unittest.TestCase):
    """A real repository with the folders CAO would have made in it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = make_repo(Path(self.tmp.name).resolve() / "r")
        (self.repo / ".gitignore").write_text(".cao/\n.env*\nnode_modules/\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "-m", "ignore")

    def add_folder(self, name):
        path = self.repo / ".cao" / "worktrees" / name
        git(self.repo, "worktree", "add", "-q", "-b", f"cao/{name}", str(path))
        return path

    def commit(self, path, name="work.txt"):
        (path / name).write_text("x")
        git(path, "add", "-A")
        git(path, "commit", "-q", "-m", name)

    def cao_deletes(self, name):
        """Run the two commands of CAO 2.5.4's ``remove_worktree``, which ignores failures."""
        path = self.repo / ".cao" / "worktrees" / name
        for argv in (["worktree", "remove", "--force", str(path)], ["branch", "-d", f"cao/{name}"]):
            subprocess.run(["git", "-C", str(self.repo), *argv], capture_output=True, check=False)

    def folder(self, name):
        return next(f for f in worktrees.list_folders(self.repo) if f.id == name)


class ListTests(FolderCase):
    def test_nothing_when_cao_made_nothing(self):
        git(self.repo, "branch", "feature")
        self.assertEqual(worktrees.list_folders(self.repo), [])
        self.assertEqual(worktrees.list_branches(self.repo), [])

    def test_a_folder_that_is_not_a_repository_has_no_folders(self):
        self.assertEqual(worktrees.list_folders(Path(self.tmp.name)), [])

    def test_unsaved_files_are_named_even_when_the_user_hides_untracked_ones(self):
        a = self.add_folder("aaaa1111")
        git(self.repo, "config", "status.showUntrackedFiles", "no")
        (a / "a.txt").unlink()
        (a / "sub").mkdir()
        (a / "sub" / "new one.txt").write_text("n")
        (a / "sub" / "two.txt").write_text("n")
        self.assertEqual(
            sorted(self.folder("aaaa1111").unsaved), ["a.txt", "sub/new one.txt", "sub/two.txt"]
        )

    def test_a_staged_rename_is_one_unsaved_file(self):
        a = self.add_folder("aaaa1111")
        git(a, "mv", "a.txt", "b.txt")
        self.assertEqual(self.folder("aaaa1111").unsaved, ("b.txt",))

    def test_env_files_are_found_and_ignored_folders_are_named_once(self):
        a = self.add_folder("aaaa1111")
        (a / "node_modules" / "x").mkdir(parents=True)
        (a / "node_modules" / "x" / "f").write_text("1")
        (a / "app").mkdir()
        (a / "app" / ".env.local").write_text("S=1")
        f = self.folder("aaaa1111")
        self.assertEqual((f.unsaved, f.env_files), ((), ("app/.env.local",)))
        self.assertEqual(sorted(f.ignored), ["app/.env.local", "node_modules/"])

    def test_a_folder_git_does_not_know_is_broken_not_clean(self):
        stray = self.repo / ".cao" / "worktrees" / "dddd4444"
        stray.mkdir(parents=True)
        (stray / "x").write_text("x")
        self.assertFalse(self.folder("dddd4444").readable)

    def test_commits_that_are_on_no_branch_are_noticed(self):
        a = self.add_folder("aaaa1111")
        self.assertFalse(self.folder("aaaa1111").loose)
        git(a, "checkout", "-q", "--detach")
        self.commit(a)
        self.assertTrue(self.folder("aaaa1111").loose)

    def test_branches_count_unmerged_commits(self):
        self.commit(self.add_folder("aaaa1111"))
        self.add_folder("bbbb2222")
        by = {b.name: b.ahead for b in worktrees.list_branches(self.repo)}
        self.assertEqual(by, {"cao/aaaa1111": 1, "cao/bbbb2222": 0})


class ProtectTests(FolderCase):
    def fill(self, path):
        """Leave every kind of unsaved file in ``path`` and return what should survive."""
        (path / "a.txt").write_text("changed")
        (path / "new.txt").write_text("new")
        (path / "staged.txt").write_text("staged")
        git(path, "add", "staged.txt")
        (path / ".env.local").write_text("S=1")
        (path / "node_modules").mkdir()
        (path / "node_modules" / "f").write_text("dep")
        return self.contents(path)

    def contents(self, path):
        files = (p for p in path.rglob("*") if p.is_file() and p.name != ".git")
        return {str(p.relative_to(path)): p.read_text() for p in files}

    def test_without_protection_cao_deletes_the_work(self):
        # The bug: keeps the next test honest about what CAO's commands really do.
        a = self.add_folder("aaaa1111")
        self.fill(a)
        self.cao_deletes("aaaa1111")
        self.assertFalse(a.exists())

    def test_every_file_survives_caos_own_delete_commands(self):
        a = self.add_folder("aaaa1111")
        self.commit(a)
        before = self.fill(a)
        worktrees.protect(self.repo)
        self.cao_deletes("aaaa1111")
        worktrees.release(self.repo, {"aaaa1111"})
        self.assertEqual(self.contents(a), before)
        self.assertEqual(self.folder("aaaa1111").branch, "cao/aaaa1111")  # still known
        self.assertEqual(git(a, "diff", "--cached", "--name-only").split(), ["staged.txt"])

    def test_a_replacement_worker_can_take_over_the_branch(self):
        self.commit(self.add_folder("aaaa1111"))
        worktrees.protect(self.repo)
        new = self.add_folder("bbbb2222")
        with self.assertRaises(subprocess.CalledProcessError):
            git(new, "checkout", "-q", "cao/aaaa1111")
        worktrees.release(self.repo, {"aaaa1111"})
        git(new, "checkout", "-q", "cao/aaaa1111")
        self.assertTrue((new / "work.txt").exists())

    def test_the_branch_a_replacement_worked_on_is_remembered(self):
        self.commit(self.add_folder("aaaa1111"))
        git(self.repo, "worktree", "remove", str(self.repo / ".cao/worktrees/aaaa1111"))
        git(self.add_folder("bbbb2222"), "checkout", "-q", "cao/aaaa1111")
        worktrees.protect(self.repo)
        worktrees.release(self.repo, {"bbbb2222"})
        self.assertEqual(self.folder("bbbb2222").branch, "cao/aaaa1111")

    def test_release_works_in_the_middle_of_a_merge(self):
        a = self.add_folder("aaaa1111")
        (a / "a.txt").write_text("theirs")
        git(a, "commit", "-qam", "theirs")
        (self.repo / "a.txt").write_text("ours")
        git(self.repo, "commit", "-qam", "ours")
        with self.assertRaises(subprocess.CalledProcessError):
            git(a, "merge", "main")
        conflict = (a / "a.txt").read_text()
        worktrees.protect(self.repo)
        worktrees.release(self.repo, {"aaaa1111"})
        self.assertIn("<<<<<<<", conflict)
        self.assertEqual((a / "a.txt").read_text(), conflict)
        git(self.repo, "checkout", "-q", "cao/aaaa1111")  # the branch is free

    def test_release_leaves_other_folders_on_their_branch(self):
        self.add_folder("aaaa1111")
        b = self.add_folder("bbbb2222")
        worktrees.protect(self.repo)
        worktrees.release(self.repo, {"aaaa1111"})
        self.assertEqual(git(b, "branch", "--show-current").strip(), "cao/bbbb2222")

    def test_protecting_twice_is_fine_and_a_humans_own_lock_is_left_alone(self):
        a = self.add_folder("aaaa1111")
        git(self.repo, "worktree", "lock", "--reason", "mine", str(a))
        self.add_folder("bbbb2222")
        worktrees.protect(self.repo)
        worktrees.protect(self.repo)
        worktrees.release(self.repo, {"aaaa1111", "bbbb2222"})
        self.assertEqual(self.folder("aaaa1111").lock, "mine")
        self.assertEqual(git(a, "branch", "--show-current").strip(), "cao/aaaa1111")

    def test_an_earlier_lock_follows_the_worker_to_its_new_branch(self):
        a = self.add_folder("aaaa1111")
        worktrees.protect(self.repo)
        git(a, "checkout", "-q", "-b", "other")
        worktrees.protect(self.repo)
        worktrees.release(self.repo, {"aaaa1111"})
        self.assertEqual(self.folder("aaaa1111").branch, "other")
        git(self.repo, "checkout", "-q", "other")

    def test_only_the_named_folder_is_protected(self):
        self.add_folder("aaaa1111")
        self.add_folder("bbbb2222")
        worktrees.protect(self.repo, {"bbbb2222"})
        self.assertIsNone(self.folder("aaaa1111").lock)
        self.assertIsNotNone(self.folder("bbbb2222").lock)

    def test_a_lock_git_refuses_is_an_error_that_names_the_folder(self):
        self.add_folder("aaaa1111")

        def runner(argv):
            if "lock" in argv:
                return subprocess.CompletedProcess(argv, 128, "", "fatal: disk full")
            return default_runner(argv)

        with self.assertRaisesRegex(worktrees.ProtectError, "(?s)aaaa1111.*disk full"):
            worktrees.protect(self.repo, runner=runner)

    def test_git_that_cannot_list_folders_is_an_error_when_there_are_some(self):
        self.add_folder("aaaa1111")

        def broken(argv):
            raise FileNotFoundError("git")

        with self.assertRaises(worktrees.ProtectError):
            worktrees.protect(self.repo, runner=broken)
        worktrees.protect(Path(self.tmp.name), runner=broken)  # nothing there to lose


class RoleTextTests(unittest.TestCase):
    """The behaviour lives in the role prompts; pin the rules that keep work from being lost."""

    def role(self, name):
        from caokit.render import load_role

        return load_role(name)

    def test_general_dispatches_with_use_worktree_and_keeps_the_terminal(self):
        g = self.role("general")
        for needle in (
            "use_worktree=true",
            "delete_terminal",
            "same engineer terminal",
            "cd <worktree path>",
            "git rev-parse HEAD",
        ):
            self.assertIn(needle, g)

    def test_engineer_commits_on_its_branch_and_records_base_and_commit(self):
        e = self.role("engineer")
        for needle in ("git add -A", "git commit", "Base commit", "**Commit**", "/.cao/worktrees/"):
            self.assertIn(needle, e)

    def test_inspector_runs_the_listed_cd_commands(self):
        self.assertIn("cd <path>/.cao/worktrees/<id>", self.role("inspector"))

    def test_safety_contract_allows_only_add_and_commit(self):
        from importlib import resources

        text = (
            resources.files("caokit") / "data/scaffold/company/contracts/SAFETY_CONTRACT.md"
        ).read_text(encoding="utf-8")
        self.assertIn("`git add -A` and `git commit`", text)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = make_repo(Path(self.tmp.name).resolve() / "r")
        (self.repo / ".caokit").mkdir()
        (self.repo / ".caokit" / "caokit.toml").write_text(
            'schema = 1\n[project]\nname = "pj"\n', encoding="utf-8"
        )

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_policy_turns_worktrees_on_and_off(self):
        code, out, _ = self.run_cli("tasks", "policy", str(self.repo), "--worktrees", "on")
        self.assertEqual((code, load_overrides(self.repo).worktrees), (0, True))
        self.assertIn("caokit install", out)
        _, shown, _ = self.run_cli("tasks", "policy", str(self.repo))
        self.assertIn("worktrees: on", shown)
        self.run_cli("tasks", "policy", str(self.repo), "--worktrees", "off")
        self.assertFalse(load_overrides(self.repo).worktrees)

    def test_cannot_turn_on_in_a_repo_without_commits(self):
        bare = make_repo(Path(self.tmp.name).resolve() / "empty", commit=False)
        (bare / ".caokit").mkdir()
        (bare / ".caokit" / "caokit.toml").write_text('schema = 1\n[project]\nname = "e"\n')
        code, _, err = self.run_cli("tasks", "policy", str(bare), "--worktrees", "on")
        self.assertEqual((code, "no commits" in err, worktrees_enabled(bare)), (1, True, False))

    def test_worktrees_command_lists_branches(self):
        set_worktrees(self.repo, True)
        path = self.repo / ".cao" / "worktrees" / "dead0001"
        git(self.repo, "worktree", "add", "-q", "-b", "cao/dead0001", str(path))
        (path / "f.txt").write_text("x")
        git(path, "add", "-A")
        git(path, "commit", "-q", "-m", "w")
        with mock.patch("caokit.cli.is_running", return_value=True):
            code, out, _ = self.run_cli("worktrees", str(self.repo))
        self.assertIn("everything committed; agent running", out)
        self.assertEqual(code, 0)
        self.assertIn("worktrees: on", out)
        self.assertIn("cao/dead0001  1 unmerged commit\n", out)
        self.assertIn("git merge", out)

    def test_launch_refuses_when_worktrees_are_on_but_the_repo_is_unusable(self):
        set_worktrees(self.repo, True)
        git(self.repo, "update-ref", "-d", "refs/heads/main")  # no HEAD any more
        with (
            mock.patch("caokit.cli._run", return_value=0) as run,
            mock.patch("caokit.cli._session_of", return_value=(self.repo, "pj_general", "pj")),
        ):
            code, _, err = self.run_cli("launch", str(self.repo))
        self.assertEqual((code, "no commits" in err, run.called), (1, True, False))


if __name__ == "__main__":
    unittest.main()
