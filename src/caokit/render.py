"""Render concrete CAO profiles from a tool-agnostic role body and a tool adapter."""

import json
import re
from collections.abc import Mapping, Sequence
from importlib import resources
from pathlib import Path

from .adapters import ROLES, Adapter
from .servers import HttpServer, McpServer

# Mirrors CAO 2.5.4 install_service._PROFILE_NAME_RE; dots are NOT allowed.
PROFILE_NAME_RE = r"^[A-Za-z0-9_-]{1,64}$"
# Role and tool IDs: lowercase alphanumerics only, so "-" in a name is an unambiguous separator.
_PART_RE = re.compile(r"^[a-z0-9]+$")


# Project slug: lowercase alphanumerics and "-", at most 24 chars. It must not contain "_" because
# "_" separates the project from "<role>-<tool>", which keeps the full name unambiguous, and the
# cap keeps "<project>_<role>-<tool>" well under CAO's 64-character limit.
PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,23}$")


def validate_project_name(project: str) -> str:
    """Check a project slug.

    Args:
        project: Candidate slug, e.g. ``myapp``.

    Returns:
        The slug unchanged.

    Raises:
        ValueError: If it is not 1-24 chars of lowercase letters, digits and ``-``.
    """
    if not PROJECT_RE.match(project):
        raise ValueError(
            f"invalid project name {project!r}: use 1-24 lowercase letters, digits or '-' "
            "(start with a letter or digit)"
        )
    return project


def profile_name(role: str, tool: str, project: str | None = None) -> str:
    """Build the concrete CAO profile name.

    Shared profiles are ``<role>-<tool>``; project-scoped ones are
    ``<project>_<role>-<tool>`` so projects never overwrite each other in CAO's
    machine-global profile store.

    Args:
        role: Role ID, e.g. ``inspector``.
        tool: Tool ID, e.g. ``antigravity``.
        project: Project slug, or None for the shared (machine-wide) profile.

    Returns:
        The profile name, e.g. ``inspector-antigravity`` or ``myapp_inspector-antigravity``.

    Raises:
        ValueError: If a part is invalid or the result is not a valid CAO profile name.
    """
    for part in (role, tool):
        if not _PART_RE.match(part):
            raise ValueError(f"invalid name part {part!r}")
    name = f"{role}-{tool}"
    if project is not None:
        name = f"{validate_project_name(project)}_{name}"
    if not re.match(PROFILE_NAME_RE, name):
        raise ValueError(f"invalid profile name {name!r}")
    return name


def role_file(role: str, role_dirs: Sequence[Path]) -> Path | None:
    """Find a custom role's file: the first ``<dir>/<role>.md`` that exists, or None."""
    if not _PART_RE.match(role):
        return None
    return next((d / (role + ".md") for d in role_dirs if (d / (role + ".md")).is_file()), None)


def load_role(role: str, role_dirs: Sequence[Path] = ()) -> str:
    """Read a tool-agnostic role file.

    A built-in role always comes from the package, so a file in ``role_dirs`` can never
    replace the General or weaken another built-in. A custom role comes from ``role_dirs``.

    Args:
        role: Role ID (validated so it cannot traverse out of a roles folder).
        role_dirs: Folders searched, in order, for a custom role's ``<role>.md``.

    Returns:
        The full markdown text, frontmatter included.

    Raises:
        ValueError: If ``role`` is not a valid role ID or a custom role has no file.
    """
    if not _PART_RE.match(role):
        raise ValueError(f"invalid role {role!r}")
    if role in ROLES:
        return (resources.files("caokit") / "data" / "roles" / (role + ".md")).read_text(
            encoding="utf-8"
        )
    path = role_file(role, role_dirs)
    if path is None:
        where = ", ".join(str(d) for d in role_dirs) or "no roles folder configured"
        raise ValueError(f"no role file {role}.md (looked in: {where})")
    return path.read_text(encoding="utf-8")


def split_frontmatter(text: str) -> tuple[list[str], str] | None:
    """Split a role file into frontmatter lines and body; None without frontmatter."""
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    return (m.group(1).split("\n"), m.group(2)) if m else None


def role_description(text: str) -> str:
    """Return the ``description:`` of a role file, unquoted; empty if it has none."""
    for line in (split_frontmatter(text) or ([], ""))[0]:
        if line.startswith("description:"):
            return line.split(":", 1)[1].strip().strip("\"'")
    return ""


def check_role_text(text: str) -> tuple[list[str], list[str]]:
    """Check that a custom role file can become a safe, usable CAO profile.

    Args:
        text: The role file's text.

    Returns:
        ``(errors, warnings)``. Errors: no frontmatter, no ``role:`` line (the provider and
        model are inserted after it), no description (the General picks a custom role by its
        description), a ``name:`` line (caokit sets the name), or an allow-everything tool
        list. Warning: no ``@cao-mcp-server``, so the role cannot report back.
    """
    parts = split_frontmatter(text)
    if parts is None:
        return ["it has no frontmatter (a block between two `---` lines at the top)"], []
    fm = parts[0]
    errors, warnings = [], []
    if not any(line.startswith("role:") for line in fm):
        errors.append("its frontmatter has no `role:` line")
    if not role_description(text):
        errors.append("its frontmatter has no `description:`; the General chooses by it")
    if any(line.startswith("name:") for line in fm):
        errors.append("remove its `name:` line; caokit sets the profile name")
    if any(re.fullmatch(r"\s*-\s*[\"']?\*[\"']?\s*", line) for line in fm):
        errors.append('allowedTools contains "*", which bypasses every restriction')
    if "@cao-mcp-server" not in "\n".join(fm):
        warnings.append("allowedTools has no `@cao-mcp-server`, so it cannot report back")
    return errors, warnings


def _block_end(lines: list[str], key: str) -> int | None:
    """Return the index just past the block-style ``key:`` entry in frontmatter, or None.

    Raises:
        ValueError: ``key`` is written inline (``key: [..]``), which cannot be extended.
    """
    start = next((i for i, line in enumerate(lines) if line.startswith(key + ":")), None)
    if start is None:
        return None
    if lines[start].split(":", 1)[1].strip():
        raise ValueError(f"write `{key}:` as an indented block so caokit can add to it")
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or lines[end][0] in " \t-"):
        end += 1
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    return end


def block_lines(lines: list[str], key: str) -> list[str]:
    """Return the lines inside the block-style ``key:`` entry, or [] if there is none."""
    end = _block_end(lines, key)
    if end is None:
        return []
    start = next(i for i, line in enumerate(lines) if line.startswith(key + ":"))
    return lines[start + 1 : end]


def block_items(lines: list[str], key: str) -> list[str]:
    """Return the unquoted items of the block-style list ``key:``."""
    items = (line.strip().removeprefix("-").strip() for line in block_lines(lines, key))
    return [i.strip("\"'") for i in items if i and not i.startswith("#")]


def _server_lines(name: str, srv: McpServer) -> list[str]:
    """Render one ``mcpServers`` entry; JSON strings are valid YAML double-quoted scalars."""
    q = json.dumps
    if isinstance(srv, HttpServer):
        return [f"  {name}:", "    type: http", f"    url: {q(srv.url)}"]
    args = "[" + ", ".join(q(a) for a in srv.args) + "]"
    return [f"  {name}:", "    type: stdio", f"    command: {q(srv.command)}", f"    args: {args}"]


def _add_servers(fm: list[str], servers: Mapping[str, McpServer]) -> list[str]:
    """Return frontmatter with ``servers`` added to ``mcpServers`` and ``allowedTools``.

    ``allowedTools`` gets an ``@name`` entry per server so the profile states what the role
    may reach. A role file with no ``allowedTools`` keeps CAO's role defaults, which CAO
    extends with every declared server, so nothing is added there.

    Raises:
        ValueError: A block is written inline, or the role file already declares a server
            with the same name.
    """
    out = list(fm)
    names = sorted(servers)
    end = _block_end(out, "mcpServers")
    if end is None:
        out += ["mcpServers:"]
        end = len(out)
    declared = {line.strip().rstrip(":") for line in out if line.startswith("  ") and ":" in line}
    if clash := [n for n in names if n in declared]:
        raise ValueError(f"the role file already declares a server named {', '.join(clash)}")
    out[end:end] = [line for n in names for line in _server_lines(n, servers[n])]
    allowed = _block_end(out, "allowedTools")
    if allowed is not None:
        out[allowed:allowed] = [f'  - "@{n}"' for n in names]
    return out


def _add_tools(fm: list[str], tools: Sequence[str]) -> list[str]:
    """Return frontmatter with ``tools`` added to ``allowedTools``, skipping any already there.

    Raises:
        ValueError: There is no ``allowedTools`` block. Adding one would replace CAO's role
            defaults with these tools alone.
    """
    end = _block_end(fm, "allowedTools")
    if end is None:
        raise ValueError("the role file has no `allowedTools:`; list the tools there instead")
    have = block_items(fm, "allowedTools")
    return [*fm[:end], *(f'  - "{t}"' for t in tools if t not in have), *fm[end:]]


def render_profile(
    role: str,
    adapter: Adapter,
    model: str | None,
    project: str | None = None,
    role_dirs: Sequence[Path] = (),
    effort: str | None = None,
    mcp_servers: Mapping[str, McpServer] | None = None,
    tools: Sequence[str] = (),
    native_agent: bool = False,
) -> str:
    """Combine a role body with a tool adapter into a complete CAO profile.

    Output is deterministic, since CAO stores profiles byte for byte and the
    installer verifies the stored copy against this text.

    Args:
        role: Role ID.
        adapter: The tool adapter that fills the role.
        model: Model ID to pin, or None to omit ``model:`` (tool default applies).
        project: Project slug to namespace the profile name with, or None for shared.
        role_dirs: Folders searched for a custom role's file.
        effort: Reasoning-effort level, written under the adapter's ``effort_key`` (for
            Claude, ``claudeConfig: {"effort": ...}``); None omits it.
        mcp_servers: Extra MCP servers for this role, added to the role file's own. They are
            written in name order so the output is deterministic.
        tools: Extra CAO tools to allow, added to the role file's own.
        native_agent: Start the role as the Claude Code agent of the same name, whose file
            ``claude_agent`` writes.

    Returns:
        The profile text (frontmatter + body + optional "Tool notes" section).

    Raises:
        ValueError: If the role file is missing or has no frontmatter, the tool has no
            effort setting, or the servers or tools cannot be added to the role file's
            frontmatter.
    """
    parts = split_frontmatter(load_role(role, role_dirs))
    if parts is None:
        raise ValueError(f"role {role} has no frontmatter")
    fm_lines, body = parts
    if tools:
        fm_lines = _add_tools(fm_lines, tools)
    if mcp_servers:
        fm_lines = _add_servers(fm_lines, mcp_servers)
    if effort and not adapter.effort_key:
        raise ValueError(f"tool {adapter.id!r} has no effort setting")
    out: list[str] = ["---", "name: " + profile_name(role, adapter.id, project)]
    for line in fm_lines:
        out.append(line)
        # Provider-specific fields are injected right after the CAO ``role:`` line.
        if line.startswith("role:"):
            out.append("provider: " + adapter.cao_provider)
            if native_agent:
                out.append("native_agent: " + profile_name(role, adapter.id, project))
            if model:
                out.append("model: " + json.dumps(model))  # quoted: IDs may contain dots/colons
            if effort:  # a JSON object is a YAML flow mapping, so CAO reads it as a dict
                out.append(f"{adapter.effort_key}: " + json.dumps({"effort": effort}))
            for k, v in adapter.frontmatter.items():
                out.append(f"{k}: {v}")
    out.append("---")
    result = "\n".join(out) + "\n" + body
    if adapter.notes:
        # Caveats (e.g. advisory-only limits) go at the end so the role body stays tool-agnostic.
        result = result.rstrip("\n") + "\n\n## Tool notes\n\n" + adapter.notes + "\n"
    return result
