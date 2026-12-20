"""The extra MCP servers a role may be given, beyond CAO's own."""

import re
from dataclasses import dataclass

# An MCP server name: becomes the "@name" allowedTools entry and the "mcp__name__tool" prefix.
SERVER_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
# CAO's own server is declared by every role file; an extra server may not shadow it.
RESERVED_SERVERS = ("cao-mcp-server",)
# A program name or path. No spaces or shell syntax, and no leading "-" (it would read as a flag).
_COMMAND_RE = re.compile(r"^[A-Za-z0-9_./+@~-]+$")
_URL_RE = re.compile(r"^https?://[^\s\"']+$")
# A server in the human's own Claude Code, as `claude mcp list` names it, and optionally one tool.
CLAUDE_SERVER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._:-]{0,99}(/[A-Za-z0-9_-]{1,100})?$")


def claude_tool(entry: str) -> str:
    """Return Claude Code's name for a ``claude_servers`` entry.

    ``claude.ai Google Drive/search_files`` is ``mcp__claude_ai_Google_Drive__search_files``.
    Without a tool, the name stands for the whole server.
    """
    name, _, tool = entry.partition("/")
    slug = re.sub(r"[^A-Za-z0-9_-]", "_", name)
    if name.startswith("claude.ai "):  # Claude Code tidies the names of account connectors
        slug = re.sub(r"_+", "_", slug).strip("_")
    return f"mcp__{slug}__{tool}" if tool else f"mcp__{slug}"


@dataclass(frozen=True)
class StdioServer:
    """An MCP server CAO starts as a local process.

    Attributes:
        command: Program name or path, e.g. ``npx``.
        args: Arguments passed to it.
    """

    command: str
    args: tuple[str, ...] = ()


@dataclass(frozen=True)
class HttpServer:
    """An MCP server reached over HTTP(S).

    Attributes:
        url: The server's ``http://`` or ``https://`` address.
    """

    url: str


McpServer = StdioServer | HttpServer
