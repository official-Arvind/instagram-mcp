"""
Entry point for running the Instagram Control MCP server.
Usage:
    instagram-mcp
    python -m instagram_mcp_server
"""

import argparse

from instagram_mcp_server import __version__


def main(argv: list[str] | None = None) -> None:
    """Parse CLI flags, restore any saved session, and run the MCP server."""
    parser = argparse.ArgumentParser(
        prog="instagram-mcp",
        description="Instagram Control MCP Server (68 tools via FastMCP + instagrapi).",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.parse_args(argv)

    from instagram_mcp_server.mcp_server import ig, mcp

    ig.ensure_initialized()
    mcp.run()


if __name__ == "__main__":
    main()
