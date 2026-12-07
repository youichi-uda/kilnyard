import json
import os

import pytest

from kilnyard import manifest as M
from kilnyard.manifest import Manifest, ManifestError


def make(tmp_path):
    return Manifest.create(tmp_path, "chest", "old wooden chest", "godot")


def test_create_layout(tmp_path):
    m = make(tmp_path)
    d = tmp_path / "chest"
    for sub in M.STAGE_DIRS.values():
        assert (d / sub).is_dir()
    assert (d / "00-brief" / "brief.md").read_text(encoding="utf-8").startswith("old wooden")
    data = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    assert data["schema"] == M.MANIFEST_SCHEMA
    assert data["stages"]["model"]["status"] == M.PENDING
    assert data["conventions"]["normal_map"] == "OpenGL"
    assert m.data["brief_file"]["sha256"]


def test_bad_asset_id(tmp_path):
    with pytest.raises(ManifestError):
        Manifest.create(tmp_path, "Bad Id!", "x")


def test_duplicate_asset(tmp_path):
    make(tmp_path)
    with pytest.raises(ManifestError):
        make(tmp_path)


def test_order_enforced(tmp_path):
    m = make(tmp_path)
    with pytest.raises(ManifestError):
        m.begin_version("texture")


def test_full_lifecycle_and_revise(tmp_path):
    m = make(tmp_path)
    v1 = m.begin_version("model", {"name": "blender_pro"})
    assert v1["version"] == 1 and m.status("model") == M.RUNNING
    out = m.version_dir("model") / "chest.glb"
    out.write_bytes(b"glb-v1")
    m.add_output("model", "glb", out)
    m.finish_run("model")
    assert m.status("model") == M.AWAITING_REVIEW

    v2 = m.revise("model", "make the lid rounder")
    assert v2["version"] == 2 and v2["based_on"] == 1
    assert m.stage("model")["versions"][0]["status"] == M.REVISED
    assert (tmp_path / "chest" / "10-model" / "v1" / "chest.glb").exists()  # v1 kept
    out2 = m.version_dir("model") / "chest.glb"
    out2.write_bytes(b"glb-v2")
    m.add_output("model", "glb", out2)
    m.finish_run("model")
    m.approve("model", "ok")
    assert m.status("model") == M.APPROVED
    assert m.approved_output("model", "glb") == out2

    # reload from disk
    m2 = Manifest.load(tmp_path / "chest")
    assert m2.stage("model")["current_version"] == 2
    assert m2.stage("model")["versions"][0]["notes"][0]["text"] == "make the lid rounder"


def test_tamper_detected(tmp_path):
    m = make(tmp_path)
    m.begin_version("model")
    out = m.version_dir("model") / "chest.glb"
    out.write_bytes(b"a")
    m.add_output("model", "glb", out)
    m.finish_run("model")
    out.write_bytes(b"b")
    with pytest.raises(ManifestError, match="changed"):
        m.approve("model")
    assert m.verify()


def test_approved_output_detects_change(tmp_path):
    m = make(tmp_path)
    m.begin_version("model")
    out = m.version_dir("model") / "chest.glb"
    out.write_bytes(b"a")
    m.add_output("model", "glb", out)
    m.finish_run("model")
    m.approve("model")
    out.write_bytes(b"zzz")
    with pytest.raises(ManifestError, match="sha256"):
        m.approved_output("model", "glb")


def test_revise_marks_downstream_stale(tmp_path):
    m = make(tmp_path)
    for st in ("model", "texture"):
        m.begin_version(st)
        f = m.version_dir(st) / "x.bin"
        f.write_bytes(st.encode())
        m.add_output(st, "x", f)
        m.finish_run(st)
        m.approve(st)
    m.revise("model", "change")
    assert m.status("texture") == M.STALE
    with pytest.raises(ManifestError):
        m.begin_version("texture")  # model not approved again yet


def test_cannot_approve_running(tmp_path):
    m = make(tmp_path)
    m.begin_version("model")
    with pytest.raises(ManifestError):
        m.approve("model")


def test_fail_then_restart(tmp_path):
    m = make(tmp_path)
    m.begin_version("model")
    m.fail("model", "boom")
    assert m.status("model") == M.FAILED
    v = m.begin_version("model")
    assert v["version"] == 2 and v["reason"] == "restart"


def test_atomic_save_keeps_old_on_failure(tmp_path, monkeypatch):
    m = make(tmp_path)
    before = m.path.read_text(encoding="utf-8")

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    m.data["brief"] = "changed"
    with pytest.raises(OSError):
        m.save()
    assert m.path.read_text(encoding="utf-8") == before
    assert not [p for p in m.path.parent.iterdir() if p.name.endswith(".tmp")]


def test_log_truncates_long_args(tmp_path):
    m = make(tmp_path)
    m.begin_version("model")
    m.log_call(stage="model", app="blender", tool="execute_python",
               arguments={"code": "x" * 10000}, ok=True, duration_ms=3)
    e = m.data["log"][-1]
    assert e["version"] == 1 and "truncated" in e["arguments"]["code"]


def test_sha256(tmp_path):
    p = tmp_path / "f"
    p.write_bytes(b"abc")
    assert M.sha256_file(p) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
