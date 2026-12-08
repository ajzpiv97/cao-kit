"""Tests for per-role reasoning effort: parsing, rejection, merging, rendering, CLI."""

import contextlib
import copy
import io
import json
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from caokit import cli
from caokit.adapters import load_adapter
from caokit.company import CompanyError, parse_binding
from caokit.config import Binding, ConfigError, dump_config, parse_config
from caokit.init_project import init_project, render_roster_md
from caokit.install import install_profiles
from caokit.project import (
    Overrides,
    apply_overrides,
    dump_overrides,
    parse_override_specs,
    parse_overrides,
)
from caokit.render import render_profile
from caokit.roster import check_roster
from tests.test_config_roster import GOOD as GOOD_DICT
from tests.test_project import git_repo
from tests.test_workflow import GOOD, FakeCao


def with_effort(**efforts: str) -> dict[str, Any]:
    """Return the user-level config dict with ``effort`` set on the named roles."""
    d = copy.deepcopy(GOOD_DICT)
    for role, level in efforts.items():
        d["roles"][role]["effort"] = level
    return d


class ParseTests(unittest.TestCase):
    def test_user_config_roundtrip(self):
        c = parse_config(with_effort(general="medium", engineer="high"))
        self.assertEqual(c.roles["general"], Binding("claude", "sonnet", "medium"))
        self.assertEqual(c.roles["engineer"], Binding("claude", "opus", "high"))
        self.assertIsNone(c.roles["scout"].effort)
        self.assertEqual(parse_config(tomllib.loads(dump_config(c))), c)
        self.assertNotIn("effort", dump_config(parse_config(GOOD_DICT)))

    def test_user_config_rejects_empty_or_non_string(self):
        for bad in ("", 3):
            with self.assertRaisesRegex(ConfigError, "roles.engineer.effort must be"):
                parse_config(with_effort(engineer=bad))  # type: ignore[arg-type]

    def test_project_overrides_roundtrip(self):
        ov = Overrides("myapp", roles={"engineer": {"model": "sonnet", "effort": "high"}})
        self.assertEqual(parse_overrides(tomllib.loads(dump_overrides(ov))), ov)

    def test_project_overrides_reject_empty_effort(self):
        d = {"schema": 1, "project": {"name": "a"}, "roles": {"engineer": {"effort": ""}}}
        with self.assertRaisesRegex(ConfigError, "roles.engineer.effort must be"):
            parse_overrides(d)

    def test_override_specs(self):
        self.assertEqual(
            parse_override_specs(
                ["engineer=:sonnet@high", "general=@medium", "scout=claude@low", "x1=claude:opus"]
            ),
            {
                "engineer": {"model": "sonnet", "effort": "high"},
                "general": {"effort": "medium"},
                "scout": {"tool": "claude", "effort": "low"},
                "x1": {"tool": "claude", "model": "opus"},
            },
        )

    def test_bad_override_specs(self):
        for bad in ("engineer=@", "engineer=:sonnet@", "engineer="):
            with self.assertRaisesRegex(ConfigError, "@effort", msg=bad):
                parse_override_specs([bad])

    def test_binding_specs(self):
        self.assertEqual(parse_binding("claude:sonnet@high"), Binding("claude", "sonnet", "high"))
        self.assertEqual(parse_binding("claude@max"), Binding("claude", None, "max"))
        self.assertEqual(parse_binding("claude:opus"), Binding("claude", "opus"))
        for bad in ("claude:opus@", "@high"):
            with self.assertRaises(CompanyError, msg=bad):
                parse_binding(bad)


class MergeTests(unittest.TestCase):
    def test_effort_only_keeps_tool_and_model(self):
        eff = apply_overrides(GOOD, Overrides("p", roles={"engineer": {"effort": "high"}}))
        self.assertEqual(eff.roles["engineer"], Binding("claude", "opus", "high"))

    def test_project_inherits_user_effort_and_can_replace_it(self):
        base = parse_config(with_effort(engineer="high"))
        self.assertEqual(apply_overrides(base, Overrides("p")).roles["engineer"].effort, "high")
        ov = Overrides("p", roles={"engineer": {"effort": "low"}})
        self.assertEqual(apply_overrides(base, ov).roles["engineer"].effort, "low")

    def test_tool_change_drops_base_effort(self):
        base = parse_config(with_effort(scout="high", inspector="high"))  # rejected later
        ov = Overrides("p", roles={"scout": {"tool": "claude"}})
        self.assertEqual(apply_overrides(base, ov).roles["scout"], Binding("claude"))


class RosterTests(unittest.TestCase):
    def test_every_claude_level_is_accepted(self):
        for level in ("low", "medium", "high", "xhigh", "max"):
            res = check_roster(parse_config(with_effort(general=level, engineer=level)))
            self.assertEqual(res.errors, [], level)

    def test_unknown_level_is_rejected(self):
        res = check_roster(parse_config(with_effort(engineer="extreme")))
        self.assertEqual(
            res.errors,
            ["roles.engineer: effort 'extreme' is not one of low, medium, high, xhigh, max"],
        )

    def test_antigravity_effort_is_rejected_with_the_reason(self):
        (err,) = check_roster(parse_config(with_effort(inspector="high"))).errors
        self.assertIn("roles.inspector: tool 'antigravity' has no effort setting", err)
        self.assertIn("does not pass `agy --effort`", err)


class RenderTests(unittest.TestCase):
    def test_claude_profile_carries_claude_config(self):
        out = render_profile("engineer", load_adapter("claude"), "sonnet", effort="high")
        fm = out.split("---\n")[1].splitlines()
        i = fm.index('model: "sonnet"')
        self.assertEqual(fm[i + 1], 'claudeConfig: {"effort": "high"}')
        self.assertEqual(json.loads(fm[i + 1].split(": ", 1)[1]), {"effort": "high"})

    def test_no_effort_renders_as_before(self):
        a = load_adapter("claude")
        self.assertEqual(
            render_profile("general", a, "opus", effort=None), render_profile("general", a, "opus")
        )
        self.assertNotIn("claudeConfig", render_profile("general", a, "opus"))

    def test_effort_without_model(self):
        out = render_profile("scout", load_adapter("claude"), None, effort="low")
        self.assertIn('provider: claude_code\nclaudeConfig: {"effort": "low"}\n', out)

    def test_tool_without_effort_refuses_to_render(self):
        with self.assertRaisesRegex(ValueError, "no effort setting"):
            render_profile("scout", load_adapter("antigravity"), None, effort="high")

    def test_install_verifies_profile_with_effort(self):
        ov = Overrides("myapp", roles={"engineer": {"effort": "high"}})
        with tempfile.TemporaryDirectory() as t:
            res = install_profiles(
                apply_overrides(GOOD, ov), Path(t), FakeCao(t), out=lambda *_: None
            )
            self.assertEqual(res.failed, [])
            text = (Path(t) / "agent-store/myapp_engineer-claude.md").read_text()
        self.assertIn('claudeConfig: {"effort": "high"}', text)


class CliTests(unittest.TestCase):
    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.cfg_path = Path(t.name) / "caokit.toml"
        self.cfg_path.write_text(dump_config(GOOD))

    def test_role_list_shows_effort(self):
        repo = git_repo(self)
        ov = Overrides("myapp", roles={"engineer": {"model": "sonnet", "effort": "high"}})
        init_project(repo, apply_overrides(GOOD, ov), overrides=ov)
        code, out, _ = self.run_cli(
            "--config", str(self.cfg_path), "role", "list", "--project", str(repo)
        )
        self.assertEqual(code, 0)
        self.assertIn("engineer     built-in  claude:sonnet@high\n", out)
        self.assertIn("general      built-in  claude:sonnet\n", out)

    def test_init_override_writes_effort(self):
        repo = git_repo(self)
        code, _, err = self.run_cli(
            "--config", str(self.cfg_path), "init", str(repo), "--name", "myapp",
            "--override", "engineer=:sonnet@high", "--override", "general=@medium",
        )  # fmt: skip
        self.assertEqual(code, 0, err)
        text = (repo / ".caokit/caokit.toml").read_text()
        self.assertIn('[roles.engineer]\nmodel = "sonnet"\neffort = "high"\n', text)
        self.assertIn('[roles.general]\neffort = "medium"\n', text)

    def test_init_rejects_effort_on_antigravity(self):
        repo = git_repo(self)
        code, _, err = self.run_cli(
            "--config", str(self.cfg_path), "init", str(repo), "--name", "myapp",
            "--override", "inspector=@high",
        )  # fmt: skip
        self.assertEqual(code, 1)
        self.assertIn("'antigravity' has no effort setting", err)
        self.assertFalse((repo / ".caokit/caokit.toml").exists())

    def test_role_add_with_effort(self):
        code, _, err = self.run_cli(
            "--config", str(self.cfg_path), "role", "add", "auditor", "claude:opus@xhigh"
        )
        self.assertEqual(code, 0, err)
        self.assertIn('[roles.auditor]\ntool = "claude"\nmodel = "opus"\neffort = "xhigh"\n',
                      self.cfg_path.read_text())  # fmt: skip


class RosterMdTests(unittest.TestCase):
    def test_model_cell_shows_effort(self):
        ov = Overrides("myapp", roles={"engineer": {"effort": "high"}})
        md = render_roster_md(apply_overrides(GOOD, ov), None)
        self.assertIn("| engineer | `myapp_engineer-claude` | claude | opus@high | native |", md)
        self.assertIn("| general | `myapp_general-claude` | claude | sonnet | native |", md)
        self.assertIn("`@level` after a model is the role's reasoning effort.", md)

    def test_effort_without_model(self):
        ov = Overrides("myapp", roles={"scout": {"tool": "claude", "effort": "low"}})
        md = render_roster_md(apply_overrides(GOOD, ov), None)
        self.assertIn("| scout | `myapp_scout-claude` | claude | (tool default)@low |", md)

    def test_no_effort_note_without_effort(self):
        self.assertNotIn("reasoning effort", render_roster_md(GOOD, None))

    def test_install_project_refreshes_the_roster(self):
        repo = git_repo(self)
        ov = Overrides("myapp")
        init_project(repo, apply_overrides(GOOD, ov), overrides=ov)
        # A hand edit after init, as the "already exists; edit it" error suggests.
        ov.roles["engineer"] = {"effort": "high"}
        (repo / ".caokit/caokit.toml").write_text(dump_overrides(ov))
        self.assertNotIn("opus@high", (repo / ".caokit/ROSTER.md").read_text())
        with tempfile.TemporaryDirectory() as t:
            cfg_path = Path(t) / "caokit.toml"
            cfg_path.write_text(dump_config(GOOD))
            fake = FakeCao(Path(t) / "cao")
            out, err = io.StringIO(), io.StringIO()
            with (
                mock.patch.dict("os.environ", {"CAO_HOME_DIR": str(Path(t) / "cao")}),
                mock.patch(
                    "caokit.cli.install_profiles",
                    lambda c, h, **kw: install_profiles(c, h, fake, out=lambda *_: None, **kw),
                ),
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(err),
            ):
                code = cli.main(["--config", str(cfg_path), "install", "--project", str(repo)])
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn(f"Updated {repo / '.caokit/ROSTER.md'}", out.getvalue())
        self.assertIn("| claude | opus@high |", (repo / ".caokit/ROSTER.md").read_text())

    def test_failed_install_leaves_the_roster_alone(self):
        repo = git_repo(self)
        ov = Overrides("myapp")
        init_project(repo, apply_overrides(GOOD, ov), overrides=ov)
        before = (repo / ".caokit/ROSTER.md").read_text()
        ov.roles["engineer"] = {"effort": "high"}
        (repo / ".caokit/caokit.toml").write_text(dump_overrides(ov))
        with tempfile.TemporaryDirectory() as t:
            cfg_path = Path(t) / "caokit.toml"
            cfg_path.write_text(dump_config(GOOD))
            failed = SimpleNamespace(failed=["myapp_engineer-claude"])
            with (
                mock.patch.dict("os.environ", {"CAO_HOME_DIR": str(Path(t) / "cao")}),
                mock.patch("caokit.cli.install_profiles", lambda *_, **__: failed),
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                code = cli.main(["--config", str(cfg_path), "install", "--project", str(repo)])
        self.assertEqual(code, 1)
        self.assertEqual((repo / ".caokit/ROSTER.md").read_text(), before)


if __name__ == "__main__":
    unittest.main()
