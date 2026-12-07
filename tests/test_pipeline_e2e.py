"""End-to-end run of pipeline A against mock child servers (real stdio MCP).

brief -> model v1 -> human: "make the lid a bit rounder" -> model v2 -> approve
-> texture -> approve -> engine (Godot import + ORM material) -> approve -> sheet.
"""

import json
import os
import sys
import zipfile
from pathlib import Path

import anyio
import pytest
from PIL import Image

from kilnyard import manifest as M
from kilnyard.children import ChildPool
from kilnyard.config import config_from_dict
from kilnyard.pipeline import HubCore, HubError

HERE = Path(__file__).parent
MOCK = HERE / "mock_servers"
BRIEF = "古い木の宝箱。鉄の帯と錠前、角は擦り減っている"


def make_cfg(tmp_path, painter_style="gltf", stages=None, godot_env=None, adapters=None, painter_env=None):
    proj = tmp_path / "godot_project"
    proj.mkdir(exist_ok=True)
    (proj / "project.godot").write_text("config_version=5\n")
    py = sys.executable
    raw = {
        "workspace": str(tmp_path / "work"),
        "stages": stages or {},
        "servers": {
            "blender_pro": {"command": py, "args": [str(MOCK / "mock_blender.py")]},
            "painter_pro": {"command": py, "args": [str(MOCK / "mock_painter.py")],
                            "env": {"MOCK_PAINTER_STYLE": painter_style, **(painter_env or {})}},
            "godot_pro": {"command": py, "args": [str(MOCK / "mock_godot.py")],
                          "env": {"MOCK_GODOT_PROJECT": str(proj), **(godot_env or {})}},
        },
        "godot": {"project_dir": str(proj)},
        "adapters": {"painter_pro": {"resolution": 1024, **((adapters or {}).get("painter_pro") or {})},
                     "godot_pro": {"import_timeout": 20, **((adapters or {}).get("godot_pro") or {})}},
    }
    return config_from_dict(raw, base=tmp_path), proj


async def run_chest(core: HubCore, proj: Path):
    s = core.pipeline_start(BRIEF, "godot", asset_id="treasure-chest")
    aid = s["asset_id"]

    # ---- model v1
    info = await core.stage_begin(aid, "model")
    assert info["version"] == 1
    tools = {t["name"] for t in await core.relay_tools(aid, "model")}
    assert {"create_object", "execute_python", "get_viewport_screenshot"} <= tools
    await core.relay_call(aid, "model", "create_object", {"type": "CUBE", "name": "Chest", "size": [0.8, 0.5, 0.5]})
    # guard: AI script that deletes files is blocked and logged
    with pytest.raises(HubError, match="blocked"):
        await core.relay_call(aid, "model", "execute_python", {"code": "import os\nos.remove('C:/x')"})
    # tools outside the stage's list are refused
    with pytest.raises(HubError, match="not relayed"):
        await core.relay_call(aid, "model", "quit_everything", {})
    r = await core.stage_run(aid, "model", {"object": "Chest"})
    assert r["status"] == M.AWAITING_REVIEW
    assert {c["id"]: c["status"] for c in r["checks"]}["mesh.triangles"] == "pass"
    rev = core.stage_review(aid, "model")
    assert rev["images"] and Path(rev["images"][0]).exists()

    # ---- human sends it back: "make the lid a bit rounder"
    info = await core.stage_revise(aid, "model", "蓋をもう少し丸く")
    assert info["version"] == 2 and "蓋をもう少し丸く" in info["human_notes"]
    await core.relay_call(aid, "model", "set_transform", {"object_name": "Chest", "scale": [1.0, 1.3, 1.0]})
    await core.stage_run(aid, "model", {"object": "Chest"})
    rev = core.stage_review(aid, "model")
    assert rev["previous_version"] == 1 and rev["previous_images"]
    core.stage_approve(aid, "model", "OK")

    m = core.manifest(aid)
    v1, v2 = m.stage("model")["versions"]
    assert v1["status"] == M.REVISED and v2["status"] == M.APPROVED
    assert m.output("model", "glb", 1)["sha256"] != m.output("model", "glb", 2)["sha256"]
    assert (m.asset_dir / "10-model" / "v1" / "treasure-chest.glb").exists()

    # ---- texture
    info = await core.stage_begin(aid, "texture")
    assert m.require_current("texture")["inputs"][0]["role"] == "fbx"
    await core.relay_call(aid, "texture", "apply_smart_material", {"material_name": "Wood Old"})
    r = await core.stage_run(aid, "texture")
    assert all(c["status"] == "pass" for c in r["checks"]), r["checks"]
    core.stage_approve(aid, "texture")

    # ---- engine
    await core.stage_begin(aid, "engine")
    r = await core.stage_run(aid, "engine")
    assert r["status"] == M.AWAITING_REVIEW
    core.stage_approve(aid, "engine")
    return aid


def test_treasure_chest_end_to_end(tmp_path):
    cfg, proj = make_cfg(tmp_path)

    async def main():
        async with ChildPool(cfg.servers, log_dir=tmp_path / "logs") as pool:
            core = HubCore(cfg, pool)
            aid = await run_chest(core, proj)
            sheet = core.build_review_sheet(aid)
            return core, aid, sheet

    core, aid, sheet = anyio.run(main)
    m = M.Manifest.load(cfg.workspace / aid)
    assert all(m.status(s) == M.APPROVED for s in M.STAGES)
    assert m.verify() == []

    # Godot side: files, ORM material, preview scene
    d = proj / "kilnyard" / aid
    for n in (f"{aid}.glb", f"{aid}_BaseColor.png", f"{aid}_Normal.png", f"{aid}_ORM.png", f"{aid}_mat.tres",
              f"{aid}_preview.tscn"):
        assert (d / n).exists(), n
    tres = (d / f"{aid}_mat.tres").read_text()
    assert "metallic_texture_channel = 2" in tres and "roughness_texture_channel = 1" in tres
    assert "ao_enabled = true" in tres and "normal_enabled = true" in tres
    # newer MCP Pro tools were used (no fallbacks)
    eng_v = m.require_current("engine")
    checks = {c["id"]: c for c in eng_v["checks"]}
    assert checks["engine.material"]["values"]["method"] == "set_material_3d"
    assert checks["engine.import"]["values"]["method"] == "wait_for_import"
    assert not [n for n in eng_v["notes"] if "did not work" in n["text"] or "did not give" in n["text"]]
    assert Image.open(m.abspath(eng_v["images"][0]["path"])).size == (1280, 720)  # viewport_3d
    tex_v = m.require_current("texture")
    assert Image.open(m.abspath(tex_v["images"][0]["path"])).size == (1280, 720)  # framed Painter preview
    assert f"material_override=res://kilnyard/{aid}/{aid}_mat.tres" in (d / f"{aid}_preview.tscn").read_text()

    # manifest records: adapter + versions, log, blocked call, approvals
    eng = m.require_current("engine")
    assert eng["adapter"]["server_info"]["name"] == "godot-mcp-pro-mock"
    assert eng["adapter"]["app_version"] == "4.5.1.stable"
    assert m.require_current("model")["adapter"]["app_version"] == "4.5.0"
    assert any(e["blocked"] for e in m.data["log"])
    assert all(m.require_current(s)["approval"] for s in M.STAGES)
    assert {i["role"] for i in eng["inputs"]} >= {"glb", "tex.BaseColor", "tex.Normal", "tex.ORM"}

    # sheet
    assert sheet.exists() and Image.open(sheet).size[0] > 400
    assert m.data["review_sheet"]["sha256"]
    # keep a copy of the run's evidence for the README (KILNYARD_WRITE_EXAMPLE=1)
    out = HERE.parent / "examples" / "mock-run"
    if os.environ.get("KILNYARD_WRITE_EXAMPLE"):
        out.mkdir(exist_ok=True)
        text = json.dumps(m.data, ensure_ascii=False, indent=2)
        for p in (str(tmp_path), tmp_path.as_posix(), json.dumps(str(tmp_path))[1:-1]):
            text = text.replace(p, "<tmp>")
        (out / "manifest.json").write_text(text, encoding="utf-8")
        Image.open(sheet).save(out / "sheet.png")


def test_unreal_preset_and_engine_revise(tmp_path):
    """Painter falls back to Unreal (Packed): DirectX normal is flipped; engine revise restores backup."""
    cfg, proj = make_cfg(tmp_path, painter_style="unreal")

    async def main():
        async with ChildPool(cfg.servers, log_dir=tmp_path / "logs") as pool:
            core = HubCore(cfg, pool)
            aid = await run_chest(core, proj)
            m = core.manifest(aid)
            tex = m.require_current("texture")
            assert any("DirectX" in n["text"] or "Unreal" in n["text"] for n in tex["notes"])
            naming = next(c for c in tex["checks"] if c["id"] == "tex.naming")
            assert "DirectX normal -> OpenGL" in naming["message"]
            # engine stage sent back to the start: backup zip of v1 is restored (empty at v1 start)
            info = await core.stage_revise(aid, "engine", "やり直し", restore="start")
            assert info["version"] == 2
            z = m.abspath(m.stage("engine")["versions"][1]["checkpoints"]["start"]["path"])
            assert zipfile.ZipFile(z).namelist()  # v2 start = files placed by v1
            r = await core.stage_run(aid, "engine")
            assert r["version"] == 2
            # model revise makes texture + engine stale
            await core.stage_revise(aid, "model", "もっと大きく", restore="start")
            assert m.status("texture") == M.STALE and m.status("engine") == M.STALE
            with pytest.raises(HubError):
                await core.relay_call(aid, "texture", "list_layers", {})

    anyio.run(main)


def test_failure_marks_stage_failed_and_restart(tmp_path):
    cfg, proj = make_cfg(tmp_path)

    async def main():
        async with ChildPool(cfg.servers, log_dir=tmp_path / "logs") as pool:
            core = HubCore(cfg, pool)
            aid = core.pipeline_start("crate")["asset_id"]
            await core.stage_begin(aid, "model")
            with pytest.raises(HubError, match="not found"):
                await core.stage_run(aid, "model", {"object": "Missing"})
            assert core.manifest(aid).status("model") == M.FAILED
            info = await core.stage_begin(aid, "model")
            assert info["version"] == 2
            with pytest.raises(HubError, match="needs 'model' approved"):
                await core.stage_begin(aid, "texture")

    anyio.run(main)


def test_missing_godot_project(tmp_path):
    cfg, proj = make_cfg(tmp_path)
    (proj / "project.godot").unlink()

    async def main():
        async with ChildPool(cfg.servers, log_dir=tmp_path / "logs") as pool:
            core = HubCore(cfg, pool)
            aid = core.pipeline_start("crate")["asset_id"]
            m = core.manifest(aid)
            # fast-forward model + texture by hand (engine needs both approved)
            for st in ("model", "texture"):
                m.begin_version(st)
                f = m.version_dir(st) / "x.bin"
                f.write_bytes(b"x")
                m.add_output(st, "glb" if st == "model" else "tex.BaseColor", f)
                m.finish_run(st)
                m.approve(st)
            with pytest.raises(HubError, match="not a Godot project"):
                await core.stage_begin(aid, "engine")

    anyio.run(main)


def _run_engine_twice(cfg, tmp_path):
    async def main():
        async with ChildPool(cfg.servers, log_dir=tmp_path / "logs") as pool:
            core = HubCore(cfg, pool)
            aid = await run_chest(core, cfg.godot_project_dir)
            await core.stage_revise(aid, "engine", "again", restore="start")
            await core.stage_run(aid, "engine")  # preview scene is open now
            return aid
    aid = anyio.run(main)
    return aid, M.Manifest.load(cfg.workspace / aid)


def _notes(m, stage):
    return " | ".join(n["text"] for v in m.stage(stage)["versions"] for n in v["notes"])


def test_engine_on_mcp_pro_1_18_1_uses_the_old_way(tmp_path):
    """No wait_for_import / set_material_3d(orm) / focus_node: md5 polling, hub .tres, whole editor."""
    cfg, proj = make_cfg(tmp_path, godot_env={"MOCK_GODOT_OLD": "1"})
    aid, m = _run_engine_twice(cfg, tmp_path)
    v = m.require_current("engine")
    checks = {c["id"]: c for c in v["checks"]}
    assert checks["engine.material"]["values"]["method"] == "hub .tres + editor script"
    assert checks["engine.import"]["values"]["method"] == "md5 polling"
    assert checks["engine.scene"]["values"]["reused_open_scene"] is True
    tres = (proj / "kilnyard" / aid / f"{aid}_mat.tres").read_text()
    assert "ao_texture_channel = 0" in tres and "metallic_texture_channel = 2" in tres
    assert Image.open(m.abspath(v["images"][0]["path"])).size == (800, 450)
    assert "did not work" not in _notes(m, "engine")  # tools absent: no fallback notes, just the old way


def test_bad_material_from_set_material_3d_falls_back(tmp_path):
    cfg, proj = make_cfg(tmp_path, godot_env={"MOCK_GODOT_BAD_MATERIAL": "1"})
    aid, m = _run_engine_twice(cfg, tmp_path)
    assert "metallic is 0" in _notes(m, "engine")
    checks = {c["id"]: c for c in m.require_current("engine")["checks"]}
    assert checks["engine.material"]["values"]["method"] == "hub .tres + editor script"
    tres = (proj / "kilnyard" / aid / f"{aid}_mat.tres").read_text()
    assert "metallic = 1.0" in tres and "ao_texture_channel = 0" in tres


def test_new_tools_can_be_switched_off(tmp_path):
    cfg, proj = make_cfg(tmp_path, adapters={"painter_pro": {"new_tools": False},
                                             "godot_pro": {"new_tools": "off"}})
    aid, m = _run_engine_twice(cfg, tmp_path)
    checks = {c["id"]: c for c in m.require_current("engine")["checks"]}
    assert checks["engine.material"]["values"]["method"] == "hub .tres + editor script"
    tex = m.require_current("texture")
    assert Image.open(m.abspath(tex["images"][0]["path"])).size == (640, 400)
    calls = [e for e in m.data["log"] if e["tool"] == "export_for_godot"]
    assert calls and "textures_only" not in calls[-1]["arguments"]


def test_godot_server_env_binds_to_the_project(tmp_path):
    cfg, proj = make_cfg(tmp_path)
    env = cfg.servers["godot_pro"].env
    assert env["GODOT_MCP_PROJECT"] == str(proj.resolve())
    assert env["GODOT_MCP_EXCLUSIVE"] == "1" and int(env["GODOT_MCP_CONNECT_WAIT_MS"]) > 0

@pytest.mark.skipif(sys.platform != "win32", reason="screen grabs are only refused on Windows")
def test_painter_screen_grab_is_not_kept(tmp_path):
    """Painter minimized -> MCP Pro fell back to a screen grab of other windows. Never keep it."""
    cfg, proj = make_cfg(tmp_path, painter_env={"MOCK_PAINTER_SCREEN_GRAB": "1"})

    async def main():
        async with ChildPool(cfg.servers, log_dir=tmp_path / "logs") as pool:
            return await run_chest(HubCore(cfg, pool), proj)
    aid = anyio.run(main)
    m = M.Manifest.load(cfg.workspace / aid)
    tex = m.stage("texture")["versions"][0]
    assert tex["images"] == []
    assert "screen grab" in _notes(m, "texture")
    assert not (m.asset_dir / "20-texture" / "v1" / "painter_preview.png").exists()