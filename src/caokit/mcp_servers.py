"""Give a role extra MCP servers: list, add and remove them in ``caokit.toml``.

There are two kinds. ``add`` declares a server in the role's profile. ``use`` picks one the human
already has in Claude Code, such as a claude.ai connector; CAO hides those by default, so the
role is then started through a Claude Code agent file (see ``claude_agent``).
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .adapters import Runner, default_runner
from .config import Config, default_path, dump_config, load_config, parse_claude_servers
from .decisions import append_decision
from .init_project import write_roster
from .project import PROJECT_FILE, apply_overrides, dump_overrides, load_overrides
from .roster import check_roster
from .servers import HttpServer, McpServer


class McpError(Exception):
    """Raised when a server cannot be added or removed."""


@dataclass
class ServerResult:
    """What ``add_server`` or ``remove_server`` wrote."""

    config_file: Path
    warnings: list[str] = field(default_factory=list)


def describe(server: McpServer) -> str:
    """Return a one-line description of a server."""
    if isinstance(server, HttpServer):
        return server.url
    return " ".join([server.command, *server.args])


def list_servers(cfg: Config) -> list[tuple[str, str, McpServer]]:
    """Return ``(role, name, server)`` for every extra server in ``cfg``, in roster order."""
    return [(r, n, s) for r, b in cfg.roles.items() for n, s in b.mcp_servers.items()]


def list_claude_servers(cfg: Config) -> list[tuple[str, str]]:
    """Return ``(role, entry)`` for every ``claude_servers`` entry in ``cfg``, in roster order."""
    return [(r, s) for r, b in cfg.roles.items() for s in b.claude_servers]


def _check(cfg: Config, role: str) -> list[str]:
    """Return the roster warnings, raising :class:`McpError` if the roster has errors."""
    if role not in cfg.roles:
        raise McpError(f"unknown role {role!r}; roles: {', '.join(cfg.roles)}")
    res = check_roster(cfg)
    if res.errors:
        raise McpError("\n".join(res.errors))
    return res.warnings


def add_server(
    role: str,
    name: str,
    server: McpServer,
    config_path: Path | None = None,
    repo: Path | None = None,
    runner: Runner = default_runner,
    today: str | None = None,
) -> ServerResult:
    """Give ``role`` a server, replacing one of the same name in the same file.

    The roster rules run before anything is written. In a project, ``ROSTER.md`` is
    rewritten and the change is logged in ``DECISIONS.md``, since it widens what the role
    can reach.

    Args:
        role: Role ID; it must be bound in the user-level or project config.
        name: Server name, already validated.
        server: The server.
        config_path: User-level ``caokit.toml`` (default location if None).
        repo: Project root to change that project only; None for the user level.
        runner: Command runner, used to detect the project's validation command.
        today: Date for the decision log; today's if None.

    Returns:
        The file written and the roster warnings.

    Raises:
        McpError: Unknown role or the roster rules reject the result.
        ConfigError: The user-level or project config is missing or invalid.
    """
    config_path = Path(config_path) if config_path else default_path()
    base = load_config(config_path)
    if repo:
        ov = load_overrides(repo)
        if role not in base.roles and "tool" not in ov.roles.get(role, {}):
            raise McpError(f"unknown role {role!r}; roles: {', '.join(base.roles)}")
        ov.mcp_servers.setdefault(role, {})[name] = server
        cfg = apply_overrides(base, ov, repo)
        warnings = _check(cfg, role)
        path = Path(repo) / PROJECT_FILE
        path.write_text(dump_overrides(ov), encoding="utf-8")
        write_roster(Path(repo), cfg, runner)
        append_decision(
            Path(repo),
            today or date.today().isoformat(),
            f"{role} given MCP server {name}",
            describe(server),
            "The human's `caokit mcp add`",
        )
        return ServerResult(path, warnings)
    if role not in base.roles:
        raise McpError(f"unknown role {role!r}; roles: {', '.join(base.roles)}")
    base.roles[role].mcp_servers[name] = server
    warnings = _check(base, role)
    config_path.write_text(dump_config(base), encoding="utf-8")
    return ServerResult(config_path, warnings)


def set_claude_server(
    role: str,
    name: str,
    entries: Sequence[str],
    config_path: Path | None = None,
    repo: Path | None = None,
    runner: Runner = default_runner,
    today: str | None = None,
) -> ServerResult:
    """Replace what ``role`` may use of the Claude Code server ``name``; nothing removes it.

    In a project, the role's whole list is written to the project file, starting from the
    user-level one, because a project's list replaces it.

    Args:
        role: Role ID; it must be bound in the user-level or project config.
        name: Server name as ``claude mcp list`` shows it.
        entries: ``[name]`` for every tool, ``name/tool`` for single ones, or empty to remove.
        config_path: User-level ``caokit.toml`` (default location if None).
        repo: Project root to change that project only; None for the user level.
        runner: Command runner, used to detect the project's validation command.
        today: Date for the decision log; today's if None.

    Returns:
        The file written and the roster warnings.

    Raises:
        McpError: Unknown role, nothing to remove, or the roster rules reject the result.
        ConfigError: The user-level or project config is missing or invalid.
    """
    config_path = Path(config_path) if config_path else default_path()
    base = load_config(config_path)
    ov = load_overrides(repo) if repo else None
    cfg = apply_overrides(base, ov, repo) if ov else base
    if role not in cfg.roles:
        raise McpError(f"unknown role {role!r}; roles: {', '.join(cfg.roles)}")
    had = cfg.roles[role].claude_servers
    kept = [s for s in had if s.partition("/")[0] != name]
    if not entries and len(kept) == len(had):
        raise McpError(f"{role} has no server {name!r}")
    new = parse_claude_servers([*kept, *entries], "claude_servers")
    if not (repo and ov):
        base.roles[role].claude_servers = new
        warnings = _check(base, role)
        config_path.write_text(dump_config(base), encoding="utf-8")
        return ServerResult(config_path, warnings)
    ov.claude_servers[role] = new
    cfg = apply_overrides(base, ov, repo)
    warnings = _check(cfg, role)
    path = Path(repo) / PROJECT_FILE
    path.write_text(dump_overrides(ov), encoding="utf-8")
    write_roster(Path(repo), cfg, runner)
    append_decision(
        Path(repo),
        today or date.today().isoformat(),
        f"{role} {'given' if entries else 'no longer given'} {name} from the human's Claude Code",
        ", ".join(entries) or "removed from the project config",
        f"The human's `caokit mcp {'use' if entries else 'remove'}`",
    )
    return ServerResult(path, warnings)


def remove_server(
    role: str,
    name: str,
    config_path: Path | None = None,
    repo: Path | None = None,
    runner: Runner = default_runner,
    today: str | None = None,
) -> Path:
    """Take a server away from ``role`` in one file; the other file is not touched.

    Raises:
        McpError: The file does not give ``role`` that server, or the roster rules reject
            the result.
        ConfigError: The user-level or project config is missing or invalid.
    """
    config_path = Path(config_path) if config_path else default_path()
    base = load_config(config_path)
    if repo:
        ov = load_overrides(repo)
        path = Path(repo) / PROJECT_FILE
        mine = ov.mcp_servers.get(role, {})
        if name not in mine:
            inherited = name in base.roles[role].mcp_servers if role in base.roles else False
            hint = (
                " (it comes from the user-level config; run without --project)" if inherited else ""
            )
            raise McpError(f"{role} has no server {name!r} in {path}{hint}")
        del mine[name]
        if not mine:
            del ov.mcp_servers[role]
        cfg = apply_overrides(base, ov, repo)
        _check(cfg, role)
        path.write_text(dump_overrides(ov), encoding="utf-8")
        write_roster(Path(repo), cfg, runner)
        append_decision(
            Path(repo),
            today or date.today().isoformat(),
            f"{role} no longer given MCP server {name}",
            "removed from the project config",
            "The human's `caokit mcp remove`",
        )
        return path
    if name not in (base.roles[role].mcp_servers if role in base.roles else {}):
        raise McpError(f"{role} has no server {name!r} in {config_path}")
    del base.roles[role].mcp_servers[name]
    _check(base, role)
    config_path.write_text(dump_config(base), encoding="utf-8")
    return config_path
