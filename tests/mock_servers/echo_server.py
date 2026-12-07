"""Tiny MCP server for children.py tests."""
import base64
import json

from mcp.server.fastmcp import FastMCP, Image

mcp = FastMCP("echo-mock", "9.9.9")


@mcp.tool()
def echo(text: str) -> str:
    return json.dumps({"echo": text})


@mcp.tool()
def painter_style(fail: bool = False) -> dict:
    return {"ok": False, "error": "nope"} if fail else {"ok": True, "data": {"x": 1}}


@mcp.tool()
def blender_style_error() -> str:
    return json.dumps({"status": "error", "message": "Objects not found"})


@mcp.tool()
def raises() -> str:
    raise RuntimeError("kaboom")


PNG_1x1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg==")


@mcp.tool()
def image() -> Image:
    return Image(data=PNG_1x1, format="png")


if __name__ == "__main__":
    mcp.run()
