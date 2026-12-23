import contextlib
import io
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from caokit import cli
from caokit.claude_agent import MARKER, render_agent
from caokit.config import ConfigError, dump_config, load_config, parse_config
from caokit.init_project import render_roster_md
from caokit.install import (
    InstallError,
    install_profiles,
    render_agents,
    render_all,
    uninstall_profiles,
)
from caokit.mcp_servers import McpError, set_claude_server
from caokit.project import Overrides, apply_overrides, dump_overrides, parse_overrides
from caokit.roster import check_roster
from caokit.servers import HttpServer, claude_tool
from tests.test_session import good_config
from tests.test_workflow import FakeCao

DRIVE = "claude.ai Google Drive"
READ = f"{DRIVE}/read_file_content"


def config(*servers, role="general"):
    cfg = good_config()
    cfg.roles[role].claude_servers = servers
    return cfg


def mine(*servers):
    """Servers on a worker: the General has an agent file with or without them."""
    return config(*servers, role="engineer")


def agent(cfg, name="general-claude"):
    return render_agents(cfg, render_all(cfg))[name]


def tools_of(text):
    block = text.split("\ntools:\n", 1)[1].split("\nmcpServers:", 1)[0]
    return [line.removeprefix('  - "').removesuffix('"') for line in block.split("\n")]


class NameTests(unittest.TestCase):
    def test_names_match_what_claude_code_calls_its_tools(self):
        # Observed in Claude Code 2.1.353's session start message.
        for entry, want in {
            DRIVE: "mcp__claude_ai_Google_Drive",
            READ: "mcp__claude_ai_Google_Drive__read_file_content",
            "plugin:expo:expo": "mcp__plugin_expo_expo",
            "my-server": "mcp__my-server",
        }.items():
            self.assertEqual(claude_tool(entry), want)


class ParseTests(unittest.TestCase):
    def test_the_list_survives_a_dump_and_parse(self):
        cfg = config(DRIVE, "plugin:expo:expo")
        self.assertEqual(parse_config(tomllib.loads(dump_config(cfg))), cfg)
        ov = Overrides(name="pj", claude_servers={"general": (READ,), "engineer": ()})
        self.assertEqual(parse_overrides(tomllib.loads(dump_overrides(ov))), ov)

    def test_only_plain_names_are_accepted(self):
        for bad in (DRIVE, ["*"], ["a/*"], ["a/b/c"], ["x\n"], ["x\ny"], ['x"'], [""], [1]):
            d = tomllib.loads(dump_config(good_config()))
            d["roles"]["general"]["claude_servers"] = bad
            with self.assertRaises(ConfigError, msg=bad):
                parse_config(d)

    def test_a_project_list_replaces_the_user_level_one(self):
        base = config(DRIVE)
        kept = apply_overrides(base, Overrides(name="pj"))
        self.assertEqual(kept.roles["general"].claude_servers, (DRIVE,))
        none = apply_overrides(base, Overrides(name="pj", claude_servers={"general": ()}))
        self.assertEqual(none.roles["general"].claude_servers, ())
        moved = apply_overrides(
            base, Overrides(name="pj", roles={"general": {"tool": "antigravity"}})
        )
        self.assertEqual(moved.roles["general"].claude_servers, ())


class RenderTests(unittest.TestCase):
    def test_the_role_can_call_only_its_own_tools_and_the_chosen_ones(self):
        tools = tools_of(agent(config(READ)))
        self.assertEqual(
            [t for t in tools if t.startswith("mcp__")],
            ["mcp__cao-mcp-server", "mcp__claude_ai_Google_Drive__read_file_content"],
        )
        self.assertIn("Read", tools)
        for blocked in ("Bash", "Agent", "Task", "Monitor", "WebFetch", "ReadMcpResourceTool"):
            self.assertNotIn(blocked, tools)

    def test_the_agent_keeps_the_profile_s_settings_and_instructions(self):
        cfg = config(DRIVE)
        b = cfg.roles["general"]
        b.effort, b.tools = "medium", ("web_fetch",)
        b.mcp_servers = {"docs": HttpServer("https://x.example")}
        text, profile = agent(cfg), render_all(cfg)["general-claude"]
        self.assertTrue(text.startswith(f"---\n{MARKER}\nname: general-claude\n"))
        self.assertIn('\nmodel: "sonnet"\n', text)
        self.assertIn('\neffort: "medium"\n', text)
        self.assertTrue({"WebSearch", "mcp__docs"} <= set(tools_of(text)))
        self.assertIn(
            "\nmcpServers:\n  - cao-mcp-server:\n      type: stdio\n"
            "      command: cao-mcp-server\n      args: []\n"
            '  - docs:\n      type: http\n      url: "https://x.example"\nhooks:\n',
            text,
        )
        self.assertEqual(text.split("\n---\n", 1)[1], profile.split("\n---\n", 1)[1])

    def test_a_worker_is_started_as_an_agent_only_with_the_setting(self):
        plain, chosen = render_all(good_config()), render_all(config(DRIVE, role="engineer"))
        self.assertNotIn("native_agent", plain["engineer-claude"])
        self.assertIn("\nnative_agent: engineer-claude\n", chosen["engineer-claude"])
        self.assertEqual(chosen["general-claude"], plain["general-claude"])

    def test_a_profile_that_lists_no_tools_is_refused(self):
        with self.assertRaisesRegex(ValueError, "no `allowedTools:`"):
            render_agent("---\nname: x\n---\nbody\n", None, (DRIVE,))


class InstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        patch = mock.patch.dict("os.environ", {"HOME": tmp.name})
        patch.start()
        self.addCleanup(patch.stop)
        self.cao = self.home / "cao"
        self.file = self.home / ".claude" / "agents" / "engineer-claude.md"

    def install(self, cfg):
        return install_profiles(cfg, self.cao, FakeCao(self.cao), out=lambda *_: None)

    def test_the_agent_file_comes_and_goes_with_the_setting(self):
        self.assertEqual(self.install(mine(DRIVE)).failed, [])
        self.assertEqual(self.file.read_text(), agent(mine(DRIVE), "engineer-claude"))
        self.assertEqual(self.install(mine(READ)).failed, [])
        self.assertEqual(self.file.read_text(), agent(mine(READ), "engineer-claude"))
        self.assertEqual(self.install(good_config()).failed, [])
        self.assertFalse(self.file.exists())

    def test_someone_else_s_agent_file_is_never_touched(self):
        self.file.parent.mkdir(parents=True)
        self.file.write_text("---\nname: engineer-claude\n---\nmine\n")
        self.assertEqual(self.install(mine(DRIVE)).failed, ["engineer-claude"])
        self.assertEqual(self.install(good_config()).failed, [])
        self.assertIn("mine", self.file.read_text())

    def test_uninstall_removes_the_agent_file(self):
        self.install(mine(DRIVE))
        uninstall_profiles(mine(DRIVE), self.cao, FakeCao(self.cao))
        self.assertTrue(self.file.exists(), "a dry run removes nothing")
        ok = subprocess.CompletedProcess([], 0, "", "")
        uninstall_profiles(mine(DRIVE), self.cao, lambda *_: ok, apply=True)
        self.assertFalse(self.file.exists())

    def test_a_role_file_that_cannot_be_rendered_is_an_install_error(self):
        cfg = config(DRIVE)
        with (
            mock.patch("caokit.install.render_agents", side_effect=ValueError("bad role")),
            self.assertRaisesRegex(InstallError, "bad role"),
        ):
            self.install(cfg)


class RosterTests(unittest.TestCase):
    def test_another_tool_is_refused(self):
        errors = check_roster(config(DRIVE, role="scout")).errors
        self.assertTrue(any("roles.scout" in e and "Claude" in e for e in errors))

    def test_a_whole_server_is_warned_about_more_than_one_tool(self):
        whole, single = check_roster(config(DRIVE)), check_roster(config(READ))
        self.assertEqual((whole.errors, single.errors), ([], []))
        self.assertTrue(any("every tool" in w for w in whole.warnings))
        self.assertFalse(any("every tool" in w for w in single.warnings))

    def test_the_roster_file_shows_it(self):
        self.assertIn(f"| native | `{READ}` |", render_roster_md(config(READ), None))


class CommandTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.user = self.repo / "user.toml"
        self.user.write_text(dump_config(good_config()))
        self.project = self.repo / ".caokit" / "caokit.toml"
        self.project.parent.mkdir()
        self.project.write_text(dump_overrides(Overrides(name="pj")))

    def run_cli(self, *argv, found=True):
        out = io.StringIO()
        result = subprocess.CompletedProcess([], 0 if found else 1, "", "")
        with (
            mock.patch("caokit.cli.default_runner", return_value=result),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(out),
        ):
            code = cli.main(["--config", str(self.user), "mcp", *argv])
        return code, out.getvalue()

    def servers(self):
        return load_config(self.user).roles["general"].claude_servers

    def test_use_then_narrow_then_remove(self):
        self.assertEqual(self.run_cli("use", "general", DRIVE)[0], 0)
        self.assertEqual(self.run_cli("use", "general", "my-server")[0], 0)
        self.assertEqual(self.servers(), (DRIVE, "my-server"))
        self.run_cli("use", "general", DRIVE, "--only", "read_file_content, search_files")
        self.assertEqual(self.servers(), ("my-server", READ, f"{DRIVE}/search_files"))
        self.assertIn(f"{READ} (from your Claude Code)", self.run_cli("list")[1])
        self.assertEqual(self.run_cli("remove", "general", DRIVE)[0], 0)
        self.assertEqual(self.servers(), ("my-server",))
        self.assertEqual(self.run_cli("remove", "general", DRIVE)[0], 1)

    def test_bad_use_changes_nothing(self):
        for argv in (
            ("general", READ),
            ("general", DRIVE, "--only", ""),
            ("general", DRIVE, "--only", "a,,b"),
            ("general", DRIVE, "--url", "https://x.example"),
            ("scout", DRIVE),
            ("nobody", DRIVE),
        ):
            before = self.user.read_text()
            self.assertNotEqual(self.run_cli("use", *argv)[0], 0, argv)
            self.assertEqual(self.user.read_text(), before)

    def test_a_name_claude_code_does_not_know_is_flagged(self):
        self.assertIn("does not find it", self.run_cli("use", "general", "typo", found=False)[1])
        self.assertNotIn("does not find it", self.run_cli("use", "general", DRIVE)[1])

    def test_a_project_starts_from_the_user_level_list(self):
        self.user.write_text(dump_config(config("my-server")))
        set_claude_server("general", DRIVE, [READ], self.user, self.repo, today="2026-12-19")
        ov = parse_overrides(tomllib.loads(self.project.read_text()))
        self.assertEqual(ov.claude_servers, {"general": ("my-server", READ)})
        self.assertIn(READ, (self.repo / ".caokit" / "ROSTER.md").read_text())
        self.assertIn(READ, (self.repo / ".caokit" / "DECISIONS.md").read_text())
        set_claude_server("general", "my-server", (), self.user, self.repo)
        ov = parse_overrides(tomllib.loads(self.project.read_text()))
        self.assertEqual(ov.claude_servers, {"general": (READ,)})
        self.assertEqual(self.servers(), ("my-server",))
        with self.assertRaises(McpError):
            set_claude_server("general", "my-server", (), self.user, self.repo)


if __name__ == "__main__":
    unittest.main()
