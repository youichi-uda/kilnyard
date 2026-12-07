"""Start MCP Pro (or official) servers as child processes and relay calls.

Each child is a stdio MCP server. The hub is its MCP *client*.

Why a dedicated task per child: the MCP SDK's ``stdio_client`` and
``ClientSession`` are async context managers built on anyio cancel scopes, which
must be entered and exited in the same task. A child is started lazily (the
first time a stage needs it) from whatever task handles that tool call, but it
must outlive that call. So every child runs inside its own long-lived task in
the pool's task group; other tasks only use the session object, which is safe
to share.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from fnmatch import fnmatch
from pathlib import Path
from typing import Any, Iterable

import anyio
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client

from .config import ServerConfig


class ChildError(Exception):
    """The child could not be started or reached."""


class ChildToolError(Exception):
    """The child's tool returned an error."""

    def __init__(self, server: str, tool: str, message: str, payload: Any = None):
        super().__init__(f"{server}.{tool}: {message}")
        self.server = server
        self.tool = tool
        self.message = message
        self.payload = payload


@dataclass
class CallResult:
    server: str
    tool: str
    data: Any = None                  # parsed JSON of the first text item (or the text)
    texts: list[str] = field(default_factory=list)
    images: list[tuple[str, bytes]] = field(default_factory=list)  # (mime, bytes)
    is_error: bool = False
    duration_ms: int = 0

    @property
    def payload(self) -> Any:
        """Unwrap common MCP Pro envelopes: Painter ``{"ok": true, "data": ...}``."""
        d = self.data
        if isinstance(d, dict) and d.get("ok") is True and "data" in d:
            return d["data"]
        return d


def error_in_payload(data: Any) -> str | None:
    """Detect error envelopes used by the MCP Pro family.

    - Painter: ``{"ok": false, "error": "..."}``
    - Blender: ``{"status": "error", "message": "..."}``
    - Godot: ``isError`` on the MCP result (handled by the caller), or
      ``{"error": ...}``
    """
    if not isinstance(data, dict):
        return None
    if data.get("ok") is False:
        return str(data.get("error") or data)
    if str(data.get("status", "")).lower() == "error":
        return str(data.get("message") or data.get("error") or data)
    if "error" in data and data.get("success") is False:
        return str(data["error"])
    return None


def parse_result(server: str, tool: str, res: types.CallToolResult) -> CallResult:
    out = CallResult(server=server, tool=tool, is_error=bool(res.isError))
    for item in res.content:
        if isinstance(item, types.TextContent):
            out.texts.append(item.text)
        elif isinstance(item, types.ImageContent):
            out.images.append((item.mimeType, base64.b64decode(item.data)))
    structured = getattr(res, "structuredContent", None)
    if structured is not None:
        # FastMCP wraps non-object returns as {"result": ...}
        if set(structured) == {"result"}:
            structured = structured["result"]
        out.data = structured
    elif out.texts:
        try:
            out.data = json.loads(out.texts[0])
        except (ValueError, TypeError):
            out.data = out.texts[0]
    if isinstance(out.data, str):
        # Blender MCP Pro returns json.dumps(...) as a str -> may be double encoded
        try:
            out.data = json.loads(out.data)
        except (ValueError, TypeError):
            pass
    return out


class Child:
    def __init__(self, cfg: ServerConfig, log_dir: Path | None = None):
        self.cfg = cfg.resolved()
        self.name = cfg.name
        self.log_dir = log_dir
        self.session: ClientSession | None = None
        self.server_info: dict[str, Any] = {}
        self.tools: dict[str, types.Tool] = {}
        self._ready = anyio.Event()
        self._stop = anyio.Event()
        self._error: BaseException | None = None
        self._closed = anyio.Event()

    @property
    def running(self) -> bool:
        return self.session is not None and not self._stop.is_set()

    def _params(self) -> StdioServerParameters:
        env = dict(os.environ)
        env.update(self.cfg.env)
        return StdioServerParameters(
            command=self.cfg.command, args=self.cfg.args, env=env, cwd=self.cfg.cwd)

    async def run(self) -> None:
        """Body of the child's own task (see module docstring)."""
        errlog = sys.stderr
        fh = None
        if self.log_dir is not None:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            fh = open(self.log_dir / f"{self.name}.stderr.log", "a", encoding="utf-8")
            errlog = fh
        try:
            async with AsyncExitStack() as stack:
                read, write = await stack.enter_async_context(
                    stdio_client(self._params(), errlog=errlog))
                session = await stack.enter_async_context(ClientSession(read, write))
                init = await session.initialize()
                self.server_info = {
                    "name": init.serverInfo.name,
                    "version": init.serverInfo.version,
                    "protocol": init.protocolVersion,
                }
                listed = await session.list_tools()
                self.tools = {t.name: t for t in listed.tools}
                self.session = session
                self._ready.set()
                await self._stop.wait()
        except BaseException as e:  # noqa: BLE001 - reported to waiters
            self._error = e
            self._ready.set()
            if not isinstance(e, (Exception,)):
                raise
        finally:
            self.session = None
            if fh is not None:
                fh.close()
            self._closed.set()

    async def wait_ready(self) -> None:
        with anyio.fail_after(self.cfg.start_timeout):
            await self._ready.wait()
        if self._error is not None:
            raise ChildError(
                f"could not start child server {self.name!r} "
                f"({self.cfg.command} {' '.join(self.cfg.args)}): {self._error!r}") from self._error

    async def refresh_tools(self) -> None:
        assert self.session is not None
        listed = await self.session.list_tools()
        self.tools = {t.name: t for t in listed.tools}

    async def call(self, tool: str, arguments: dict[str, Any] | None = None,
                   timeout: float | None = None, raise_on_error: bool = True) -> CallResult:
        if self.session is None:
            raise ChildError(f"child {self.name!r} is not running")
        t0 = time.monotonic()
        with anyio.fail_after(timeout or self.cfg.call_timeout):
            res = await self.session.call_tool(tool, arguments or {})
        out = parse_result(self.name, tool, res)
        out.duration_ms = int((time.monotonic() - t0) * 1000)
        if raise_on_error:
            if out.is_error:
                raise ChildToolError(self.name, tool, " ".join(out.texts) or "error", out.data)
            msg = error_in_payload(out.data)
            if msg:
                raise ChildToolError(self.name, tool, msg, out.data)
        return out

    def stop(self) -> None:
        self._stop.set()


class ChildPool:
    """Owns child servers for the lifetime of the hub.

    ::

        async with ChildPool(configs) as pool:
            blender = await pool.get("blender_pro")
            r = await blender.call("get_scene_info")
    """

    def __init__(self, configs: dict[str, ServerConfig], log_dir: Path | None = None):
        self.configs = configs
        self.log_dir = log_dir
        self.children: dict[str, Child] = {}
        self._tg: anyio.abc.TaskGroup | None = None
        self._lock = anyio.Lock()

    async def __aenter__(self) -> "ChildPool":
        self._tg = anyio.create_task_group()
        await self._tg.__aenter__()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        for c in self.children.values():
            c.stop()
        assert self._tg is not None
        await self._tg.__aexit__(*exc)
        self._tg = None

    async def get(self, name: str) -> Child:
        async with self._lock:
            c = self.children.get(name)
            if c is not None and c.running:
                return c
            if name not in self.configs:
                raise ChildError(f"server {name!r} is not configured")
            if self._tg is None:
                raise ChildError("ChildPool is not started (use 'async with')")
            c = Child(self.configs[name], self.log_dir)
            self.children[name] = c
            self._tg.start_soon(c.run, name=f"child:{name}")
            try:
                await c.wait_ready()
            except BaseException:
                c.stop()
                self.children.pop(name, None)
                raise
            return c

    async def stop(self, name: str) -> None:
        c = self.children.pop(name, None)
        if c is not None:
            c.stop()
            with anyio.move_on_after(10):
                await c._closed.wait()

    def status(self) -> dict[str, Any]:
        return {
            name: {"configured": True, "running": name in self.children and self.children[name].running,
                   "server_info": self.children[name].server_info if name in self.children else None}
            for name in self.configs
        }


def filter_tools(tools: Iterable[types.Tool], patterns: Iterable[str]) -> list[types.Tool]:
    pats = list(patterns)
    return [t for t in tools if any(fnmatch(t.name, p) for p in pats)]
