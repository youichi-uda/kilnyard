"""Mock of Blender MCP Pro (stdio). Understands the hub's own snippets
(save_as_mainfile / open_mainfile / export) and a few modelling tools.
State is a dict of objects; .blend checkpoints are JSON of that dict."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mcp.server.fastmcp import FastMCP  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from mock_servers.fixtures import box_glb, fbx_stub  # noqa: E402

mcp = FastMCP("blender-mcp-pro-mock", "1.3.4")
STATE = {"objects": {}}


def _lit(code, key):
    m = re.search(key + r"\s*=\s*'([^']*)'", code)
    return m.group(1) if m else None


@mcp.tool()
def get_scene_info() -> str:
    return json.dumps({"objects": list(STATE["objects"]), "blender": "4.5.0"})


@mcp.tool()
def create_object(type: str = "CUBE", name: str = "Cube", size: list | None = None, subdiv: int = 1) -> str:
    STATE["objects"][name] = {"size": size or [0.8, 0.6, 0.5], "subdiv": subdiv, "flip": False}
    return json.dumps({"status": "success", "name": name})


@mcp.tool()
def set_transform(object_name: str, scale: list | None = None) -> str:
    o = STATE["objects"].get(object_name)
    if o is None:
        return json.dumps({"status": "error", "message": f"Object not found: {object_name}"})
    if scale:
        o["size"] = [a * b for a, b in zip(o["size"], scale)]
    return json.dumps({"status": "success"})


@mcp.tool()
def execute_python(code: str) -> str:
    try:
        if "save_as_mainfile" in code:
            p = _lit(code, "filepath")
            Path(p).parent.mkdir(parents=True, exist_ok=True)
            Path(p).write_text(json.dumps(STATE))
            res = {"saved": p, "blender": "4.5.0"}
        elif "open_mainfile" in code:
            p = _lit(code, "filepath")
            STATE.clear()
            STATE.update(json.loads(Path(p).read_text()))
            res = {"opened": p}
        elif "export_scene.gltf" in code:
            name = re.search(r"name = '([^']*)'", code).group(1)
            o = STATE["objects"].get(name)
            if o is None:
                raise RuntimeError(f"object {name!r} not found")
            glb = re.search(r"export_scene\.gltf\(filepath='([^']*)'", code).group(1)
            fbx = re.search(r"export_scene\.fbx\(filepath='([^']*)'", code).group(1)
            box_glb(Path(glb), size=o["size"], subdiv=o["subdiv"], flip=o["flip"], name=name)
            fbx_stub(Path(fbx))
            res = {"object": name, "triangles": 12 * o["subdiv"] ** 2, "uv_layers": ["UVMap"],
                   "dimensions": o["size"], "blender": "4.5.0"}
        elif "app.version_string" in code:
            res = {"blender": "4.5.0"}
        else:
            res = {"ran": len(code)}
        return json.dumps({"stdout": "", "stderr": "", "result": res})
    except Exception as e:  # mimic Pro: error key, no isError
        return json.dumps({"stdout": "", "stderr": "", "error": f"Traceback...\n{e!r}"})


@mcp.tool()
def get_viewport_screenshot(filepath: str = None) -> str:
    im = Image.new("RGB", (640, 400), (60, 60, 64))
    d = ImageDraw.Draw(im)
    for o in STATE["objects"].values():
        w, h = o["size"][0] * 300, o["size"][1] * 300
        d.rectangle([320 - w / 2, 300 - h, 320 + w / 2, 300], fill=(150, 110, 60), outline=(220, 220, 220))
    Path(filepath).parent.mkdir(parents=True, exist_ok=True)
    im.save(filepath)
    return json.dumps({"filepath": filepath})


if __name__ == "__main__":
    mcp.run()
