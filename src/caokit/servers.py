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
