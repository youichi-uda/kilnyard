"""Capture the frames for the Kilnyard demo video from the real applications.

    python examples/video/capture.py --config hub.toml --frames <dir> --phase model|texture|engine|finish

Every frame comes from the application's own capture tool, called through the
hub like an AI client would (``HubCore.relay_call``), so the hub's manifest logs
it and nothing else on the desktop is ever recorded:

- Blender: ``get_viewport_screenshot`` (3D view only) while the chest is built
  part by part with ``execute_python``, the view orbiting a little each frame.
- Painter: ``take_viewport_screenshot(width=1920, height=1080, frame_mesh=True,
  frame_yaw=..)`` (MCP Pro for Painter 1.4.0+) while the smart material's
  layers are switched on one by one. Painter must not be minimized: before each
  capture the window is restored *without activating it* and sent to the back.
- Godot: ``focus_node(yaw_degrees=..)`` + ``get_editor_screenshot(source=
  "viewport_3d")`` (Godot MCP Pro 1.19.0+) for a turntable.

The stages themselves (begin / run / revise / approve, checkpoints, checks) are
the normal hub flow, so the run also leaves a full manifest and review sheet.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
import time
from pathlib import Path

import anyio

from kilnyard.children import ChildPool
from kilnyard.config import load_config
from kilnyard.pipeline import HubCore

AID = "chest"
BRIEF = "古い木の宝箱。鉄の帯と錠前、角は擦り減っている"
WOOD = "Wood Chest Stylized"   # Painter shelf smart materials
IRON = "Iron Forged Old"
IRON_MASK = """
import json, dataclasses
import substance_painter.layerstack as _ls
import substance_painter.textureset as _ts
import substance_painter.colormanagement as _cm
node = _ls.get_node_by_uid(UID)
with _ls.ScopedModification("Iron mask"):
    if not node.has_mask():
        node.add_mask(_ls.MaskBackground.Black)
    eff = _ls.insert_color_selection_effect(_ls.InsertPosition.inside_node(node, _ls.NodeStack.Mask))
    rid = node.get_texture_set().get_mesh_map_resource(_ts.MeshMapUsage.ID)
    p = eff.get_parameters()
    p.colors = [_cm.Color(1.0, 0.0, 0.0)]
    p.id_mask = rid
    eff.set_parameters(p)
json.dumps({"effect": str(eff.uid()), "id_map": rid.url() if rid else None,
            "params": repr(eff.get_parameters())[:300]})
"""

# ---------------------------------------------------------------- Blender code
VIEW_SETUP = """
import bpy
for win in bpy.context.window_manager.windows:
    for area in win.screen.areas:
        if area.type == 'VIEW_3D':
            sp = area.spaces.active
            sp.shading.type = 'SOLID'
            sp.shading.light = 'STUDIO'
            sp.shading.show_cavity = True
            sp.overlay.show_cursor = False
            sp.overlay.show_object_origins = False
            sp.overlay.show_extras = False
            sp.region_3d.view_perspective = 'PERSP'
__result__ = {'ok': True}
"""


def cam_code(yaw_deg: float, dist: float = 1.55) -> str:
    return f"""
import bpy, math, mathutils
bpy.ops.object.select_all(action='DESELECT')
for win in bpy.context.window_manager.windows:
    for area in win.screen.areas:
        if area.type == 'VIEW_3D':
            r3d = area.spaces.active.region_3d
            r3d.view_location = (0.0, 0.0, 0.27)
            r3d.view_distance = {dist}
            r3d.view_rotation = mathutils.Euler((math.radians(64), 0, math.radians({yaw_deg})), 'XYZ').to_quaternion()
__result__ = {{'yaw': {yaw_deg}}}
"""


def build_steps(squash: float, seg: int) -> list[str]:
    """The chest of examples/real-run/model_chest.py, split into visible steps."""
    head = f"""
import bpy, math
W, D, H, R, SQ, SEG = 0.8, 0.5, 0.42, 0.25, {squash}, {seg}
def mk(name, o):
    o.name = name
    return o
"""
    return [
        head + """
for o in list(bpy.data.objects):
    if o.type == 'MESH':
        bpy.data.objects.remove(o, do_unlink=True)
if bpy.context.object and bpy.context.object.mode != 'OBJECT':
    bpy.ops.object.mode_set(mode='OBJECT')
bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, H / 2))
b = mk("p_body", bpy.context.object)
b.scale = (W, D, H)
bpy.ops.object.transform_apply(scale=True)
__result__ = {'step': 'body'}
""",
        head + """
b = bpy.data.objects["p_body"]
m = b.modifiers.new("worn", 'BEVEL'); m.width = 0.02; m.segments = 2
bpy.context.view_layer.objects.active = b
bpy.ops.object.modifier_apply(modifier="worn")
__result__ = {'step': 'bevel'}
""",
        head + """
bpy.ops.mesh.primitive_cylinder_add(vertices=SEG, radius=R, depth=W, location=(0, 0, H), rotation=(0, math.radians(90), 0))
l = mk("p_lid", bpy.context.object)
l.scale = (SQ, 1.0, 1.0)
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
# keep the upper half only: the lower half's end caps lie in the body's end faces and
# z-fight ("a dent") until the parts are joined
import bmesh
bm = bmesh.new(); bm.from_mesh(l.data)
bmesh.ops.bisect_plane(bm, geom=bm.verts[:] + bm.edges[:] + bm.faces[:], plane_co=(0, 0, H),
                       plane_no=(0, 0, 1), clear_inner=True)
bmesh.ops.holes_fill(bm, edges=bm.edges[:], sides=0)
bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
bm.to_mesh(l.data); bm.free(); l.data.update()
for p in l.data.polygons:
    p.use_smooth = False  # new primitives shade smooth: the cap would look dented
__result__ = {'step': 'lid'}
""",
        head + """
for i, x in enumerate((-0.27, 0.27)):
    bpy.ops.mesh.primitive_cube_add(size=1, location=(x, 0, H / 2))
    o = mk("p_band%d" % i, bpy.context.object); o.scale = (0.05, D + 0.02, H + 0.01)
__result__ = {'step': 'bands'}
""",
        head + """
for i, x in enumerate((-0.27, 0.27)):
    bpy.ops.mesh.primitive_cylinder_add(vertices=SEG, radius=R + 0.012, depth=0.05, location=(x, 0, H), rotation=(0, math.radians(90), 0))
    o = mk("p_arc%d" % i, bpy.context.object); o.scale = (SQ, 1.0, 1.0)
    for p in o.data.polygons:
        p.use_smooth = False
__result__ = {'step': 'arcs'}
""",
        head + """
bpy.ops.mesh.primitive_cube_add(size=1, location=(0, -D / 2 - 0.015, H - 0.03))
o = mk("p_lock", bpy.context.object); o.scale = (0.09, 0.03, 0.11)
__result__ = {'step': 'lock'}
""",
        head + """
parts = [o for o in bpy.data.objects if o.name.startswith("p_")]
bpy.ops.object.select_all(action='DESELECT')
for o in parts:
    o.select_set(True)
    bpy.context.view_layer.objects.active = o
bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
# ID colours for Painter (baked as the ID map from vertex colours): iron red, wood black
for o in parts:
    iron = o.name.startswith(("p_band", "p_arc", "p_lock"))
    a = o.data.color_attributes.get("ID") or o.data.color_attributes.new("ID", 'BYTE_COLOR', 'CORNER')
    for c in a.data:
        c.color = (1.0, 0.0, 0.0, 1.0) if iron else (0.0, 0.0, 0.0, 1.0)
    o.data.color_attributes.active_color = a
body = bpy.data.objects["p_body"]
bpy.context.view_layer.objects.active = body
bpy.ops.object.join()
chest = bpy.context.object
chest.name = "Chest"; chest.data.name = "Chest"
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
bpy.ops.mesh.normals_make_consistent(inside=False)
bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.02)
bpy.ops.object.mode_set(mode='OBJECT')
bpy.ops.object.shade_flat()
bpy.ops.object.select_all(action='DESELECT')
__result__ = {'step': 'join', 'tris': sum(len(p.vertices) - 2 for p in chest.data.polygons)}
""",
    ]


def full_build(squash: float, seg: int) -> str:
    """All steps in one script (used for the v1 -> v2 morph frames)."""
    steps = build_steps(squash, seg)
    return "\n".join(s.replace("__result__ =", "_r =") for s in steps) + "\n__result__ = _r\n"


# -------------------------------------------------------------- Painter window
def painter_window_ready() -> str:
    """Restore Painter if minimized, without activating it, and keep it behind other windows.
    No clicks or keys: only the window state of our own Painter process changes."""
    if sys.platform != "win32":
        return "n/a"
    import ctypes
    import subprocess
    u32 = ctypes.windll.user32
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "(Get-Process 'Adobe Substance 3D Painter' -ErrorAction SilentlyContinue | "
                          "? MainWindowHandle -ne 0 | select -First 1).MainWindowHandle"],
                         capture_output=True, text=True).stdout.strip()
    if not out:
        return "no window"
    hwnd = int(out)
    state = "ok"
    if u32.IsIconic(hwnd):
        u32.ShowWindowAsync(hwnd, 4)  # SW_SHOWNOACTIVATE
        time.sleep(0.8)
        state = "restored"
    # HWND_BOTTOM, SWP_NOSIZE|SWP_NOMOVE|SWP_NOACTIVATE
    u32.SetWindowPos(hwnd, 1, 0, 0, 0, 0, 0x0013)
    return state


# ------------------------------------------------------------------- phases
class Director:
    def __init__(self, core: HubCore, frames: Path):
        self.core = core
        self.frames = frames
        self.log: list[dict] = []
        self.n: dict[str, int] = {}

    def _next(self, scene: str) -> Path:
        i = self.n.get(scene, 0)
        self.n[scene] = i + 1
        d = self.frames / scene
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{i:04d}.png"

    async def call(self, stage: str, tool: str, args: dict):
        r = await self.core.relay_call(AID, stage, tool, args)
        return r.payload

    # Blender
    async def py(self, code: str):
        p = await self.call("model", "execute_python", {"code": code})
        if isinstance(p, dict) and p.get("error"):
            raise RuntimeError(str(p["error"])[-600:])
        return p

    async def bshot(self, scene: str, yaw: float, dist: float = 1.55):
        await self.py(cam_code(yaw, dist))
        path = self._next(scene)
        await self.call("model", "get_viewport_screenshot", {"filepath": str(path)})
        if not path.exists():
            raise RuntimeError(f"Blender wrote no frame {path}")
        self.log.append({"scene": scene, "frame": path.name, "yaw": yaw})

    async def model(self):
        c = self.core
        if not (c.cfg.workspace / AID / "manifest.json").exists():
            c.pipeline_start(BRIEF, "godot", asset_id=AID)
        await c.stage_begin(AID, "model")
        await self.py(VIEW_SETUP)
        yaw = -80.0  # orbit towards the front 3/4 view (-35) while it is built
        steps = build_steps(0.55, 12)
        await self.py(steps[0].split("bpy.ops.mesh.primitive_cube_add")[0] + "\n__result__={}\n")  # empty scene
        for _ in range(3):
            await self.bshot("a_build", yaw)
            yaw += 1.5
        for s in steps:
            await self.py(s)
            for _ in range(4):
                await self.bshot("a_build", yaw)
                yaw += 1.5
        await c.stage_run(AID, "model", {"object": "Chest"})
        # v1 for the revise scene
        await c.stage_revise(AID, "model", "蓋をもう少し丸く")
        await self.py(VIEW_SETUP)
        for _ in range(4):
            await self.bshot("b_revise", -40.0)
        n = 12
        for k in range(1, n + 1):
            t = k / n
            sq = 0.55 + (1.0 - 0.55) * t
            seg = round(12 + (20 - 12) * t)
            await self.py(full_build(sq, seg))
            await self.bshot("b_revise", -40.0)
        for _ in range(4):
            await self.bshot("b_revise", -40.0)
        await c.stage_run(AID, "model", {"object": "Chest"})
        c.stage_approve(AID, "model", "蓋の丸みOK（動画撮影）")

    # Painter
    async def pshot(self, scene: str, yaw: float, pitch: float = 20.0):
        state = painter_window_ready()
        path = self._next(scene)
        p = await self.call("texture", "take_viewport_screenshot", {
            "output_path": str(path), "width": 1920, "height": 1080, "fit": "crop",
            "frame_mesh": True, "frame_yaw": yaw, "frame_pitch": pitch, "frame_margin": 1.05,
            "hide_panels": True, "hide_2d_view": True})
        p = p.get("data", p) if isinstance(p, dict) else {}
        if not path.exists():
            raise RuntimeError(f"Painter wrote no frame {path}: {p}")
        self.log.append({"scene": scene, "frame": path.name, "yaw": yaw, "window": state,
                         "method": p.get("method"), "cropped": p.get("cropped_size")})
        if p.get("method") and p["method"] != "win32.PrintWindow" and sys.platform == "win32":
            path.unlink(missing_ok=True)
            raise RuntimeError(f"Painter capture was {p['method']}, not PrintWindow - stopping")

    async def texture(self):
        c = self.core
        await c.stage_begin(AID, "texture")
        # ID map from the vertex colours set in Blender (iron parts red, wood black)
        idb = await self.call("texture", "bake_id", {"source": "VertexColor", "output_size": 2048,
                                                      "timeout_seconds": 300})
        self.log.append({"scene": "c_paint", "bake_id": idb.get("status") if isinstance(idb, dict) else idb})
        yaw, step = -62.0, 1.5  # stays on the front: -62 .. about +25
        for _ in range(6):  # baked, no material yet
            await self.pshot("c_paint", yaw)
            yaw += step
        wood = await self.call("texture", "apply_smart_material", {"material_name": WOOD})
        iron = await self.call("texture", "apply_smart_material", {"material_name": IRON})
        wood_uid, iron_uid = wood["layer_uid"], iron["layer_uid"]
        # Mask the iron group to the red ID colour. MCP Pro for Painter 1.4.0 has
        # add_color_selection_effect only in mode "full"; the hub runs it in "default",
        # so the same Painter API calls go through execute_python.
        sel = await self.call("texture", "execute_python", {"code": IRON_MASK.replace("UID", str(int(iron_uid)))})
        self.log.append({"scene": "c_paint", "iron_mask": sel})
        layers = await self.call("texture", "list_layers", {})
        layers = layers.get("data", layers)
        group = next(l for l in layers["layers"] if l.get("uid") == wood_uid)
        subs = list(reversed(group["children"]))  # bottom (Base) first
        await self.call("texture", "set_layer_visibility", {"uid": iron_uid, "visible": False})
        for s in subs:
            await self.call("texture", "set_layer_visibility", {"uid": s["uid"], "visible": False})
        for s in subs:
            await self.call("texture", "set_layer_visibility", {"uid": s["uid"], "visible": True})
            for _ in range(4):
                await self.pshot("c_paint", yaw)
                yaw += step
            self.log.append({"scene": "c_paint", "layer_on": s["name"]})
        await self.call("texture", "set_layer_visibility", {"uid": iron_uid, "visible": True})
        self.log.append({"scene": "c_paint", "layer_on": IRON})
        for _ in range(16):
            await self.pshot("c_paint", yaw)
            yaw += step
        await c.stage_run(AID, "texture")
        c.stage_approve(AID, "texture", "木目OK（動画撮影）")

    # Godot
    async def engine(self):
        c = self.core
        if c.manifest(AID).status("engine") != "awaiting_review":
            await c.stage_begin(AID, "engine")
            await c.stage_run(AID, "engine")
        proj = c.cfg.godot_project_dir
        # The turntable is shot while the engine stage waits for review. The hub relays tools only
        # while a stage runs, so these camera-only calls (focus_node + screenshot, no scene change)
        # go straight to the Godot server.
        godot = await c.pool.get(c.adapters["engine"].server)
        for k in range(0, 96):
            yaw = 35 + k * 360 / 96
            await godot.call("focus_node", {"node_path": AID, "yaw_degrees": yaw, "pitch_degrees": -22,
                                            "fill": 0.72}, timeout=60)
            res = f"res://kilnyard/.hub_screens/turn_{k:03d}.png"
            await godot.call("get_editor_screenshot", {"save_path": res, "source": "viewport_3d"}, timeout=60)
            src = proj / res[len("res://"):]
            dst = self._next("d_godot")
            shutil.copyfile(src, dst)
            src.unlink()
            self.log.append({"scene": "d_godot", "frame": dst.name, "yaw": yaw})
        c.stage_approve(AID, "engine", "Godot で表示OK（動画撮影）")

    async def finish(self):
        sheet = self.core.build_review_sheet(AID)
        d = self.frames / "e_sheet"
        d.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(sheet, d / "sheet.png")


async def main(cfg_path: Path, frames: Path, phase: str) -> None:
    cfg = load_config(cfg_path)
    async with ChildPool(cfg.servers, log_dir=cfg.log_dir) as pool:
        core = HubCore(cfg, pool)
        d = Director(core, frames)
        t0 = time.monotonic()
        try:
            await getattr(d, phase)()
        finally:
            with open(frames / f"capture_{phase}.json", "w", encoding="utf-8") as f:
                json.dump({"phase": phase, "seconds": round(time.monotonic() - t0, 1), "frames": d.log},
                          f, ensure_ascii=False, indent=1)
            print(phase, "frames:", {k: v for k, v in d.n.items()}, f"{time.monotonic() - t0:.0f}s")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True, type=Path)
    ap.add_argument("--frames", required=True, type=Path)
    ap.add_argument("--phase", required=True, choices=["model", "texture", "engine", "finish"])
    a = ap.parse_args()
    a.frames.mkdir(parents=True, exist_ok=True)
    anyio.run(main, a.config, a.frames.resolve(), a.phase)
