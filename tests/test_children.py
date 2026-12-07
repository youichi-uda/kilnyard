import sys
from pathlib import Path

import anyio
import pytest

from kilnyard.children import ChildError, ChildPool, ChildToolError, error_in_payload
from kilnyard.config import ServerConfig

HERE = Path(__file__).parent
ECHO = ServerConfig("echo", sys.executable, [str(HERE / "mock_servers" / "echo_server.py")],
                    start_timeout=30, call_timeout=30)


def run(coro):
    return anyio.run(coro)


def test_start_call_and_errors(tmp_path):
    async def main():
        async with ChildPool({"echo": ECHO}, log_dir=tmp_path) as pool:
            c = await pool.get("echo")
            assert c.server_info["name"] == "echo-mock"
            assert {"echo", "painter_style", "image"} <= set(c.tools)
            r = await c.call("echo", {"text": "hi"})
            assert r.data == {"echo": "hi"}
            r = await c.call("painter_style")
            assert r.payload == {"x": 1}
            with pytest.raises(ChildToolError, match="nope"):
                await c.call("painter_style", {"fail": True})
            with pytest.raises(ChildToolError, match="Objects not found"):
                await c.call("blender_style_error")
            with pytest.raises(ChildToolError):
                await c.call("raises")
            r = await c.call("raises", raise_on_error=False)
            assert r.is_error
            r = await c.call("image")
            assert r.images and r.images[0][1].startswith(b"\x89PNG")
            # same child is reused
            assert await pool.get("echo") is c
            await pool.stop("echo")
            c2 = await pool.get("echo")
            assert c2 is not c
            # called from a different task than the one that started it
            async with anyio.create_task_group() as tg:
                results = []

                async def one(i):
                    results.append((await c2.call("echo", {"text": str(i)})).data["echo"])

                for i in range(5):
                    tg.start_soon(one, i)
            assert sorted(results) == ["0", "1", "2", "3", "4"]
    run(main)


def test_bad_command():
    bad = ServerConfig("bad", "definitely-not-a-real-command-xyz", [], start_timeout=10)

    async def main():
        async with ChildPool({"bad": bad}) as pool:
            with pytest.raises(ChildError):
                await pool.get("bad")
    run(main)


def test_unconfigured():
    async def main():
        async with ChildPool({}) as pool:
            with pytest.raises(ChildError, match="not configured"):
                await pool.get("nope")
    run(main)


def test_error_in_payload():
    assert error_in_payload({"ok": False, "error": "x"}) == "x"
    assert error_in_payload({"status": "error", "message": "m"}) == "m"
    assert error_in_payload({"status": "success"}) is None
    assert error_in_payload("text") is None
