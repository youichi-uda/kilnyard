"""Mock of Godot MCP Pro (stdio). Emulates the editor's import: on reload_project
it writes <file>.import and .godot/imported/<file>-<hash>.md5 for every asset in
the project (after a short delay, like a real background import)."""
import hashlib
import json
import os
import sys
import threading
import time
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from PIL import Image

PROJECT = Path(os.environ["MOCK_GODOT_PROJECT"])
IMPORT_DELAY = float(os.environ.get("MOCK_GODOT_IMPORT_DELAY", "0.3"))
OLD = os.environ.get("MOCK_GODOT_OLD") == "1"            # behave like MCP Pro 1.18.1 (no new tools)
BAD_MATERIAL = os.environ.get("MOCK_GODOT_BAD_MATERIAL") == "1"  # set_material_3d saves metallic 0
mcp = FastMCP("godot-mcp-pro-mock", "1.18.1")
SCENE = {"path": None, "nodes": {}}
EXTS = {".glb", ".png"}


def res(p):
    return PROJECT / p[len("res://"):]


def _import_all():
    time.sleep(IMPORT_DELAY)
    imp = PROJECT / ".godot" / "imported"
    imp.mkdir(parents=True, exist_ok=True)
    for f in PROJECT.rglob("*"):
        if f.suffix in EXTS and ".godot" not in f.parts and not (f.parent / ".gdignore").exists():
            h = hashlib.md5(str(f).encode()).hexdigest()
            (f.parent / (f.name + ".import")).write_text("[remap]\nimporter=\"mock\"\n")
            src_md5 = hashlib.md5(f.read_bytes()).hexdigest()
            (imp / f"{f.name}-{h}.md5").write_text(f'source_md5="{src_md5}"\ndest_md5="0"\n')


@mcp.tool()
def get_project_info() -> str:
    return json.dumps({"godot_version": "4.5.1.stable", "project": str(PROJECT)})


@mcp.tool()
def reload_project() -> str:
    threading.Thread(target=_import_all, daemon=True).start()
    return json.dumps({"reloaded": True, "message": "Filesystem rescanned."})


@mcp.tool()
def create_scene(path: str, root_type: str = "Node2D", root_name: str | None = None, force: bool = False) -> str:
    p = res(path)
    if SCENE.get("path") == path:
        if OLD or not force:  # MCP Pro 1.18.1 never overwrote an open scene
            raise ValueError(f"Refusing to save open scene '{path}' outside the Godot editor state")
        SCENE["nodes"] = {}  # newer: overwritten and the tab reloaded
    if p.exists() and not force:
        raise ValueError("scene exists")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f'[gd_scene format=3]\n[node name="{root_name}" type="{root_type}"]\n')
    return json.dumps({"created": path})


@mcp.tool()
def open_scene(path: str) -> str:
    if SCENE.get("path") != path:
        SCENE.update(path=path, nodes={})
    return json.dumps({"opened": path})


@mcp.tool()
def delete_node(node_path: str) -> str:
    if node_path not in SCENE["nodes"]:
        raise ValueError(f"Node not found: {node_path}")
    del SCENE["nodes"][node_path]
    return json.dumps({"deleted": node_path})


@mcp.tool()
def add_mesh_instance(mesh_file: str | None = None, mesh_type: str | None = None, name: str = "MeshInstance3D") -> str:
    if mesh_file and not (res(mesh_file).exists() and (res(mesh_file).parent / (res(mesh_file).name + ".import")).exists()):
        raise ValueError(f"Mesh file '{mesh_file}' not found")
    SCENE["nodes"][name] = {"mesh": mesh_file, "material_override": None}
    return json.dumps({"added": name})


@mcp.tool()
def execute_editor_script(code: str, allow_unsafe_editor_io: bool = False) -> str:
    import re
    m = re.search(r'get_node_or_null\("([^"]+)"\)', code)
    node = m.group(1) if m else None
    if node and node not in SCENE["nodes"]:
        return json.dumps({"output": [f"missing node {node}"]})
    m2 = re.search(r'material_override = (?:ResourceLoader\.)?load\("([^"]+)"', code)
    if node and m2:
        if not res(m2.group(1)).exists():
            raise ValueError("material not found")
        SCENE["nodes"][node]["material_override"] = m2.group(1)
    return json.dumps({"output": ["material set"]})


@mcp.tool()
def save_scene(path: str | None = None) -> str:
    p = res(path or SCENE["path"])
    lines = [p.read_text()]
    for n, v in SCENE["nodes"].items():
        lines.append(f'[node name="{n}" type="MeshInstance3D" parent="."]\n# mesh={v["mesh"]} material_override={v["material_override"]}\n')
    p.write_text("\n".join(lines))
    return json.dumps({"saved": str(path)})


@mcp.tool()
def show_editor_dock(name: str | None = None) -> str:
    return json.dumps({"shown": name})


@mcp.tool()
def get_editor_screenshot(save_path: str | None = None, source: str = "editor") -> str:
    p = res(save_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    size = (1280, 720) if source == "viewport_3d" else (800, 450)
    Image.new("RGB", size, (40, 60, 90)).save(p)
    return f"Screenshot saved: {save_path} ({size[0]}x{size[1]})"


def _new_tools():
    @mcp.tool()
    def wait_for_editor(timeout_sec: float = 30) -> str:
        return json.dumps({"connected": True, "port": 6506, "waited_ms": 5})

    @mcp.tool()
    def wait_for_import(paths: list[str] | str, timeout_sec: float = 60, scan: bool = True) -> str:
        global IMPORT_DELAY
        d, IMPORT_DELAY = IMPORT_DELAY, 0
        _import_all()
        IMPORT_DELAY = d
        ps = [paths] if isinstance(paths, str) else paths
        return json.dumps({"all_imported": True, "timed_out": False, "waited_ms": 7,
                           "files": {q: {"state": "imported"} for q in ps}})

    @mcp.tool()
    def focus_node(node_path: str, view: str = "current", fill: float = 0.8) -> str:
        if node_path not in SCENE["nodes"]:
            raise ValueError(f"Node not found: {node_path}")
        return json.dumps({"focused": node_path, "view": view})

    @mcp.tool()
    def set_material_3d(node_path: str, albedo_texture: str | None = None, normal_texture: str | None = None,
                        orm_texture: str | None = None, emission_texture: str | None = None,
                        target: str = "surface", save_path: str | None = None) -> str:
        if node_path not in SCENE["nodes"]:
            raise ValueError(f"Node not found: {node_path}")
        tex = [t for t in (albedo_texture, normal_texture, orm_texture) if t]
        missing = [t for t in tex if not res(t).exists()]
        ext = "\n".join(f'[ext_resource type="Texture2D" path="{t}" id="{i}"]' for i, t in enumerate(tex, 1))
        body = ["[resource]", 'albedo_texture = ExtResource("1")']
        if not BAD_MATERIAL:
            body.append("metallic = 1.0")  # Godot leaves out defaults (metallic 0, RED channels)
        body += ['metallic_texture = ExtResource("3")', "metallic_texture_channel = 2",
                 'roughness_texture = ExtResource("3")', "roughness_texture_channel = 1",
                 "normal_enabled = true", 'normal_texture = ExtResource("2")',
                 "ao_enabled = true", 'ao_texture = ExtResource("3")']
        if save_path:
            res(save_path).write_text(f'[gd_resource type="StandardMaterial3D" format=3]\n\n{ext}\n\n' + "\n".join(body) + "\n")
        if target == "override":
            SCENE["nodes"][node_path]["material_override"] = save_path or "<embedded>"
        return json.dumps({"applied": node_path, "saved": save_path, "missing_textures": missing})


if not OLD:
    _new_tools()


@mcp.tool()
def get_scene_tree() -> str:
    return json.dumps(SCENE)


if __name__ == "__main__":
    mcp.run()
