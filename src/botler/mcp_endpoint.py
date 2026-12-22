"""Expose Botler as a native MCP SDK 2.x Streamable HTTP server at /mcp."""

from __future__ import annotations

import json

from agent_framework_hosting_mcp import mcp_from_run, mcp_to_run
from mcp import types
from mcp.server.mcpserver import MCPServer

from .agent_runtime import BotlerRuntime


def create_mcp_server(runtime: BotlerRuntime) -> MCPServer:
    """Create a stateless Streamable HTTP MCPServer backed by BotlerRuntime."""
    server = MCPServer(
        name="Botler",
        instructions=(
            "Botler — General-purpose AI agent backed by multi-provider LLMs, persistent memory, "
            "and all configured downstream MCP servers."
        ),
    )

    @server.tool(
        name="ask_botler",
        description=(
            "Ask Botler (Microsoft Agent Framework + multi-provider LLMs) to reason or act across "
            "all connected MCP servers and stored memory."
        ),
        structured_output=False,
    )
    async def ask_botler(
        task: str,
        session_id: str | None = None,
    ) -> types.CallToolResult:
        """Run Botler and convert its Agent Framework response into MCP ContentBlocks."""
        run_input = mcp_to_run({"task": task}, argument_name="task")
        messages = run_input["messages"]
        options = run_input.get("options")

        if session_id:
            entry = runtime._get_or_create_session(session_id)  # noqa: SLF001
            assert entry is not None
            async with entry.lock:
                result = await runtime.agent.run(messages, session=entry.session, options=options)
        else:
            result = await runtime.agent.run(messages, options=options)

        return types.CallToolResult(content=mcp_from_run(result))

    @server.tool(
        name="list_botler_mcp_servers",
        description="List all downstream MCP servers configured on Botler and their live status.",
        structured_output=False,
    )
    async def list_botler_mcp_servers() -> types.CallToolResult:
        payload = json.dumps(runtime.status_dict(), indent=2)
        return types.CallToolResult(content=[types.TextContent(type="text", text=payload)])

    @server.tool(
        name="search_botler_memory",
        description="Search Botler's persistent Memory Vault for stored facts, preferences, and notes.",
        structured_output=False,
    )
    async def search_botler_memory(query: str = "", limit: int = 10) -> types.CallToolResult:
        items = runtime.db.list_memories(query=query, limit=max(1, min(50, limit)), include_all=True)
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=json.dumps(items, indent=2))]
        )

    return server
