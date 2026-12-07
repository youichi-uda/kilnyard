"""Mock of MCP Pro for Painter (stdio). Envelope {"ok": true, "data": ...}."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mcp.server.fastmcp import FastMCP  # noqa: E402
from PIL import Image  # noqa: E402

from mock_servers.fixtures import painter_gltf_export  # noqa: E402

mcp = FastMCP("painter-mcp-pro-mock", "1.3.2")
STYLE = os.environ.get("MOCK_PAINTER_STYLE", "gltf")
STATE = {"project": None, "mesh": None, "layers": [], "baked": False}


def ok(data=None):
    return {"ok": True, "data": data}


def err(msg):
    return {"ok": False, "error": msg, "type": "ToolError"}


@mcp.tool()
def get_painter_version() -> dict:
    return ok({"painter_version": "11.0.2", "api_version": "0.3.4"})


@mcp.tool()
def close_project() -> dict:
    if STATE["mesh"] is None:
        return err("no project open")
    STATE.update(project=None, mesh=None, layers=[], baked=False)
    return ok({"closed": True})


@mcp.tool()
def create_project(mesh_path: str, default_resolution: int = 2048, normal_map_format: str = "OpenGL",
                   wait_until_ready: bool = True, timeout_seconds: int = 120) -> dict:
    if not Path(mesh_path).exists():
        return err(f"mesh not found: {mesh_path}")
    STATE.update(project=None, mesh=mesh_path, layers=[], baked=False, res=default_resolution)
    return ok({"created": True, "mesh": mesh_path})


@mcp.tool()
def bake_mesh_maps_async(output_size: int = 2048) -> dict:
    STATE["baked"] = True
    return ok({"started": True})


@mcp.tool()
def wait_for_bake_complete(timeout_seconds: int = 120) -> dict:
    return ok({"status": "success", "baked": STATE["baked"]})


def _save(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps({k: STATE[k] for k in ("mesh", "layers", "baked")}))


@mcp.tool()
def save_project_as(project_path: str) -> dict:
    _save(project_path)
    STATE["project"] = project_path
    return ok({"saved": True, "file_path": project_path})


@mcp.tool()
def save_project_copy(file_path: str, mode: str = "Incremental") -> dict:
    _save(file_path)
    return ok({"saved": True, "file_path": file_path})


@mcp.tool()
def open_project(project_path: str) -> dict:
    if STATE["mesh"] is not None:
        return err("a project is already open; close it first")
    d = json.loads(Path(project_path).read_text())
    STATE.update(d, project=project_path)
    return ok({"opened": True})


@mcp.tool()
def wait_for_project_loaded(timeout_seconds: int = 60) -> dict:
    return ok({"loaded": True})


@mcp.tool()
def apply_smart_material(material_name: str, texture_set: str | None = None) -> dict:
    STATE["layers"].append(material_name)
    return ok({"applied": material_name})


@mcp.tool()
def list_layers() -> dict:
    return ok({"layers": STATE["layers"]})


@mcp.tool()
def execute_python(code: str) -> dict:
    return ok({"ran": True})


@mcp.tool()
def export_for_godot(output_path: str, version: int = 4, texture_sets: list | None = None,
                     format: str = "png", bit_depth: str = "8", textures_only: bool = False,
                     normal_format: str | None = None) -> dict:
    files = painter_gltf_export(Path(output_path), size=(STATE.get("res", 1024),) * 2, style=STYLE)
    preset = {"gltf": "glTF PBR Metal Roughness", "unreal": "Unreal Engine (Packed)",
              "pbr": "PBR Metallic Roughness"}[STYLE]
    # tint basecolor by number of layers so versions differ
    im = Image.open(files[0]).convert("RGB")
    im.paste((120 + 30 * len(STATE["layers"]) % 120, 80, 40), [0, 0, im.width, im.height])
    im.save(files[0])
    # like the fixed server: report what was written (the Unreal preset stays DirectX here)
    nf = "directx" if STYLE == "unreal" else "opengl"
    return ok({"status": "success", "outputs": {"DefaultMaterial": [str(f) for f in files]},
               "preset": preset, "engine": "godot4", "output_path": output_path,
               "normal_format": nf, "packed_orm": STYLE != "pbr",
               "mesh_written": False if textures_only else STYLE == "gltf", "mesh_files": []})


@mcp.tool()
def take_viewport_screenshot(output_path: str, width: int | None = None, height: int | None = None,
                             fit: str = "crop", frame_mesh: bool = False, hide_panels: bool = False,
                             hide_2d_view: bool = False) -> dict:
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    size = (width, height) if width and height else (640, 400)
    Image.new("RGB", size, (90, 70, 50)).save(output_path)
    method = "QScreen.grabWindow" if os.environ.get("MOCK_PAINTER_SCREEN_GRAB") else "win32.PrintWindow"
    return ok({"path": output_path, "upscaled": False, "cropped_size": list(size), "method": method})


if __name__ == "__main__":
    mcp.run()
