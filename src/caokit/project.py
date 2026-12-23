"""Project-level configuration: per-project overrides layered on the user-level company.

The user-level ``caokit.toml`` (``~/.config/caokit``) defines the default roster. A
project may add ``<repo>/.caokit/caokit.toml`` with a project name and overrides for
individual roles. The *effective* config is the user-level one with those overrides
applied, and its profiles are named ``<project>_<role>-<tool>`` so projects never
overwrite each other in CAO's machine-global profile store.

Example project file::

    schema = 1
    [project]
    name = "myapp"
    [policy]
    allow_soft_engineer = false
    [roles.engineer]
    model = "sonnet"            # tool omitted: keep the user-level tool
    effort = "high"             # Claude reasoning effort for this role
    [roles.general]
    tools = ["web_fetch"]       # web access for a role that has none
    claude_servers = ["claude.ai Google Drive"]    # from your own Claude Code
    [roles.general.mcp_servers.docs]    # an extra MCP server for one role
    command = "npx"
    args = ["-y", "some-docs-server"]
"""

import json
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from .adapters import (
    ROLE_ID_RE,
    ROLES,
    AdapterError,
    Runner,
    default_runner,
    load_adapter,
    ordered_roles,
    validate_model,
)
from .config import (
    POLICY_KEYS,
    SCHEMA,
    Binding,
    Config,
    ConfigError,
    _only,
    dump_mcp_servers,
    parse_claude_servers,
    parse_mcp_servers,
    parse_tools,
)
from .render import validate_project_name
from .roster import check_roster
from .servers import McpServer

# Lives under .caokit/, which the managed .gitignore block ignores (except contracts/).
PROJECT_FILE = Path(".caokit") / "caokit.toml"
# The folder was called .company before 0.3.0.
LEGACY_DIR = ".company"


def legacy_hint(repo: Path) -> str:
    """Return how to migrate a project that still has the pre-0.3.0 ``.company`` folder.

    Returns:
        An instruction to append to an error, or "" if there is nothing to migrate.
    """
    repo = Path(repo)
    if (repo / LEGACY_DIR).is_dir() and not (repo / ".caokit").exists():
        return (
            f" This project has the old `{LEGACY_DIR}/` folder: rename it with "
            f"`mv {repo / LEGACY_DIR} {repo / '.caokit'}`, then run `caokit init {repo}` "
            "(updates .gitignore and ROSTER.md) and `caokit install` again."
        )
    return ""


# A project's own custom role files; searched before the user-level roles folder.
PROJECT_ROLES = Path(".caokit") / "roles"
_POLICY_KEYS = POLICY_KEYS


@dataclass
class Overrides:
    """A project's name and its per-role / policy overrides.

    Attributes:
        name: Project slug used to namespace profile names.
        roles: For each overridden role, only the keys given: ``tool``, ``model``
            and/or ``effort``.
        mcp_servers: Extra MCP servers the project gives each role, by role then name.
        tools: Extra CAO tools the project sets for a role; they replace the user-level
            ones, so an empty tuple takes those away.
        claude_servers: Servers of the human's own Claude Code the project sets for a role;
            they replace the user-level ones in the same way.
        policy: Policy switches the project sets explicitly.
        keep_archived_days: Days an archived task file is kept before ``tasks prune``
            deletes it; None keeps archived tasks forever.
        worktrees: Give each source-changing task its own git worktree (CAO ``use_worktree``).
    """

    name: str
    roles: dict[str, dict[str, str]] = field(default_factory=dict)
    mcp_servers: dict[str, dict[str, McpServer]] = field(default_factory=dict)
    tools: dict[str, tuple[str, ...]] = field(default_factory=dict)
    claude_servers: dict[str, tuple[str, ...]] = field(default_factory=dict)
    policy: dict[str, bool] = field(default_factory=dict)
    keep_archived_days: int | None = None
    worktrees: bool = False


def parse_overrides(d: dict[str, Any]) -> Overrides:
    """Validate a parsed project ``caokit.toml`` and build :class:`Overrides`.

    Args:
        d: The dict produced by parsing the project file.

    Returns:
        The validated overrides.

    Raises:
        ConfigError: Wrong schema, missing/invalid project name, unknown key or role,
            or a value of the wrong type.
    """
    _only(d, {"schema", "project", "policy", "roles", "tasks"}, "")
    if d.get("schema") != SCHEMA:
        raise ConfigError(f"schema must be {SCHEMA} (got {d.get('schema')!r})")
    proj = d.get("project")
    if not isinstance(proj, dict) or not isinstance(proj.get("name"), str):
        raise ConfigError("project.name is required (a string)")
    _only(proj, {"name"}, "project")
    try:
        name = validate_project_name(proj["name"])
    except ValueError as e:
        raise ConfigError(str(e)) from e
    pol = d.get("policy", {})
    _only(pol, _POLICY_KEYS, "policy")
    for k, v in pol.items():
        if not isinstance(v, bool):
            raise ConfigError(f"policy.{k} must be true or false")
    roles: dict[str, dict[str, str]] = {}
    servers: dict[str, dict[str, McpServer]] = {}
    tools: dict[str, tuple[str, ...]] = {}
    mine: dict[str, tuple[str, ...]] = {}
    for role, o in d.get("roles", {}).items():
        if role not in ROLES and not ROLE_ID_RE.match(role):
            raise ConfigError(
                f"invalid role name: roles.{role} (a custom role uses lowercase letters and "
                f"digits only; built-in: {', '.join(ROLES)})"
            )
        extras = {"tools", "mcp_servers", "claude_servers"}
        _only(o, {"tool", "model", "effort", *extras}, f"roles.{role}")
        keys = {k: v for k, v in o.items() if k not in extras}
        for k, v in keys.items():
            if not isinstance(v, str) or not v:
                raise ConfigError(f"roles.{role}.{k} must be a non-empty string")
        found = parse_mcp_servers(o.get("mcp_servers", {}), f"roles.{role}.mcp_servers")
        if found:
            servers[role] = found
        if "tools" in o:
            tools[role] = parse_tools(o["tools"], f"roles.{role}.tools")
        if "claude_servers" in o:
            mine[role] = parse_claude_servers(o["claude_servers"], f"roles.{role}.claude_servers")
        # A role that only adds servers or tools has no entry of its own.
        if keys or not (found or role in tools or role in mine):
            roles[role] = keys
    tasks = d.get("tasks", {})
    _only(tasks, {"keep_archived_days", "worktrees"}, "tasks")
    if not isinstance(tasks.get("worktrees", False), bool):
        raise ConfigError("tasks.worktrees must be true or false")
    days = tasks.get("keep_archived_days")
    if days is not None and (isinstance(days, bool) or not isinstance(days, int) or days < 1):
        raise ConfigError("tasks.keep_archived_days must be a whole number of days, at least 1")
    return Overrides(
        name=name,
        roles=roles,
        mcp_servers=servers,
        tools=tools,
        claude_servers=mine,
        policy=dict(pol),
        keep_archived_days=days,
        worktrees=tasks.get("worktrees", False),
    )


def load_overrides(repo: Path) -> Overrides:
    """Read and validate ``<repo>/.caokit/caokit.toml``.

    Args:
        repo: Project root.

    Returns:
        The validated overrides.

    Raises:
        ConfigError: The file is missing, is not valid TOML, or fails validation.
    """
    path = Path(repo) / PROJECT_FILE
    if not path.is_file():
        raise ConfigError(
            legacy_hint(repo).strip()
            or f"no project config at {path}; run `caokit init {repo} --name <project>` first"
        )
    try:
        return parse_overrides(tomllib.loads(path.read_text(encoding="utf-8")))
    except ValueError as e:  # TOMLDecodeError subclasses ValueError
        raise ConfigError(f"invalid TOML in {path}: {e}") from e


def worktrees_enabled(repo: Path) -> bool:
    """Return True if the project turned per-task worktrees on (False without a project file).

    Raises:
        ConfigError: The project file exists but is invalid.
    """
    if not (Path(repo) / PROJECT_FILE).is_file():
        return False
    return load_overrides(repo).worktrees


def dump_overrides(ov: Overrides) -> str:
    """Serialise overrides to TOML text.

    Args:
        ov: The overrides to write.

    Returns:
        TOML text that :func:`parse_overrides` round-trips.
    """
    q = json.dumps  # JSON string escaping is valid TOML basic-string escaping
    out = [f"schema = {SCHEMA}", "", "[project]", f"name = {q(ov.name)}"]
    if ov.policy:
        out += ["", "[policy]"] + [f"{k} = {str(v).lower()}" for k, v in ov.policy.items()]
    for role in ordered_roles(
        {*ov.roles, *ov.mcp_servers, *ov.tools, *ov.claude_servers}
    ):  # fixed order: stable across runs
        out += ["", f"[roles.{role}]"] + [
            f"{k} = {q(v)}" for k, v in ov.roles.get(role, {}).items()
        ]
        if role in ov.tools:
            out.append(f"tools = {q(ov.tools[role])}")
        if role in ov.claude_servers:
            out.append(f"claude_servers = {q(ov.claude_servers[role])}")
        out += dump_mcp_servers(role, ov.mcp_servers.get(role, {}))
    tasks = []
    if ov.keep_archived_days is not None:
        tasks.append(f"keep_archived_days = {ov.keep_archived_days}")
    if ov.worktrees:
        tasks.append("worktrees = true")
    if tasks:
        out += ["", "[tasks]", *tasks]
    return "\n".join(out) + "\n"


def apply_overrides(base: Config, ov: Overrides, repo: Path | None = None) -> Config:
    """Layer a project's overrides on the user-level config.

    Merge rules, per role: a given ``tool``/``model``/``effort`` replaces the base value.
    If the tool changes, a base model or effort not given again is dropped (a model ID or
    effort level from one tool is meaningless for another), so the tool default applies.
    A custom role may exist only in the project; it then needs a ``tool``.
    Servers are merged by name: the project's replace a user-level one of the same name and
    the rest are kept, whatever the tool (a server is not tied to one tool as a model is).
    A given ``tools`` list replaces the user-level one; CAO names them the same for every tool.
    ``claude_servers`` works the same way, but inherited ones are dropped when the tool changes.

    Args:
        base: The user-level configuration.
        ov: The project's overrides.
        repo: Project root. Its ``.caokit/roles`` folder is searched for custom role files
            before the user-level one.

    Returns:
        A new config named for the project; ``base`` is not modified.

    Raises:
        ConfigError: A role the user-level config does not bind is given without a tool.
    """
    roles = {r: replace(b, mcp_servers=dict(b.mcp_servers)) for r, b in base.roles.items()}
    for role in dict.fromkeys((*ov.roles, *ov.mcp_servers, *ov.tools, *ov.claude_servers)):
        o, added = ov.roles.get(role, {}), ov.mcp_servers.get(role, {})
        b = base.roles.get(role)
        if b is None:
            if "tool" not in o:
                raise ConfigError(
                    f"roles.{role}: no tool; the user-level config does not bind this role"
                )
            roles[role] = Binding(
                o["tool"],
                o.get("model"),
                o.get("effort"),
                dict(added),
                ov.tools.get(role, ()),
                ov.claude_servers.get(role, ()),
            )
            continue
        tool = o.get("tool", b.tool)
        keep = tool == b.tool
        roles[role] = Binding(
            tool,
            o.get("model", b.model if keep else None),
            o.get("effort", b.effort if keep else None),
            {**b.mcp_servers, **added},
            ov.tools.get(role, b.tools),
            ov.claude_servers.get(role, b.claude_servers if keep else ()),
        )
    return Config(
        roles={r: roles[r] for r in ordered_roles(roles)},
        role_dirs=((Path(repo) / PROJECT_ROLES,) if repo else ()) + tuple(base.role_dirs),
        allow_soft_engineer=ov.policy.get("allow_soft_engineer", base.allow_soft_engineer),
        allow_soft_general=ov.policy.get("allow_soft_general", base.allow_soft_general),
        allow_single_provider=ov.policy.get("allow_single_provider", base.allow_single_provider),
        expected_cao_version=base.expected_cao_version,
        project=ov.name,
    )


def parse_override_specs(specs: Sequence[str]) -> dict[str, dict[str, str]]:
    """Parse ``--override`` CLI values into per-role overrides.

    Accepted forms: ``role=tool``, ``role=tool:model`` and ``role=:model`` (model only,
    keeping the user-level tool), each optionally followed by ``@effort``; ``role=@effort``
    sets only the effort.

    Args:
        specs: Values such as ``engineer=claude:sonnet``.

    Returns:
        Mapping of role to the keys given for it.

    Raises:
        ConfigError: A spec is malformed or names an unknown role.
    """
    out: dict[str, dict[str, str]] = {}
    for spec in specs:
        role, sep, rest = spec.partition("=")
        rest, at, effort = rest.partition("@")
        if not sep or not ROLE_ID_RE.match(role) or not (rest or effort) or (at and not effort):
            raise ConfigError(
                f"bad --override {spec!r}: use role=tool[:model][@effort], role=:model[@effort] "
                f"or role=@effort (built-in roles: {', '.join(ROLES)}; custom roles by their name)"
            )
        tool, _, model = rest.partition(":")
        entry: dict[str, str] = {}
        if tool:
            entry["tool"] = tool
        if model:
            entry["model"] = model
        if effort:
            entry["effort"] = effort
        out[role] = {**out.get(role, {}), **entry}
    return out


def resolve_project(
    repo: Path, base: Config, name: str | None, specs: Sequence[str]
) -> tuple[Config, Overrides | None]:
    """Work out the effective config for a project.

    With ``name`` or ``specs``, build new overrides (to be written by the caller).
    Otherwise load the project's existing file. With neither and no file, the project
    is not namespaced and the user-level config applies unchanged.

    Args:
        repo: Project root.
        base: The user-level configuration.
        name: Project slug from ``--name``, if given.
        specs: ``--override`` values, if any.

    Returns:
        ``(effective_config, new_overrides)``. ``new_overrides`` is None when nothing
        new needs writing.

    Raises:
        ConfigError: Overrides without a name, bad specs, or an invalid project file.
    """
    if name or specs:
        if not name:
            raise ConfigError("--override needs --name <project> so the profiles are namespaced")
        try:
            validate_project_name(name)
        except ValueError as e:
            raise ConfigError(str(e)) from e
        ov = Overrides(name=name, roles=parse_override_specs(specs))
        return apply_overrides(base, ov, repo), ov
    if (Path(repo) / PROJECT_FILE).is_file():
        return apply_overrides(base, load_overrides(repo), repo), None
    return base, None


def effective_config(repo: Path, base: Config) -> Config:
    """Return the project's effective config (requires an existing project file).

    Args:
        repo: Project root.
        base: The user-level configuration.

    Returns:
        ``base`` with the project's overrides applied and its name set.

    Raises:
        ConfigError: The project file is missing or invalid.
    """
    return apply_overrides(base, load_overrides(repo), repo)


def check_effective(
    cfg: Config, ov: Overrides | None, runner: Runner = default_runner
) -> tuple[list[str], list[str]]:
    """Run the roster rules and validate overridden models against their tools.

    Args:
        cfg: The effective config.
        ov: The overrides being applied, or None to check the roster rules only.
        runner: Command runner used to ask tools for their model lists.

    Returns:
        ``(errors, warnings)``.
    """
    res = check_roster(cfg)
    errors, warnings = list(res.errors), list(res.warnings)
    for role in ov.roles if ov else {}:
        b = cfg.roles[role]
        if not b.model:
            continue
        try:
            adapter = load_adapter(b.tool)
        except AdapterError:
            continue  # unknown tool is already reported by the roster rules
        e, w = validate_model(adapter, b.model, runner, role)
        errors += [f"roles.{role}: {x}" for x in e]
        warnings += [f"roles.{role}: {x}" for x in w]
    return errors, warnings


def set_keep_archived_days(repo: Path, days: int) -> Path:
    """Record how long archived tasks are kept in the project's ``caokit.toml``.

    Args:
        repo: Project root; it must already have a project file (``caokit init --name``).
        days: Days to keep an archived task, at least 1.

    Returns:
        The path written.

    Raises:
        ConfigError: No project file, an invalid existing file, or ``days`` below 1.
    """
    if days < 1:
        raise ConfigError("tasks.keep_archived_days must be a whole number of days, at least 1")
    ov = load_overrides(repo)
    ov.keep_archived_days = days
    path = Path(repo) / PROJECT_FILE
    path.write_text(dump_overrides(ov), encoding="utf-8")
    return path


def set_worktrees(repo: Path, on: bool) -> Path:
    """Turn per-task git worktrees on or off in the project's ``caokit.toml``.

    Args:
        repo: Project root; it must already have a project file (``caokit init --name``).
        on: True to have the General dispatch each engineer into its own worktree.

    Returns:
        The path written.

    Raises:
        ConfigError: No project file or an invalid existing one.
    """
    ov = load_overrides(repo)
    ov.worktrees = on
    path = Path(repo) / PROJECT_FILE
    path.write_text(dump_overrides(ov), encoding="utf-8")
    return path
