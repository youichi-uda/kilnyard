"""Drive Kilnyard over real stdio MCP, the way an AI client would, one step list at a time.

    python examples/real-run/drive.py --config hub.toml steps.json [--out shots/]

steps.json: [{"tool": "pipeline_start", "args": {...}}, ...]. Each result is printed;
images returned by the hub are saved to --out. Stops at the first ERROR.
Used for the first real run (Blender 5.2 + Painter + Godot 4.5.1) on 2026-12-07.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import time
from pathlib import Path

import anyio
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client


async def main(cfg: Path, steps_file: Path, out: Path | None) -> int:
    steps = json.loads(steps_file.read_text(encoding="utf-8"))
    params = StdioServerParameters(command=sys.executable, args=["-m", "kilnyard.server", "--config", str(cfg)])
    errlog = open(cfg.parent / "hub.stderr.log", "a", encoding="utf-8")
    async with stdio_client(params, errlog=errlog) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        for i, st in enumerate(steps):
            t0 = time.monotonic()
            print(f"\n=== [{i}] {st['tool']} {json.dumps(st.get('args', {}), ensure_ascii=False)[:300]}", flush=True)
            res = await s.call_tool(st["tool"], st.get("args", {}),
                                    read_timeout_seconds=__import__("datetime").timedelta(seconds=1800))
            failed = False
            for n, c in enumerate(res.content):
                if isinstance(c, types.TextContent):
                    print(c.text[:6000])
                    if c.text.startswith("ERROR"):
                        failed = True
                elif isinstance(c, types.ImageContent) and out is not None:
                    out.mkdir(parents=True, exist_ok=True)
                    p = out / f"{st.get('label', st['tool'])}_{n}.png"
                    p.write_bytes(base64.b64decode(c.data))
                    print(f"[image saved: {p}]")
            print(f"--- {time.monotonic() - t0:.1f}s", flush=True)
            if failed and not st.get("allow_error"):
                return 1
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True, type=Path)
    ap.add_argument("steps", type=Path)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    raise SystemExit(anyio.run(main, a.config.resolve(), a.steps, a.out))
