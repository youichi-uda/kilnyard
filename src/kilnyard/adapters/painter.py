"""Substance 3D Painter via MCP Pro for Painter (no official MCP exists).

Flow per texture version:
  begin: close_project -> create_project(fbx) -> bake_mesh_maps_async ->
         wait_for_bake_complete -> save_project_as(vN/start.spp)   [checkpoint]
  (AI paints with the relayed painter tools)
  run:   save_project_copy(vN/result.spp) [checkpoint] -> export_for_godot(vN/export)
         -> take_viewport_screenshot (fallback take_render_preview)
  revise: close_project -> open_project(result.spp of the previous version) ->
          save_project_as(vN+1/start.spp)

export_for_godot (painter-mcp-pro 1.3.2, engine_export.py) prefers the predefined
"glTF PBR Metal Roughness" preset (=> <TextureSet>_baseColor / _normal (OpenGL) /
_occlusionRoughnessMetallic, plus a .glb of the mesh), then "Unreal Engine
(Packed)" (DirectX normal), then "PBR Metallic Roughness" (separate maps). The
hub normalizes any of these (checks/textures.py).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from .base import AdapterError, CallFn, StageContext, new_tools_enabled


class PainterProAdapter:
    app = "painter"
    supported = "MCP Pro for Painter 1.4.0+ (1.3.x works the older way; mode 'default' or 'full'), Painter 11.0+"
    relay_tools = [
        "get_project_info", "list_texture_sets", "get_texture_set_info", "set_texture_set_resolution",
        "list_layers", "add_fill_layer", "add_paint_layer", "add_group", "delete_layer",
        "set_layer_*", "set_blending_mode", "add_*_mask", "add_mask_generator", "apply_smart_*",
        "set_fill_layer_material", "apply_material_preset", "search_resources", "list_resources",
        "add_content_filter", "apply_*filter", "take_viewport_screenshot", "frame_scene",
        "set_viewport_camera", "get_viewport_camera", "execute_python", "undo", "redo",
        "get_baking_status", "bake_id", "add_color_selection_effect",
    ]
    guidance = (
        "The hub created the Painter project from the approved model and baked the mesh maps. "
        "Texture it with the painter tools (smart materials, fill layers, masks). Keep one texture set. "
        "Then call stage_run('texture'). The hub exports with export_for_godot itself."
    )

    def __init__(self, name: str = "painter_pro", server: str = "painter_pro"):
        self.name = name
        self.server = server

    async def app_version(self, call: CallFn) -> str | None:
        try:
            r = await call("get_painter_version", {}, purpose="app version", trusted=True)
            p = r.payload
            return p.get("painter_version") if isinstance(p, dict) else None
        except Exception:  # noqa: BLE001
            return None

    async def _close(self, call: CallFn) -> None:
        try:
            await call("close_project", {}, purpose="close project", trusted=True)
        except Exception:  # noqa: BLE001 - nothing open is fine
            pass

    async def setup(self, call: CallFn, ctx: StageContext, fbx: Path, start_cp: Path) -> dict[str, Any]:
        res = int(ctx.params.get("resolution", ctx.options.get("resolution", 2048)))
        await self._close(call)
        r = await call("create_project", {
            "mesh_path": str(fbx), "default_resolution": res, "normal_map_format": "OpenGL",
            "wait_until_ready": True, "timeout_seconds": 180,
        }, purpose="create project from approved model", trusted=True)
        bake: Any = None
        if ctx.params.get("bake", ctx.options.get("bake", True)):
            await call("bake_mesh_maps_async", {"output_size": res}, purpose="bake mesh maps", trusted=True)
            w = await call("wait_for_bake_complete", {"timeout_seconds": int(ctx.options.get("bake_timeout", 600))},
                           purpose="wait for bake", trusted=True, timeout=float(ctx.options.get("bake_timeout", 600)) + 30)
            bake = w.payload
        start_cp.parent.mkdir(parents=True, exist_ok=True)
        await call("save_project_as", {"project_path": str(start_cp)}, purpose="checkpoint (start)", trusted=True)
        if not start_cp.exists():
            raise AdapterError(f"Painter did not write {start_cp}")
        return {"create": r.payload, "bake": bake, "resolution": res}

    async def checkpoint(self, call: CallFn, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        await call("save_project_copy", {"file_path": str(path)}, purpose="checkpoint", trusted=True)
        if not path.exists():
            raise AdapterError(f"Painter did not write {path}")

    async def restore(self, call: CallFn, src: Path, new_start: Path) -> None:
        if not src.exists():
            raise AdapterError(f"checkpoint missing: {src}")
        await self._close(call)
        await call("open_project", {"project_path": str(src)}, purpose="restore checkpoint", trusted=True)
        await call("wait_for_project_loaded", {"timeout_seconds": 120}, purpose="wait for project", trusted=True)
        new_start.parent.mkdir(parents=True, exist_ok=True)
        await call("save_project_as", {"project_path": str(new_start)}, purpose="checkpoint (start)", trusted=True)

    async def export(self, call: CallFn, ctx: StageContext) -> dict[str, Any]:
        out = ctx.version_dir / "painter_export"
        out.mkdir(parents=True, exist_ok=True)
        base = {"output_path": str(out), "version": 4, "format": "png", "bit_depth": "8"}
        attempts = []
        if new_tools_enabled(ctx.options):
            # Painter MCP Pro after 1.3.2: textures only (no glTF mesh), normal map forced to OpenGL,
            # and the response says which normal format / ORM packing it wrote.
            attempts.append(("textures_only", {**base, "textures_only": True, "normal_format": "opengl"}))
        attempts.append(("plain", base))
        data: dict[str, Any] = {}
        last: Exception | None = None
        for label, args in attempts:
            try:
                r = await call("export_for_godot", args, purpose=f"export textures ({label})", trusted=True,
                               timeout=900)
                data = r.payload if isinstance(r.payload, dict) else {}
                break
            except Exception as e:  # noqa: BLE001 - older server: retry without the new arguments
                last = e
                if label != "plain":
                    ctx.notes.append(f"export_for_godot with textures_only failed ({e}); exported the old way")
        else:
            raise AdapterError(f"export_for_godot failed: {last}")
        files = [Path(p) for paths in (data.get("outputs") or {}).values() for p in paths]
        if not files:  # older builds do not report outputs: look at the folder
            files = [p for p in out.rglob("*") if p.is_file()]
        files = [f for f in files if f.exists()]
        if not files:
            raise AdapterError(f"export_for_godot wrote no files to {out}: {data}")
        nf = data.get("normal_format")
        reported = {
            "normal_format": {"opengl": "OpenGL", "directx": "DirectX"}.get(str(nf).lower()) if nf else None,
            "packed_orm": data.get("packed_orm"),
            "mesh_written": data.get("mesh_written"),
            "mesh_files": data.get("mesh_files"),
        }
        return {"files": files, "preset": data.get("preset"), "raw": data, "reported": reported}

    async def preview(self, call: CallFn, path: Path, ctx: StageContext | None = None) -> Path | None:
        path.parent.mkdir(parents=True, exist_ok=True)
        opts = ctx.options if ctx else {}
        w, h = (list(opts.get("preview_size", [1280, 720])) + [720])[:2]
        attempts: list[tuple[str, dict[str, Any]]] = []
        if new_tools_enabled(opts):
            framed: dict[str, Any] = {"output_path": str(path), "width": int(w), "height": int(h), "fit": "crop",
                                      "frame_mesh": True, "hide_panels": True, "hide_2d_view": True}
            for k in ("frame_yaw", "frame_pitch", "frame_margin"):
                if k in opts:
                    framed[k] = opts[k]
            attempts.append(("take_viewport_screenshot", framed))
        attempts += [("take_viewport_screenshot", {"output_path": str(path)}),
                     ("take_render_preview", {"output_path": str(path), "width": int(w), "height": int(h)})]
        for i, (tool, args) in enumerate(attempts):
            try:
                r = await call(tool, args, purpose="preview image", trusted=True, timeout=300)
                p = r.payload if isinstance(r.payload, dict) else {}
                if path.exists() and sys.platform == "win32" and p.get("method") == "QScreen.grabWindow":
                    # A screen grab copies whatever covers Painter (seen 2026-12-07 with Painter
                    # minimized: another app's window). Never keep it as a review image.
                    path.unlink()
                    if ctx is not None:
                        ctx.notes.append("Painter preview discarded: it was a screen grab (Painter minimized "
                                         f"or covered?) {p.get('warnings') or ''}"[:300])
                    continue
                if path.exists():
                    if ctx is not None and p.get("upscaled"):
                        ctx.notes.append(f"Painter preview was upscaled from {p.get('cropped_size')}")
                    return path
            except Exception as e:  # noqa: BLE001 - try the next one
                if ctx is not None and i == 0 and len(attempts) == 3:
                    ctx.notes.append(f"framed Painter preview failed ({e}); used the plain screenshot")
                continue
        return None
