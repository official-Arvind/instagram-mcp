"""
instagram_mcp_server — Instagram Control MCP Server.

A FastMCP + instagrapi powered server exposing 68 tools for full
Instagram account control via any MCP-compatible AI agent.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("instagram-mcp-server")
except PackageNotFoundError:
    __version__ = "1.1.0"

__author__ = "official-Arvind"
__all__ = ["__version__"]
