import os
from pathlib import Path

import pytest
from PIL import Image

from kilnyard.checks.mesh import check_orientation, check_poly_uv
from kilnyard.checks.textures import check_textures, classify, normalize_textures
from kilnyard.config import DEFAULT_CHECKS
from mock_servers.fixtures import box_glb, painter_gltf_export

CFG = dict(DEFAULT_CHECKS)


def by_id(results):
    return {r["id"]: r for r in results}


def test_good_box(tmp_path):
    p = box_glb(tmp_path / "c.glb")
    r = by_id(check_poly_uv(p, CFG))
    assert r["mesh.triangles"]["status"] == "pass"
    assert r["mesh.triangles"]["values"]["triangles"] == 12
    assert r["mesh.uv"]["status"] == "pass"
    assert r["mesh.objects"]["status"] == "pass"
    o = by_id(check_orientation(p, CFG))
    assert o["orient.scale"]["status"] == "pass"
    assert o["orient.up_axis"]["status"] == "pass"
    assert o["orient.normals"]["status"] == "pass", o["orient.normals"]


def test_budget(tmp_path):
    p = box_glb(tmp_path / "c.glb", subdiv=20)  # 6*400*2 = 4800 tris
    r = by_id(check_poly_uv(p, CFG))
    assert r["mesh.triangles"]["status"] == "fail"


def test_no_uv(tmp_path):
    r = by_id(check_poly_uv(box_glb(tmp_path / "c.glb", uv=False), CFG))
    assert r["mesh.uv"]["status"] == "fail"


def test_two_objects(tmp_path):
    r = by_id(check_poly_uv(box_glb(tmp_path / "c.glb", two_objects=True), CFG))
    assert r["mesh.objects"]["status"] == "warn"


def test_flipped(tmp_path):
    o = by_id(check_orientation(box_glb(tmp_path / "c.glb", flip=True), CFG))
    assert o["orient.normals"]["status"] == "fail"


def test_centimetre_scale(tmp_path):
    o = by_id(check_orientation(box_glb(tmp_path / "c.glb", size=(80, 60, 50)), CFG))
    assert o["orient.scale"]["status"] == "fail"
    assert "centimetres" in o["orient.scale"]["message"]


def test_not_on_ground(tmp_path):
    o = by_id(check_orientation(box_glb(tmp_path / "c.glb", rest_on_ground=False), CFG))
    assert o["orient.up_axis"]["status"] == "warn"


def test_unreadable(tmp_path):
    p = tmp_path / "x.glb"
    p.write_bytes(b"nope")
    assert check_poly_uv(p, CFG)[0]["status"] == "fail"


# Optional: a .glb exported by Painter (export_for_godot), e.g. KILNYARD_REAL_GLB=path/to/Untitled.glb
REAL_BARREL = Path(os.environ.get("KILNYARD_REAL_GLB", "__not_set__.glb"))


@pytest.mark.skipif(not REAL_BARREL.exists(), reason="real Painter export not on this machine")
def test_real_painter_glb_readable():
    r = by_id(check_poly_uv(REAL_BARREL, {**CFG, "max_triangles": 10**7}))
    assert r["mesh.triangles"]["values"]["triangles"] > 0
    check_orientation(REAL_BARREL, CFG)


@pytest.mark.parametrize("name,expect", [
    ("DefaultMaterial_baseColor.png", "BaseColor"),
    ("DefaultMaterial_occlusionRoughnessMetallic.png", "ORM"),
    ("Chest_Normal_DirectX.png", "Normal"),
    ("chest_mixed_AO.png", "AO"),
    ("whatever.png", None),
])
def test_classify(name, expect):
    c = classify(name)
    assert (c[0] if c else None) == expect


def test_normalize_gltf(tmp_path):
    files = painter_gltf_export(tmp_path / "exp")
    info = normalize_textures(files, tmp_path / "out", "chest", "glTF PBR Metal Roughness")
    assert set(info["maps"]) == {"BaseColor", "Normal", "ORM"}
    r = by_id(check_textures(info["maps"], CFG, "chest", info))
    assert all(x["status"] == "pass" for x in r.values()), r


def test_normalize_unreal_flips_green(tmp_path):
    files = painter_gltf_export(tmp_path / "exp", style="unreal")
    info = normalize_textures(files, tmp_path / "out", "chest", "Unreal Engine (Packed)")
    assert any("DirectX" in c for c in info["conversions"])
    g = Image.open(info["maps"]["Normal"]).getpixel((0, 0))[1]
    assert g == 255 - 100


def test_normalize_packs_orm(tmp_path):
    files = painter_gltf_export(tmp_path / "exp", style="pbr")
    info = normalize_textures(files, tmp_path / "out", "chest", "PBR Metallic Roughness")
    px = Image.open(info["maps"]["ORM"]).getpixel((0, 0))
    assert px == (255, 180, 20)
    assert "Height.png" not in str(info["maps"])


def test_texture_failures(tmp_path):
    files = painter_gltf_export(tmp_path / "exp", size=(1000, 1000))
    info = normalize_textures(files[:2], tmp_path / "out", "chest")
    r = by_id(check_textures(info["maps"], CFG, "chest", info))
    assert r["tex.present"]["status"] == "fail"
    assert r["tex.resolution"]["status"] == "fail"


def test_godot_import_detection(tmp_path):
    import hashlib
    import time
    from kilnyard.adapters.godot import _imported
    f = tmp_path / "a.png"
    f.write_bytes(b"one")
    imp = tmp_path / ".godot" / "imported"
    imp.mkdir(parents=True)
    md5 = imp / "a.png-abc.md5"
    md5.write_text(f'source_md5="{hashlib.md5(b"old").hexdigest()}"\ndest_md5="x"\n')
    assert not _imported(tmp_path, f, time.time())          # stale import
    md5.write_text(f'source_md5="{hashlib.md5(b"one").hexdigest()}"\ndest_md5="x"\n')
    assert _imported(tmp_path, f, time.time() + 1000)       # content matches even if old mtime
