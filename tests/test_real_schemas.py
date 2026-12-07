"""Opt-in: start the REAL Painter / Godot MCP Pro servers (the apps need not run)
and check that every tool and argument the hub calls exists in their schemas.

    KILNYARD_REAL_PAINTER=path/to/painter-mcp-pro \
    KILNYARD_REAL_GODOT=path/to/godot-mcp-pro/server/build/index.js \
    pytest tests/test_real_schemas.py

Note: the Godot server opens a WebSocket port in 6505-6509 while it runs.
"""
import os
import sys
from fnmatch import fnmatch

import anyio
import pytest

from kilnyard.adapters.godot import GodotProAdapter
from kilnyard.adapters.painter import PainterProAdapter
from kilnyard.children import ChildPool
from kilnyard.config import ServerConfig

NEED = {
    "painter": {
        "get_painter_version": [], "close_project": [],
        "create_project": ["mesh_path", "default_resolution", "normal_map_format", "wait_until_ready", "timeout_seconds"],
        "bake_mesh_maps_async": ["output_size"], "wait_for_bake_complete": ["timeout_seconds"],
        "save_project_as": ["project_path"], "save_project_copy": ["file_path"], "open_project": ["project_path"],
        "wait_for_project_loaded": ["timeout_seconds"],
        "export_for_godot": ["output_path", "version", "format", "bit_depth"],
        "take_viewport_screenshot": ["output_path"],
    },
    "godot": {
        "reload_project": [], "create_scene": ["path", "root_type", "root_name", "force"], "open_scene": ["path"],
        "add_mesh_instance": ["mesh_file", "name"], "execute_editor_script": ["code"], "save_scene": ["path"],
        "show_editor_dock": ["name"], "get_editor_screenshot": ["save_path"], "get_project_info": [],
    },
}
# Used when the server has them (MCP Pro after Painter 1.3.2 / Godot 1.18.1); otherwise the hub
# falls back. Checked with KILNYARD_REAL_NEWER=1 (point the two variables at the fixed builds).
NEWER = {
    "painter": {
        "export_for_godot": ["textures_only", "normal_format"],
        "take_viewport_screenshot": ["width", "height", "fit", "frame_mesh", "hide_panels", "hide_2d_view"],
    },
    "godot": {
        "wait_for_editor": ["timeout_sec"], "wait_for_import": ["paths", "timeout_sec"],
        "focus_node": ["node_path", "view", "fill"],
        "get_editor_screenshot": ["save_path", "source"],
        "set_material_3d": ["node_path", "albedo_texture", "normal_texture", "orm_texture", "emission_texture",
                            "target", "save_path"],
    },
}
RELAY = {"painter": PainterProAdapter.relay_tools, "godot": GodotProAdapter.relay_tools}
# patterns only present in Painter's 'full' mode, or only in newer servers
FULL_MODE_ONLY = {"apply_*filter", "focus_node", "wait_for_import"}


def servers():
    out = {}
    if os.environ.get("KILNYARD_REAL_PAINTER"):
        out["painter"] = ServerConfig("painter", sys.executable, ["-m", "server.main", "--mode", "default"],
                                      cwd=os.environ["KILNYARD_REAL_PAINTER"], start_timeout=60)
    if os.environ.get("KILNYARD_REAL_GODOT"):
        out["godot"] = ServerConfig("godot", "node", [os.environ["KILNYARD_REAL_GODOT"]], start_timeout=60)
    return out


@pytest.mark.skipif(not servers(), reason="set KILNYARD_REAL_PAINTER / KILNYARD_REAL_GODOT to run")
def test_real_schemas():
    cfgs = servers()

    async def main():
        async with ChildPool(cfgs) as pool:
            for name in cfgs:
                c = await pool.get(name)
                props = {t.name: set((t.inputSchema or {}).get("properties", {})) for t in c.tools.values()}
                for tool, args in NEED[name].items():
                    assert tool in props, f"{name}: missing tool {tool}"
                    assert not [a for a in args if a not in props[tool]], f"{name}.{tool}: missing args"
                if os.environ.get("KILNYARD_REAL_NEWER"):  # the servers are the fixed (unreleased) builds
                    for tool, args in NEWER[name].items():
                        assert tool in props, f"{name}: missing newer tool {tool}"
                        missing = [a for a in args if a not in props[tool]]
                        assert not missing, f"{name}.{tool}: newer args missing {missing}"
                dead = [p for p in RELAY[name] if p not in FULL_MODE_ONLY and not any(fnmatch(t, p) for t in props)]
                assert not dead, f"{name}: relay patterns matching nothing: {dead}"
    anyio.run(main)
