import tempfile
import tomllib
import unittest
from pathlib import Path

from caokit.adapters import load_adapter
from caokit.config import ConfigError, dump_config, parse_config
from caokit.init_project import render_roster_md
from caokit.install import render_all
from caokit.project import Overrides, apply_overrides, dump_overrides, parse_overrides
from caokit.render import render_profile
from caokit.roles import remove_role
from caokit.roster import check_roster
from caokit.servers import HttpServer
from tests.test_session import good_config

WEB = ("web_fetch",)


def overrides(extra):
    return parse_overrides(tomllib.loads(f'schema = 1\n[project]\nname = "pj"\n{extra}'))


class ParseTests(unittest.TestCase):
    def test_tools_survive_a_dump_and_parse(self):
        cfg = good_config()
        cfg.roles["general"].tools = WEB
        cfg.roles["general"].mcp_servers = {"docs": HttpServer("https://x.example")}
        self.assertEqual(parse_config(tomllib.loads(dump_config(cfg))), cfg)

    def test_only_web_access_can_be_granted(self):
        for bad in (["execute_bash"], ["*"], ["fs_write"], ["@docs"], ["WebSearch"], "web_fetch"):
            d = tomllib.loads(dump_config(good_config()))
            d["roles"]["general"]["tools"] = bad
            with self.assertRaises(ConfigError, msg=bad):
                parse_config(d)
            with self.assertRaises(ConfigError, msg=bad):
                parse_overrides(
                    {"schema": 1, "project": {"name": "pj"}, "roles": {"general": {"tools": bad}}}
                )


class ProjectTests(unittest.TestCase):
    def test_overrides_round_trip_including_an_empty_list(self):
        ov = Overrides(name="pj", tools={"general": WEB, "scout": ()})
        self.assertEqual(parse_overrides(tomllib.loads(dump_overrides(ov))), ov)

    def test_a_project_grants_tools_to_its_own_role_only(self):
        base = good_config()
        cfg = apply_overrides(base, overrides('[roles.general]\ntools = ["web_fetch"]\n'))
        self.assertEqual(cfg.roles["general"].tools, WEB)
        self.assertEqual(cfg.roles["general"].model, base.roles["general"].model)
        self.assertEqual(cfg.roles["engineer"].tools, ())
        self.assertEqual(base.roles["general"].tools, ())

    def test_a_project_keeps_the_user_level_tools_unless_it_sets_its_own(self):
        base = good_config()
        base.roles["general"].tools = WEB
        kept = apply_overrides(base, overrides('[roles.general]\neffort = "low"\n'))
        self.assertEqual(kept.roles["general"].tools, WEB)
        removed = apply_overrides(base, overrides("[roles.general]\ntools = []\n"))
        self.assertEqual(removed.roles["general"].tools, ())

    def test_removing_a_role_removes_its_tools_and_servers(self):
        with tempfile.TemporaryDirectory() as tmp:
            user, project = Path(tmp) / "caokit.toml", Path(tmp) / ".caokit" / "caokit.toml"
            user.write_text(dump_config(good_config()))
            project.parent.mkdir()
            ov = Overrides(
                name="pj",
                roles={"auditor": {"tool": "claude"}},
                tools={"auditor": WEB},
                mcp_servers={"auditor": {"docs": HttpServer("https://x.example")}},
            )
            project.write_text(dump_overrides(ov))
            remove_role("auditor", user, Path(tmp))
            self.assertEqual(
                parse_overrides(tomllib.loads(project.read_text())), Overrides(name="pj")
            )


class RenderTests(unittest.TestCase):
    def render(self, role="general", tools=(), tool="claude", role_dirs=()):
        return render_profile(role, load_adapter(tool), None, "pj", role_dirs, tools=tools)

    def test_the_tool_is_added_to_the_allowed_list_and_nothing_else_changes(self):
        before, after = self.render().splitlines(), self.render(tools=WEB).splitlines()
        self.assertEqual([x for x in after if x not in before], ['  - "web_fetch"'])
        after.remove('  - "web_fetch"')
        self.assertEqual(after, before)
        self.assertIn('  - "fs_write"\n  - "web_fetch"\nmcpServers:', self.render(tools=WEB))

    def test_a_tool_the_role_already_has_is_not_listed_twice(self):
        self.assertEqual(self.render("scout", WEB), self.render("scout"))

    def test_a_role_file_without_an_allowed_list_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "auditor.md").write_text("---\ndescription: x\nrole: reviewer\n---\nx\n")
            with self.assertRaisesRegex(ValueError, "no `allowedTools:`"):
                self.render("auditor", WEB, role_dirs=(Path(tmp),))

    def test_the_setting_reaches_the_installed_profile(self):
        cfg = apply_overrides(good_config(), overrides('[roles.general]\ntools = ["web_fetch"]\n'))
        profiles = render_all(cfg)
        self.assertIn('  - "web_fetch"', profiles["pj_general-claude"])
        self.assertNotIn('  - "web_fetch"', profiles["pj_engineer-claude"])


class RosterTests(unittest.TestCase):
    def test_web_access_is_warned_about_and_shown_in_the_roster(self):
        cfg = good_config()
        self.assertFalse(any("web_fetch" in w for w in check_roster(cfg).warnings))
        self.assertNotIn("Extra tools", render_roster_md(cfg, None))
        cfg.roles["general"].tools = WEB
        res = check_roster(cfg)
        self.assertEqual(res.errors, [])
        self.assertTrue(any("roles.general" in w and "web_fetch" in w for w in res.warnings))
        roster = render_roster_md(cfg, None)
        self.assertIn("| Enforcement | Extra tools |", roster)
        self.assertIn("| native | `web_fetch` |", roster)
        self.assertIn("| native | none |", roster)


if __name__ == "__main__":
    unittest.main()
