"""The hub's MCP server (what the AI client sees).

Eleven tools. The child servers' tools are *not* re-exported one by one (that
would be 1,700+ tools); during a stage the AI lists them with ``hub_tools`` and
calls them through ``hub_call``, which only lets that stage's tools through and
runs scripts past the guard.

Run: ``kilnyard`` (stdio) with ``KILNYARD_CONFIG=path/to/hub.toml``.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp import types
from mcp.server.fastmcp import Context, FastMCP
from PIL import Image
from pydantic import BaseModel, Field

from . import __version__
from .children import ChildPool
from .config import HubConfig, load_config
from .naming import ENV_PREFIX, SERVER_NAME
from .pipeline import HubCore, HubError

Content = list[types.TextContent | types.ImageContent]


@dataclass
class AppState:
    core: HubCore


_CONFIG_OVERRIDE: HubConfig | None = None


@asynccontextmanager
async def lifespan(_server: FastMCP) -> AsyncIterator[AppState]:
    cfg = _CONFIG_OVERRIDE or load_config()
    async with ChildPool(cfg.servers, log_dir=cfg.log_dir or (cfg.workspace / "_logs")) as pool:
        yield AppState(core=HubCore(cfg, pool))


INSTRUCTIONS = (
    "Asset pipeline hub: brief -> Blender model -> Painter textures -> Godot import, one stage at a time. "
    "Each stage stops for the human: show stage_review to the human and wait. Call stage_approve only when "
    "the human said OK; when they ask for changes call stage_revise with their words. Never approve on "
    "your own. During a stage, use hub_tools/hub_call for the app's tools; scripts are checked by the "
    "hub's rules. Files go only to the hub's work folders."
)

mcp = FastMCP(SERVER_NAME, instructions=INSTRUCTIONS, lifespan=lifespan)


def _core(ctx: Context) -> HubCore:
    return ctx.request_context.lifespan_context.core


def _text(obj: Any) -> types.TextContent:
    return types.TextContent(type="text", text=json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def _image(path: str | Path, max_side: int = 1024) -> types.ImageContent | None:
    p = Path(path)
    if not p.exists():
        return None
    with Image.open(p) as im:
        im = im.convert("RGB")
        im.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        im.save(buf, "PNG")
    return types.ImageContent(type="image", data=base64.b64encode(buf.getvalue()).decode(), mimeType="image/png")


def _err(e: Exception) -> Content:
    return [types.TextContent(type="text", text=f"ERROR: {e}")]


@mcp.tool()
def pipeline_start(brief: str, ctx: Context, target_engine: str = "godot", asset_id: str | None = None) -> Content:
    """Start a new asset from a text brief (e.g. "old wooden treasure chest with iron bands").
    Creates the work folder and manifest.json. v0.1: target_engine='godot'. asset_id: lowercase
    letters/digits/-/_ (derived from the brief when omitted)."""
    try:
        return [_text(_core(ctx).pipeline_start(brief, target_engine, asset_id))]
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def pipeline_status(ctx: Context, asset_id: str | None = None) -> Content:
    """Status of one asset (stages, versions, check results, next step), or of all assets and child
    servers when asset_id is omitted."""
    try:
        return [_text(_core(ctx).status(asset_id))]
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
async def stage_begin(asset_id: str, stage: str, ctx: Context) -> Content:
    """Begin a stage: 'model' (Blender), 'texture' (Painter), 'engine' (Godot). The previous stage
    must be approved. The hub saves a checkpoint first (model: .blend copy; texture: creates the
    Painter project from the approved FBX and bakes; engine: backs up the Godot folder). Returns
    guidance and the human's notes."""
    try:
        return [_text(await _core(ctx).stage_begin(asset_id, stage))]
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
async def stage_run(asset_id: str, stage: str, ctx: Context, params: dict[str, Any] | None = None) -> Content:
    """Finish the current stage version: the hub exports files, takes review images, saves a
    checkpoint and runs the checks, then the stage waits for review.
    model: params={'object': '<mesh object name>'}. texture/engine: no params needed."""
    try:
        return [_text(await _core(ctx).stage_run(asset_id, stage, params or {}))]
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def stage_review(asset_id: str, stage: str, ctx: Context) -> Content:
    """Review images and check results of the current version (and the version before it after a
    revision, for comparison). Show these to the human and ask for OK or changes."""
    try:
        r = _core(ctx).stage_review(asset_id, stage)
    except Exception as e:  # noqa: BLE001
        return _err(e)
    out: Content = [_text(r)]
    for p in r["previous_images"][:1]:
        img = _image(p, 768)
        if img:
            out += [types.TextContent(type="text", text=f"previous version v{r['previous_version']}:"), img]
    for p in r["images"][:2]:
        img = _image(p)
        if img:
            out += [types.TextContent(type="text", text=f"current version v{r['version']}:"), img]
    return out


class Approval(BaseModel):
    approve: bool = Field(description="Approve this stage and move on?")
    comment: str = Field(default="", description="Optional comment for the record")


async def _ask_human(ctx: Context, asset_id: str, stage: str) -> tuple[bool | None, str]:
    """Ask the human directly via MCP elicitation when the client supports it.
    Returns (None, '') when it does not."""
    try:
        caps = types.ClientCapabilities(elicitation=types.ElicitationCapability())
        if not ctx.session.check_client_capability(caps):
            return None, ""
        res = await ctx.elicit(f"Approve stage '{stage}' of '{asset_id}'?", Approval)
    except Exception:  # noqa: BLE001 - client without elicitation
        return None, ""
    if res.action == "accept" and res.data is not None:
        return bool(res.data.approve), res.data.comment
    return False, ""


@mcp.tool()
async def stage_approve(asset_id: str, stage: str, ctx: Context, comment: str = "") -> Content:
    """Approve the stage after the HUMAN said OK (never on your own judgement). If the client
    supports MCP elicitation the hub asks the human itself. Outputs are re-hashed first; a file
    changed since the run blocks approval."""
    try:
        ok, human_comment = await _ask_human(ctx, asset_id, stage)
        if ok is False:
            return [_text({"approved": False, "message": "the human did not approve; ask what to change and call stage_revise"})]
        by = "human (elicitation)" if ok else "human (via AI client)"
        return [_text(_core(ctx).stage_approve(asset_id, stage, human_comment or comment, by=by))]
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
async def stage_revise(asset_id: str, stage: str, note: str, ctx: Context, restore: str = "result") -> Content:
    """Send a stage back with the human's request (e.g. "make the lid rounder"). Keeps the current
    version, restores a checkpoint and starts a new version. restore='result' continues from the last
    version's result; 'start' goes back to before it. Later stages become stale."""
    try:
        return [_text(await _core(ctx).stage_revise(asset_id, stage, note, restore))]
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def asset_manifest(asset_id: str, ctx: Context, include_log: bool = False) -> Content:
    """The asset's manifest.json: per stage and version the adapter/server/app versions, input and
    output files with sha256, checkpoints, checks, notes and approvals (and the call log if asked)."""
    try:
        m = _core(ctx).manifest(asset_id)
        data = dict(m.data)
        if not include_log:
            data["log"] = f"{len(m.data['log'])} entries (include_log=true to see them)"
        data["verify"] = m.verify() or "all recorded files match their sha256"
        return [_text(data)]
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
def review_sheet(asset_id: str, ctx: Context) -> Content:
    """Build the review sheet: all stage images and versions on one PNG (30-review/sheet.png)."""
    try:
        p = _core(ctx).build_review_sheet(asset_id)
        img = _image(p, 1600)
        return [_text({"sheet": str(p)})] + ([img] if img else [])
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
async def hub_tools(asset_id: str, stage: str, ctx: Context) -> Content:
    """List the app tools (name, description, input schema) that hub_call relays during this stage."""
    try:
        return [_text(await _core(ctx).relay_tools(asset_id, stage))]
    except Exception as e:  # noqa: BLE001
        return _err(e)


@mcp.tool()
async def hub_call(asset_id: str, stage: str, tool: str, ctx: Context,
                   arguments: dict[str, Any] | None = None) -> Content:
    """Call an app tool of the running stage (see hub_tools). Script tools (execute_python,
    execute_blender_code, execute_editor_script) are checked by the hub's static rules first; this is
    an accident guard, not a sandbox. Every call is logged in the manifest."""
    try:
        r = await _core(ctx).relay_call(asset_id, stage, tool, arguments or {})
    except Exception as e:  # noqa: BLE001
        return _err(e)
    out: Content = [types.TextContent(type="text", text=t) for t in r.texts] or [_text(r.data)]
    for mime, data in r.images[:2]:
        out.append(types.ImageContent(type="image", data=base64.b64encode(data).decode(), mimeType=mime))
    return out


def main(argv: list[str] | None = None) -> None:
    global _CONFIG_OVERRIDE
    ap = argparse.ArgumentParser(prog=SERVER_NAME, description=__doc__.splitlines()[0])
    ap.add_argument("--config", help=f"hub.toml (default: ${ENV_PREFIX}_CONFIG or ./hub.toml)")
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args(argv)
    try:
        _CONFIG_OVERRIDE = load_config(args.config) if args.config else None
        if _CONFIG_OVERRIDE is None:
            load_config()  # fail fast with a clear message
    except Exception as e:  # noqa: BLE001
        print(f"{SERVER_NAME}: {e}", file=sys.stderr)
        raise SystemExit(2)
    mcp.run()


if __name__ == "__main__":
    main()
