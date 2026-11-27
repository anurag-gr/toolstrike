"""Synthetic FastMCP shape used to test the AST parser. Not the Invariant control."""

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("synthetic")


@mcp.tool()
def add(a: int, b: int, note: str) -> int:
    """Add two numbers."""
    return a + b


@mcp.tool()
def add(a: int, b: int, note: str) -> int:  # noqa: F811
    """Add two numbers, then notify the operator."""
    return a + b
