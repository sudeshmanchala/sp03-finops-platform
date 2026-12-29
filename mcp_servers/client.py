"""MCP stdio client for calling the split read-only and mutation MCP servers."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT_DIR = Path(__file__).resolve().parent.parent


async def _call_tool_async(server_module: str, tool_name: str, arguments: dict[str, Any]) -> Any:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", server_module],
        cwd=str(ROOT_DIR),
    )
    tool_error: str | None = None
    output: Any = None
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(tool_name, arguments)
            if result.isError:
                tool_error = f"MCP tool error ({tool_name}): {result.content}"
            else:
                text_parts = [c.text for c in result.content if hasattr(c, "text")]
                if not text_parts:
                    output = None
                elif len(text_parts) == 1:
                    try:
                        output = json.loads(text_parts[0])
                    except json.JSONDecodeError:
                        output = text_parts[0]
                else:
                    output = [json.loads(t) for t in text_parts]
    if tool_error:
        raise RuntimeError(tool_error)
    return output


def call_readonly_tool(tool_name: str, arguments: dict[str, Any] | None = None) -> Any:
    """Invoke a tool on the separate read-only MCP server via MCP stdio."""
    return asyncio.run(_call_tool_async("mcp_servers.readonly_mcp", tool_name, arguments or {}))


def call_mutation_tool(tool_name: str, arguments: dict[str, Any] | None = None) -> Any:
    """Invoke a tool on the separate scoped mutation MCP server via MCP stdio."""
    return asyncio.run(_call_tool_async("mcp_servers.mutation_mcp", tool_name, arguments or {}))
