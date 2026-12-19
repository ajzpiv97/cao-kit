import contextlib
import io
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path

from caokit import cli
from caokit.adapters import load_adapter
from caokit.config import ConfigError, dump_config, load_config, parse_config
from caokit.init_project import init_project
from caokit.install import render_all
from caokit.mcp_servers import McpError, add_server, list_servers, remove_server
from caokit.project import Overrides, apply_overrides, dump_overrides, parse_overrides
from caokit.render import render_profile
from caokit.roster import check_roster
from caokit.servers import HttpServer, StdioServer
from tests.test_session import good_config
from tests.test_workflow import agy_runner

DOCS = StdioServer("npx", ("-y", "docs-server"))
WEB = HttpServer("https://mcp.example.com/mcp")


def config_dict(**servers):
    d = tomllib.loads(dump_config(good_config()))
    d["roles"]["general"]["mcp_servers"] = servers
    return d


class ParseTests(unittest.TestCase):
    def test_servers_survive_a_dump_and_parse(self):
        cfg = good_config()
        cfg.roles["general"].mcp_servers = {"docs": DOCS, "web": WEB}
        self.assertEqual(parse_config(tomllib.loads(dump_config(cfg))), cfg)

    def test_a_server_is_exactly_a_command_or_a_url(self):
        bad = {
            "both": {"command": "npx", "url": "https://x.example"},
            "neither": {},
            "env": {"command": "npx", "env": {"TOKEN": "x"}},
            "headers": {"url": "https://x.example", "headers": {"a": "b"}},
            "flag": {"command": "-rf"},
            "spaces": {"command": "npx -y pkg"},
            "scheme": {"url": "file:///etc/passwd"},
            "args": {"command": "npx", "args": "-y"},
        }
        for label, spec in bad.items():
            with self.assertRaises(ConfigError, msg=label):
                parse_config(config_dict(srv=spec))

    def test_names_must_be_plain_and_cannot_shadow_cao(self):
        for name in ("cao-mcp-server", "Docs", "a_b", "-x", "x" * 33):
            with self.assertRaises(ConfigError, msg=name):
                parse_config(config_dict(**{name: {"url": "https://x.example"}}))


class ProjectMergeTests(unittest.TestCase):
    def overrides(self, extra=""):
        return parse_overrides(tomllib.loads(f'schema = 1\n[project]\nname = "pj"\n{extra}'))

    def test_overrides_round_trip(self):
        ov = Overrides(name="pj", mcp_servers={"general": {"docs": DOCS}, "scout": {"w": WEB}})
        self.assertEqual(parse_overrides(tomllib.loads(dump_overrides(ov))), ov)

    def test_a_project_server_replaces_the_same_name_and_keeps_the_rest(self):
        base = good_config()
        base.roles["general"].mcp_servers = {"docs": DOCS, "web": WEB}
        mine = StdioServer("uvx", ("docs",))
        cfg = apply_overrides(base, Overrides(name="pj", mcp_servers={"general": {"docs": mine}}))
        self.assertEqual(cfg.roles["general"].mcp_servers, {"docs": mine, "web": WEB})
        self.assertEqual(base.roles["general"].mcp_servers, {"docs": DOCS, "web": WEB})

    def test_servers_stay_when_the_project_changes_the_tool(self):
        base = good_config()
        base.roles["scout"].mcp_servers = {"web": WEB}
        ov = self.overrides('[roles.scout]\ntool = "antigravity"\n')
        self.assertEqual(apply_overrides(base, ov).roles["scout"].mcp_servers, {"web": WEB})

    def test_servers_for_an_unbound_role_need_a_tool(self):
        ov = self.overrides('[roles.auditor.mcp_servers.w]\nurl = "https://x.example"\n')
        with self.assertRaises(ConfigError):
            apply_overrides(good_config(), ov)


class RenderTests(unittest.TestCase):
    def render(self, role="general", servers=None, tool="claude"):
        return render_profile(role, load_adapter(tool), None, "pj", (), None, servers)

    def test_servers_are_declared_and_allowed_in_name_order(self):
        text = self.render(servers={"web": WEB, "docs": DOCS})
        self.assertIn(
            '  - "fs_write"\n  - "@docs"\n  - "@web"\nmcpServers:\n'
            "  cao-mcp-server:\n    type: stdio\n    command: cao-mcp-server\n    args: []\n"
            '  docs:\n    type: stdio\n    command: "npx"\n    args: ["-y", "docs-server"]\n'
            '  web:\n    type: http\n    url: "https://mcp.example.com/mcp"\n---\n',
            text,
        )

    def test_without_servers_the_profile_is_unchanged(self):
        self.assertEqual(self.render(servers={}), self.render(servers=None))
        self.assertNotIn("@docs", self.render())

    def test_rendering_is_deterministic(self):
        a, b = {"web": WEB, "docs": DOCS}, {"docs": DOCS, "web": WEB}
        self.assertEqual(self.render(servers=a), self.render(servers=b))

    def test_a_server_cannot_reuse_a_name_the_role_file_declares(self):
        with self.assertRaises(ValueError):
            self.render(servers={"cao-mcp-server": DOCS})


class RosterTests(unittest.TestCase):
    def test_every_role_with_servers_gets_a_warning_and_none_otherwise(self):
        cfg = good_config()
        self.assertFalse(any("MCP" in w for w in check_roster(cfg).warnings))
        cfg.roles["engineer"].mcp_servers = {"docs": DOCS}
        warnings = check_roster(cfg).warnings
        self.assertTrue(any("roles.engineer can use MCP server(s) docs" in w for w in warnings))
        self.assertFalse(any("coordinate, not to edit" in w for w in warnings))

    def test_the_general_and_soft_tools_get_extra_warnings(self):
        cfg = good_config()
        cfg.roles["general"].mcp_servers = {"docs": DOCS}
        self.assertTrue(any("coordinate, not to edit" in w for w in check_roster(cfg).warnings))
        cfg = good_config()
        cfg.roles["inspector"].mcp_servers = {"docs": DOCS}
        self.assertEqual(cfg.roles["inspector"].tool, "antigravity")
        self.assertTrue(any("machine-wide config" in w for w in check_roster(cfg).warnings))


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.cfg_path = root / "home" / "caokit.toml"
        self.cfg_path.parent.mkdir()
        self.cfg_path.write_text(dump_config(good_config()))
        self.repo = root / "proj"
        self.repo.mkdir()
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)

    def init_project(self):
        init_project(self.repo, load_config(self.cfg_path), agy_runner, Overrides(name="pj"))

    def decisions(self):
        return (self.repo / ".caokit" / "DECISIONS.md").read_text()

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(["--config", str(self.cfg_path), *argv])
            except SystemExit as e:  # argparse's own usage errors; the exit code is the same
                code = int(e.code or 0)
        return code, out.getvalue(), err.getvalue()

    def test_user_level_add_and_remove_change_only_the_user_config(self):
        res = add_server("engineer", "docs", DOCS, self.cfg_path)
        self.assertEqual(res.config_file, self.cfg_path)
        cfg = load_config(self.cfg_path)
        self.assertEqual(list_servers(cfg), [("engineer", "docs", DOCS)])
        self.assertIn('  - "@docs"', render_all(cfg)["engineer-claude"])
        remove_server("engineer", "docs", self.cfg_path)
        self.assertEqual(list_servers(load_config(self.cfg_path)), [])

    def test_project_add_updates_roster_and_logs_the_access_change(self):
        self.init_project()
        add_server("scout", "web", WEB, self.cfg_path, self.repo, agy_runner, "2026-12-17")
        self.assertNotIn("web", self.cfg_path.read_text())
        roster = (self.repo / ".caokit" / "ROSTER.md").read_text()
        self.assertIn("| MCP servers |", roster)
        self.assertIn("| scout | `pj_scout-antigravity` |", roster)
        self.assertIn("`web` |", roster)
        self.assertIn(
            "| 2026-12-17 | scout given MCP server web | https://mcp.example.com/mcp |",
            self.decisions(),
        )
        remove_server("scout", "web", self.cfg_path, self.repo, agy_runner, "2026-12-18")
        self.assertNotIn("| MCP servers |", (self.repo / ".caokit" / "ROSTER.md").read_text())
        self.assertIn("| 2026-12-18 | scout no longer given MCP server web |", self.decisions())

    def test_a_rejected_change_writes_nothing(self):
        before = self.cfg_path.read_text()
        with self.assertRaises(McpError):
            add_server("nobody", "docs", DOCS, self.cfg_path)
        self.assertEqual(self.cfg_path.read_text(), before)
        self.init_project()
        project_file = (self.repo / ".caokit" / "caokit.toml").read_text()
        with self.assertRaises(McpError):
            add_server("nobody", "docs", DOCS, self.cfg_path, self.repo, agy_runner)
        self.assertEqual((self.repo / ".caokit" / "caokit.toml").read_text(), project_file)

    def test_removing_a_user_level_server_from_a_project_says_where_it_lives(self):
        add_server("engineer", "docs", DOCS, self.cfg_path)
        self.init_project()
        with self.assertRaisesRegex(McpError, "user-level config; run without --project"):
            remove_server("engineer", "docs", self.cfg_path, self.repo, agy_runner)

    def test_cli_adds_a_url_and_a_command_then_lists_and_removes(self):
        code, out, _ = self.run_cli("mcp", "add", "engineer", "web", "--url", "https://x.example/m")
        self.assertEqual(code, 0, out)
        self.assertIn("engineer can now use web", out)
        code, out, _ = self.run_cli("mcp", "add", "scout", "docs", "--", "npx", "-y", "pkg")
        self.assertEqual(code, 0, out)
        _, out, _ = self.run_cli("mcp", "list")
        self.assertIn("engineer   web", out)
        self.assertIn("scout      docs", out)
        self.assertIn("npx -y pkg", out)
        code, out, _ = self.run_cli("mcp", "remove", "scout", "docs")
        self.assertEqual(code, 0, out)
        self.assertEqual([r for r, _, _ in list_servers(load_config(self.cfg_path))], ["engineer"])

    def test_cli_rejects_bad_input_without_writing(self):
        before = self.cfg_path.read_text()
        for argv in (
            ("mcp", "add", "engineer", "x"),
            ("mcp", "add", "engineer", "x", "--url", "https://x.example", "--", "npx"),
        ):
            self.assertEqual(self.run_cli(*argv)[0], 2, argv)
        code, _, err = self.run_cli("mcp", "add", "engineer", "x", "--url", "file:///etc/passwd")
        self.assertEqual(code, 1)
        self.assertIn("http:// or https://", err)
        self.assertEqual(self.run_cli("mcp", "add", "engineer")[0], 2)
        self.assertEqual(self.cfg_path.read_text(), before)


if __name__ == "__main__":
    unittest.main()
