"""Blender adapters: Blender MCP Pro and the official Blender Lab MCP.

Both run hub-written Python for checkpoints and exports, so the two share the
code generation. They differ in the tool used and how a value comes back:

- MCP Pro: ``execute_python(code)``; set ``__result__``. Has
  ``get_viewport_screenshot(filepath)`` and ``export_object``. Tools are lazily
  registered by category, so the hub starts it with
  ``BLENDER_MCP_PRO_EAGER=1`` (see examples/hub.example.toml).
- Official (projects.blender.org/lab/blender_mcp, Blender 5.1+):
  ``execute_blender_code(code)``; assign a JSON-serialisable dict to
  ``result``. No export tool; the hub exports with bpy in code. Its own docs say
  it runs AI code with no guards - the hub's guard sits in front of it.
  **Not tested against a running Blender Lab MCP yet** (tool name/return shape
  taken from its repository on 2026-12-07).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .base import AdapterError, CallFn, StageContext, py_str

# Code shared by both adapters. `RESULT` is replaced by the result variable.
_EXPORT = """
import bpy
name = {name}
obj = bpy.data.objects.get(name)
if obj is None:
    meshes = [o.name for o in bpy.data.objects if o.type == 'MESH']
    raise RuntimeError('object %r not found; mesh objects: %r' % (name, meshes))
if obj.type != 'MESH':
    raise RuntimeError('object %r is %s, not MESH' % (name, obj.type))
if bpy.context.object and bpy.context.object.mode != 'OBJECT':
    bpy.ops.object.mode_set(mode='OBJECT')
bpy.ops.object.select_all(action='DESELECT')
obj.select_set(True)
bpy.context.view_layer.objects.active = obj
bpy.ops.export_scene.gltf(filepath={glb}, use_selection=True, export_format='GLB',
                          export_yup=True, export_apply=True)
bpy.ops.export_scene.fbx(filepath={fbx}, use_selection=True, apply_unit_scale=True,
                         apply_scale_options='FBX_SCALE_ALL', axis_forward='-Z', axis_up='Y',
                         mesh_smooth_type='FACE', use_mesh_modifiers=True)
me = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
tris = sum(len(p.vertices) - 2 for p in me.polygons)
RESULT = {{'object': obj.name, 'triangles': tris, 'uv_layers': [u.name for u in me.uv_layers],
          'dimensions': list(obj.dimensions), 'scale': list(obj.scale),
          'unit_scale': bpy.context.scene.unit_settings.scale_length,
          'blender': bpy.app.version_string}}
obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh_clear()
"""

_CHECKPOINT = """
import bpy
bpy.ops.wm.save_as_mainfile(filepath={path}, copy=True)
RESULT = {{'saved': {path}, 'blender': bpy.app.version_string}}
"""

_RESTORE = """
import bpy
bpy.ops.wm.open_mainfile(filepath={path}, load_ui=False)
RESULT = {{'opened': {path}}}
"""

_VERSION = """
import bpy
RESULT = {{'blender': bpy.app.version_string}}
"""

# Screenshot of the first 3D viewport (official server has no file-writing
# screenshot tool whose arguments we could confirm).
_SCREENSHOT = """
import bpy
done = False
for win in bpy.context.window_manager.windows:
    for area in win.screen.areas:
        if area.type == 'VIEW_3D':
            region = next(r for r in area.regions if r.type == 'WINDOW')
            with bpy.context.temp_override(window=win, area=area, region=region):
                bpy.ops.screen.screenshot_area(filepath={path})
            done = True
            break
    if done:
        break
if not done:
    raise RuntimeError('no 3D viewport open')
RESULT = {{'screenshot': {path}}}
"""

# Point every 3D viewport at the object from a 3/4 view, solid shading, so the
# review screenshot shows the asset and not the whole grid.
_FRAME = """
import bpy, math, mathutils
obj = bpy.data.objects.get({name})
if obj is None:
    raise RuntimeError('object %r not found' % {name})
for o in bpy.context.view_layer.objects:
    o.select_set(o == obj)
bpy.context.view_layer.objects.active = obj
framed = 0
for win in bpy.context.window_manager.windows:
    for area in win.screen.areas:
        if area.type != 'VIEW_3D':
            continue
        space = area.spaces.active
        r3d = space.region_3d
        if r3d.view_perspective == 'CAMERA':
            r3d.view_perspective = 'PERSP'
        r3d.view_rotation = mathutils.Euler((math.radians(62), 0, math.radians(-35)), 'XYZ').to_quaternion()
        space.shading.type = 'SOLID'
        region = next(r for r in area.regions if r.type == 'WINDOW')
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.view3d.view_selected(use_all_regions=False)
        r3d.view_distance *= 1.2  # 0.9 cut the bottom off on the real run
        framed += 1
RESULT = {{'framed_views': framed}}
"""

MODEL_RELAY_COMMON = [
    "get_scene_info", "get_object_info", "get_objects_summary", "get_object_detail_summary",
]


class _BlenderBase:
    app = "blender"
    exec_tool = ""
    result_var = ""

    def __init__(self, name: str, server: str):
        self.name = name
        self.server = server

    def _code(self, template: str, **kw: Any) -> str:
        return template.format(**kw).replace("RESULT", self.result_var)

    async def run_code(self, call: CallFn, code: str, purpose: str) -> Any:
        r = await call(self.exec_tool, {"code": code}, purpose=purpose, trusted=True)
        data = r.payload
        # Blender MCP Pro reports a Python exception as {"stdout", "stderr", "error": <traceback>}
        # without isError, so check for it here.
        if isinstance(data, dict) and data.get("error"):
            raise AdapterError(f"Blender {purpose} failed: {str(data['error'])[-800:]}")
        return self._unwrap(data)

    def _unwrap(self, data: Any) -> Any:
        if isinstance(data, dict):
            for k in ("result", "__result__", "data"):
                if k in data and isinstance(data[k], (dict, list)):
                    return data[k]
        return data

    async def app_version(self, call: CallFn) -> str | None:
        try:
            r = await self.run_code(call, self._code(_VERSION), "app version")
            return r.get("blender") if isinstance(r, dict) else None
        except Exception:  # noqa: BLE001 - informational only
            return None

    async def frame(self, call: CallFn, object_name: str) -> Any:
        """Aim the 3D views at the object before a review screenshot."""
        return await self.run_code(call, self._code(_FRAME, name=repr(object_name)), "frame object")

    async def checkpoint(self, call: CallFn, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        await self.run_code(call, self._code(_CHECKPOINT, path=py_str(path)), "checkpoint")
        if not path.exists():
            raise AdapterError(f"Blender did not write the checkpoint {path}")

    async def restore(self, call: CallFn, path: Path) -> None:
        if not path.exists():
            raise AdapterError(f"checkpoint missing: {path}")
        await self.run_code(call, self._code(_RESTORE, path=py_str(path)), "restore checkpoint")

    async def export(self, call: CallFn, ctx: StageContext, object_name: str) -> dict[str, Any]:
        glb = ctx.version_dir / f"{ctx.asset_id}.glb"
        fbx = ctx.version_dir / f"{ctx.asset_id}.fbx"
        info = await self.run_code(call, self._code(_EXPORT, name=repr(object_name),
                                                     glb=py_str(glb), fbx=py_str(fbx)), "export glb+fbx")
        for p in (glb, fbx):
            if not p.exists():
                raise AdapterError(f"export did not produce {p.name}")
        return {"glb": glb, "fbx": fbx, "info": info if isinstance(info, dict) else {"raw": info}}


class BlenderProAdapter(_BlenderBase):
    exec_tool = "execute_python"
    result_var = "__result__"
    supported = "Blender MCP Pro 1.3.x, Blender 4.0+ (start the server with BLENDER_MCP_PRO_EAGER=1)"
    relay_tools = MODEL_RELAY_COMMON + [
        "execute_python", "get_viewport_screenshot", "create_object", "delete_object", "set_transform",
        "duplicate_object", "join_objects", "set_parent", "clear_parent",
        "create_*", "add_modifier", "apply_modifier", "set_modifier*", "remove_modifier",
        "*uv*", "smart_uv_project", "apply_transforms", "analyze_mesh", "cleanup_scene",
        "set_origin*", "batch_rename", "create_material", "assign_material", "set_principled_bsdf",
    ]
    guidance = (
        "Model the asset in Blender with the blender tools (low poly, one mesh object, UV unwrapped, "
        "origin at the base, real-world metres). Then call stage_run('model', {'object': '<name>'}). "
        "The hub exports .glb and .fbx itself; do not export to other folders."
    )

    def __init__(self, name: str = "blender_pro", server: str = "blender_pro"):
        super().__init__(name, server)

    async def screenshot(self, call: CallFn, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        await call("get_viewport_screenshot", {"filepath": str(path)}, purpose="screenshot", trusted=True)
        if not path.exists():
            raise AdapterError("viewport screenshot was not written")
        return path


class BlenderOfficialAdapter(_BlenderBase):
    exec_tool = "execute_blender_code"
    result_var = "result"
    supported = ("Blender Lab MCP (official) 1.x, Blender 5.1+ - adapter written from the repository, "
                 "not yet run against a live server")
    relay_tools = MODEL_RELAY_COMMON + [
        "execute_blender_code", "get_screenshot_of_*", "jump_to_*", "get_python_api_docs",
        "search_api_docs", "search_manual_docs", "get_blendfile_summary_*",
    ]
    guidance = (
        "Model the asset in Blender with execute_blender_code (low poly, one mesh object, UV unwrapped, "
        "origin at the base, metres). The hub checks every script before it reaches Blender. "
        "Then call stage_run('model', {'object': '<name>'})."
    )

    def __init__(self, name: str = "blender_official", server: str = "blender_official"):
        super().__init__(name, server)

    async def screenshot(self, call: CallFn, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        await self.run_code(call, self._code(_SCREENSHOT, path=py_str(path)), "screenshot")
        if not path.exists():
            raise AdapterError("viewport screenshot was not written")
        return path
