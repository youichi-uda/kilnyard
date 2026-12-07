"""The hub's MCP server over real stdio, started the way an AI client would."""
import json
import sys
from pathlib import Path

import anyio

from kilnyard.children import ChildPool
from kilnyard.config import ServerConfig

HERE = Path(__file__).parent
MOCK = HERE / "mock_servers"


def write_toml(tmp_path):
    proj = tmp_path / "godot"
    proj.mkdir()
    (proj / "project.godot").write_text("")
    py = Path(sys.executable).as_posix()
    toml = f'''
workspace = "{(tmp_path / 'work').as_posix()}"
[servers.blender_pro]
command = "{py}"
args = ["{(MOCK / 'mock_blender.py').as_posix()}"]
[servers.painter_pro]
command = "{py}"
args = ["{(MOCK / 'mock_painter.py').as_posix()}"]
[servers.godot_pro]
command = "{py}"
args = ["{(MOCK / 'mock_godot.py').as_posix()}"]
env = {{ MOCK_GODOT_PROJECT = "{proj.as_posix()}" }}
[godot]
project_dir = "{proj.as_posix()}"
'''
    p = tmp_path / "hub.toml"
    p.write_text(toml)
    return p


def test_hub_over_stdio(tmp_path):
    cfg = write_toml(tmp_path)
    hub = ServerConfig("hub", sys.executable, ["-m", "kilnyard.server", "--config", str(cfg)],
                       env={"PYTHONPATH": str(HERE.parent / "src")}, start_timeout=60, call_timeout=60)

    async def main():
        async with ChildPool({"hub": hub}, log_dir=tmp_path / "logs") as pool:
            c = await pool.get("hub")
            names = set(c.tools)
            assert names == {"pipeline_start", "pipeline_status", "stage_begin", "stage_run", "stage_review",
                             "stage_approve", "stage_revise", "asset_manifest", "review_sheet", "hub_tools",
                             "hub_call"}
            r = await c.call("pipeline_start", {"brief": "old chest", "asset_id": "chest"})
            assert json.loads(r.texts[0])["asset_id"] == "chest"
            r = await c.call("stage_begin", {"asset_id": "chest", "stage": "model"})
            assert json.loads(r.texts[0])["version"] == 1
            r = await c.call("hub_call", {"asset_id": "chest", "stage": "model", "tool": "execute_python",
                                          "arguments": {"code": "import subprocess"}})
            assert r.texts[0].startswith("ERROR") and "not a guarantee" in r.texts[0]
            await c.call("hub_call", {"asset_id": "chest", "stage": "model", "tool": "create_object",
                                      "arguments": {"name": "Chest"}})
            r = await c.call("stage_run", {"asset_id": "chest", "stage": "model", "params": {"object": "Chest"}})
            assert json.loads(r.texts[0])["status"] == "awaiting_review"
            r = await c.call("stage_review", {"asset_id": "chest", "stage": "model"})
            assert r.images, "review returns the viewport image"
            # test client has no elicitation -> approval is recorded as via AI client
            r = await c.call("stage_approve", {"asset_id": "chest", "stage": "model", "comment": "ok"})
            assert json.loads(r.texts[0])["status"] == "approved"
            r = await c.call("asset_manifest", {"asset_id": "chest"})
            data = json.loads(r.texts[0])
            assert data["stages"]["model"]["versions"][0]["approval"]["by"] == "human (via AI client)"
            r = await c.call("review_sheet", {"asset_id": "chest"})
            assert r.images
            r = await c.call("pipeline_status", {})
            assert json.loads(r.texts[0])["assets"][0]["asset_id"] == "chest"
    anyio.run(main)


def test_bad_config_exits(tmp_path):
    import subprocess
    p = subprocess.run([sys.executable, "-m", "kilnyard.server", "--config", str(tmp_path / "nope.toml")],
                       capture_output=True, text=True, env={**__import__("os").environ,
                                                            "PYTHONPATH": str(HERE.parent / "src")})
    assert p.returncode == 2 and "config not found" in p.stderr
