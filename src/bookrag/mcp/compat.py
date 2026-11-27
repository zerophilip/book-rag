"""MCP 伺服器兼容層。

`mcp` 套件 2.x 將 `FastMCP` 改名做 `MCPServer`（`mcp.server.mcpserver`）。
呢個模組令兩邊都跑得，唔需要釘死版本。

  - mcp 1.x → `mcp.server.fastmcp.FastMCP`
  - mcp 2.x → `mcp.server.mcpserver.MCPServer`
"""
from __future__ import annotations

from typing import Any

API: str
_Server: Any

try:                                    # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server  # type: ignore
    API = "fastmcp"
except Exception:                       # mcp 2.x（import 時會 raise ModuleNotFoundError）
    from mcp.server.mcpserver import MCPServer as _Server  # type: ignore
    API = "mcpserver"


def create_server(name: str, instructions: str | None = None):
    """建立一個 stdio MCP server（兩個版本嘅 constructor 都食 name/instructions）。"""
    if instructions:
        return _Server(name, instructions=instructions)
    return _Server(name)


def tool_names(server) -> list[str]:
    """拎已註冊嘅工具名（測試用）。"""
    manager = getattr(server, "_tool_manager", None)
    if manager is not None and hasattr(manager, "_tools"):
        return sorted(manager._tools.keys())
    return []


__all__ = ["API", "create_server", "tool_names"]
