import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from caokit.adapters import default_runner
from caokit.cli import main
from caokit.merges import accept_merged

BRANCH = "cao/ab12"


class R:
    def __init__(self, rc=0, out=""):
        self.returncode, self.stdout, self.stderr = rc, out, ""


class MergeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.tasks = self.repo / ".caokit" / "tasks"
        self.tasks.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        (self.repo / ".gitignore").write_text(".caokit/\n")
        self.git("add", ".gitignore")
        self.git("commit", "-qm", "base")
        self.git("switch", "-qc", BRANCH)
        self.commit = self.add_commit("work")
        self.git("switch", "-q", "main")

    def git(self, *args):
        r = subprocess.run(
            ["git", "-C", str(self.repo), *args], capture_output=True, text=True, check=True
        )
        return r.stdout.strip()

    def add_commit(self, name):
        (self.repo / name).write_text(name)
        self.git("add", name)
        self.git("commit", "-qm", name)
        return self.git("rev-parse", "HEAD")

    def task(self, n=1, state="REVIEW_READY", review=None, commit=None, deps="none"):
        commit = self.commit if commit is None else commit
        review = f"CLEAN {self.commit}" if review is None else review
        path = self.tasks / f"TASK-{n:04d}-x.md"
        path.write_text(
            f"# TASK-{n:04d}: t{n}\n\n- **State:** {state}\n- **Depends on:** {deps}\n"
            f"- **Branch:** `{BRANCH}`\n- **Commit:** {commit}\n- **Review:** {review}\n"
        )
        return path

    def merge(self):
        self.git("merge", "-q", "--no-ff", "-m", "merge", BRANCH)

    def gh(self, prs, url="https://github.com/o/r.git"):
        """Real git, fake gh and remote."""

        def runner(argv):
            if argv[0] == "gh":
                return R(0, json.dumps(prs))
            if "get-url" in argv:
                return R(0, url + "\n")
            return default_runner(argv)

        return runner

    def decisions(self):
        log = self.repo / ".caokit" / "DECISIONS.md"
        return log.read_text() if log.exists() else ""

    def assert_not_accepted(self, path, state="REVIEW_READY"):
        self.assertIn(f"**State:** {state}\n", path.read_text())
        self.assertNotIn("accepted on merge", self.decisions())

    def test_local_merge_of_reviewed_commit_is_accepted_once(self):
        path = self.task()
        self.merge()
        [done] = accept_merged(self.repo, today="2026-01-02")
        self.assertEqual((done.task.id, done.held), ("TASK-0001", ""))
        self.assertIn("**State:** ACCEPTED\n", path.read_text())
        self.assertIn("| 2026-01-02 | TASK-0001 accepted on merge", self.decisions())
        self.assertIn("waived", self.decisions())
        self.assertEqual(accept_merged(self.repo), [])
        self.assertEqual(self.decisions().count("accepted on merge"), 1)

    def test_still_detected_after_the_branch_is_deleted(self):
        path = self.task()
        self.merge()
        self.git("branch", "-qd", BRANCH)
        accept_merged(self.repo)
        self.assertIn("ACCEPTED", path.read_text())

    def test_unmerged_work_is_left_alone(self):
        path = self.task()
        self.assertEqual(accept_merged(self.repo, self.gh([])), [])
        self.assert_not_accepted(path)

    def test_merge_into_another_branch_does_not_count(self):
        path = self.task()
        self.git("switch", "-qc", "try-it")
        self.merge()
        self.assertEqual(accept_merged(self.repo), [])
        self.assert_not_accepted(path)

    def test_later_commits_on_the_branch_do_not_count_as_merged(self):
        path = self.task()
        self.merge()
        self.git("switch", "-q", BRANCH)
        self.add_commit("rework")
        self.git("switch", "-q", "main")
        self.assertEqual(accept_merged(self.repo), [])
        self.assert_not_accepted(path)

    def test_merged_without_a_clean_review_of_that_commit_is_held(self):
        self.merge()
        stale = "0123456789abcdef"
        for review in ("PENDING", "FINDINGS", "CLEAN", f"CLEAN {stale}", ""):
            with self.subTest(review=review):
                path = self.task(review=review)
                [got] = accept_merged(self.repo)
                self.assertIn("review", got.held)
                self.assert_not_accepted(path)

    def test_merged_in_another_state_is_held(self):
        path = self.task(state="CHANGES_REQUESTED")
        self.merge()
        [got] = accept_merged(self.repo)
        self.assertIn("CHANGES_REQUESTED", got.held)
        self.assert_not_accepted(path, "CHANGES_REQUESTED")

    def test_skipped_review_and_short_hashes_are_accepted(self):
        self.merge()
        for review, commit in (("SKIPPED", None), (f"CLEAN {self.commit[:8]}", self.commit[:10])):
            with self.subTest(review=review):
                path = self.task(review=review, commit=commit)
                accept_merged(self.repo)
                self.assertIn("ACCEPTED", path.read_text())

    def test_squash_merged_pull_request_is_accepted(self):
        path = self.task()
        [done] = accept_merged(self.repo, self.gh([{"number": 7, "headRefOid": self.commit}]))
        self.assertEqual(done.evidence, "PR #7 merged")
        self.assertIn("ACCEPTED", path.read_text())

    def test_pull_request_merged_at_an_older_head_does_not_count(self):
        path = self.task()
        self.assertEqual(
            accept_merged(self.repo, self.gh([{"number": 7, "headRefOid": "f" * 40}])), []
        )
        self.assert_not_accepted(path)

    def test_missing_or_failing_gh_is_not_a_merge(self):
        path = self.task()

        def broken(result):
            def runner(argv):
                if argv[0] == "gh":
                    if result is None:
                        raise FileNotFoundError("gh")
                    return result
                return R(0, "u\n") if "get-url" in argv else default_runner(argv)

            return runner

        for result in (None, R(1), R(0, "not json"), R(0, '{"a": 1}')):
            self.assertEqual(accept_merged(self.repo, broken(result)), [])
        self.assert_not_accepted(path)

    def test_hostile_field_values_are_ignored(self):
        self.merge()
        path = self.task(commit="--upload-pack=x")
        self.assertEqual(accept_merged(self.repo), [])
        self.assert_not_accepted(path)

    def test_listing_accepts_unblocks_and_archives(self):
        self.task()
        self.task(n=2, state="APPROVED", commit="none", deps="TASK-0001")
        self.merge()
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(main(["tasks", str(self.repo)]), 0)
        self.assertEqual(out.getvalue(), "TASK-0002  APPROVED           t2\n")
        self.assertIn("Accepted TASK-0001", err.getvalue())
        self.assertTrue((self.tasks / "archive" / "TASK-0001-x.md").exists())


if __name__ == "__main__":
    unittest.main()
