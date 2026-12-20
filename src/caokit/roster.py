"""Roster rules (guardrails) that decide whether a Config is allowed."""

from dataclasses import dataclass, field

from .adapters import ROLES, Adapter, AdapterError, effort_error, load_adapter, vendor_of
from .config import Config
from .render import check_role_text, load_role
from .servers import McpServer


@dataclass
class Result:
    """Outcome of checking a roster: errors block, warnings inform.

    Attributes:
        errors: Violations that must stop `company create` and `install`.
        warnings: Risks the user should see but may accept.
    """

    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def check_roster(cfg: Config) -> Result:
    """Apply every guardrail to ``cfg`` and return all errors and warnings.

    Rules: tools must exist and not be parked; a tool must be allowed to fill
    the role; a soft-enforcement engineer or General needs an explicit opt-in; the
    inspector must be independent of the engineer (different tool and model
    vendor); an effort level must be one the tool accepts; a single-provider setup is
    flagged. A custom role must have a usable role file, and on a soft-enforcement tool
    its limits are flagged as advisory.

    Args:
        cfg: The configuration to check.

    Returns:
        All errors and warnings found; never raises for a bad roster.
    """
    res = Result()
    adapters: dict[str, Adapter] = {}
    for role, b in cfg.roles.items():
        try:
            a = load_adapter(b.tool)
        except AdapterError:
            res.errors.append(f"roles.{role}: unknown tool {b.tool!r}")
            continue
        adapters[role] = a
        if a.status == "parked":
            res.errors.append(f"roles.{role}: tool {b.tool!r} is parked and cannot be selected")
            continue  # no point checking capabilities of an unselectable tool
        if role not in ROLES:
            _check_custom_role(cfg, role, a, res)
        if not a.cap(role).can_fill:
            res.errors.append(f"roles.{role}: tool {b.tool!r} cannot fill the {role} role")
        if b.effort and (why := effort_error(a, b.effort)):
            res.errors.append(f"roles.{role}: {why}")
        # Soft enforcement means CAO cannot deny tools. The engineer has write + shell, and the
        # General is meant to have neither, so both need an explicit opt-in.
        opt_in = {"engineer": cfg.allow_soft_engineer, "general": cfg.allow_soft_general}
        if role in opt_in and a.enforcement == "soft":
            if not opt_in[role]:
                res.errors.append(
                    f"roles.{role}: tool {b.tool!r} has soft enforcement (tool limits are "
                    f"advisory); pass --allow-soft-{role} to accept this"
                )
            else:
                res.warnings.append(
                    f"{role} uses {b.tool!r}: its tool limits are advisory only, nothing "
                    "stops it from writing or running anything it can reach"
                )
    for role, a in adapters.items():
        if cfg.roles[role].tools and a.status != "parked":
            res.warnings.append(
                f"roles.{role} is given {', '.join(cfg.roles[role].tools)}: it can read the web, "
                "where a page may try to give it instructions, and what it looks up leaves your "
                "machine"
            )
        if cfg.roles[role].claude_servers and a.status != "parked":
            _check_claude_servers(role, cfg.roles[role].claude_servers, a, res)
        if cfg.roles[role].mcp_servers and a.status != "parked":
            _check_servers(role, cfg.roles[role].mcp_servers, a, res)
    if "engineer" in adapters and "inspector" in adapters:
        _check_cross_provider(cfg, adapters, res)
    if len({b.tool for b in cfg.roles.values()}) == 1:
        res.warnings.append(
            "single provider in use: independent cross-provider review is not possible"
        )
    return res


def _check_servers(role: str, servers: dict[str, McpServer], adapter: Adapter, res: Result) -> None:
    """Warn that extra MCP servers widen a role's reach; more so for the General or a soft tool."""
    names = ", ".join(servers)
    res.warnings.append(
        f"roles.{role} can use MCP server(s) {names}: CAO cannot limit which of their tools it "
        "calls, so everything they expose is available to it"
    )
    if role == "general":
        res.warnings.append(
            "the General is meant to coordinate, not to edit or send anything itself; a server "
            "that can write gives it that power. Prefer giving it to the role doing the work"
        )
    if adapter.enforcement == "soft":
        res.warnings.append(
            f"roles.{role} uses {adapter.id!r}, which registers MCP servers in its own "
            "machine-wide config, so they stay for every session until removed"
        )


def _check_claude_servers(
    role: str, servers: tuple[str, ...], adapter: Adapter, res: Result
) -> None:
    """Refuse ``claude_servers`` on another tool; warn what the role can do with them."""
    if adapter.cao_provider != "claude_code":
        res.errors.append(f"roles.{role}: claude_servers needs a Claude tool, not {adapter.id!r}")
        return
    res.warnings.append(
        f"roles.{role} can use {', '.join(servers)} from your Claude Code, signed in as you"
    )
    if whole := [s for s in servers if "/" not in s]:
        res.warnings.append(
            f"roles.{role} gets every tool of {', '.join(whole)}, including any that change, share "
            "or delete; `caokit mcp use ROLE NAME --only TOOL,TOOL` gives it less"
        )


def _check_custom_role(cfg: Config, role: str, adapter: Adapter, res: Result) -> None:
    """Check a custom role's file, and flag advisory limits on a soft-enforcement tool."""
    try:
        errors, warnings = check_role_text(load_role(role, cfg.role_dirs))
    except ValueError as e:
        res.errors.append(f"roles.{role}: {e}")
        return
    res.errors += [f"roles.{role}: {e}" for e in errors]
    res.warnings += [f"roles.{role}: {w}" for w in warnings]
    if adapter.enforcement == "soft":
        res.warnings.append(
            f"custom role {role} uses {adapter.id!r}: the tool limits in its role file are "
            "advisory only"
        )


def _check_cross_provider(cfg: Config, adapters: dict[str, Adapter], res: Result) -> None:
    """Require the inspector to differ from the engineer in tool AND model vendor.

    Args:
        cfg: The configuration being checked.
        adapters: Loaded adapters keyed by role (engineer and inspector present).
        res: Result to append errors or warnings to.
    """
    eb, ib = cfg.roles["engineer"], cfg.roles["inspector"]
    problems: list[str] = []
    if eb.tool == ib.tool:
        problems.append(f"engineer and inspector both use tool {eb.tool!r}")
    # Vendor check catches e.g. an Antigravity inspector running a Claude model.
    ev = vendor_of(adapters["engineer"], eb.model)
    iv = vendor_of(adapters["inspector"], ib.model)
    if ev == iv:
        problems.append(f"engineer and inspector models are the same vendor ({ev})")
    for p in problems:
        msg = "cross-provider inspection violated: " + p
        if cfg.allow_single_provider:
            res.warnings.append(msg)
        else:
            res.errors.append(msg + " (--allow-single-provider to override)")
