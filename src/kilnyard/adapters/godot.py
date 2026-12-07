"""Godot via Godot MCP Pro (no official MCP exists).

Godot MCP Pro (1.18.1) has no import tool (PROPOSAL §4), so the hub does the
file side itself and uses MCP Pro only for editor actions:

1. copy ``<asset>.glb`` and ``<asset>_BaseColor/Normal/ORM.png`` into
   ``res://kilnyard/<asset>/`` (old files are backed up in the workspace first);
2. write ``<asset>_mat.tres``, a StandardMaterial3D with ORM wired up
   (ao/roughness/metallic texture channels R/G/B) - plain text, no editor script
   needed, so the guard's "no file writes from GDScript" rule stays on;
3. ``reload_project`` (= EditorFileSystem.scan(), returns immediately; it does
   NOT wait for the import) and poll ``.godot/imported/<file>-*.md5`` until each
   copied file has been (re)imported;
4. ``create_scene`` / ``open_scene`` a preview scene, ``add_mesh_instance`` with the
   .glb (MCP Pro takes the *first* MeshInstance3D's mesh of the glb, so the
   model must be one object), set ``material_override`` with a short editor
   script (load() only), ``save_scene``;
5. ``show_editor_dock('3D')`` + ``get_editor_screenshot`` into a ``.gdignore``
   folder, copied back to the workspace.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import time
from pathlib import Path
from typing import Any

import anyio

from ..naming import GODOT_IMPORT_ROOT
from .base import AdapterError, CallFn, StageContext, has_tool, new_tools_enabled

CH_RED, CH_GREEN, CH_BLUE = 0, 1, 2  # BaseMaterial3D.TextureChannel


def res_dir(asset_id: str) -> str:
    return f"{GODOT_IMPORT_ROOT}/{asset_id}"


def res_to_fs(project_dir: Path, res: str) -> Path:
    assert res.startswith("res://")
    return project_dir / res[len("res://"):]


def material_tres(maps_res: dict[str, str]) -> str:
    """StandardMaterial3D in Godot 4 text resource format, ORM = R:AO G:Rough B:Metal."""
    ids: dict[str, str] = {}
    ext = []
    for i, key in enumerate([k for k in ("BaseColor", "Normal", "ORM", "Emissive") if k in maps_res], 1):
        ids[key] = str(i)
        ext.append(f'[ext_resource type="Texture2D" path="{maps_res[key]}" id="{i}"]')
    lines = [f"[gd_resource type=\"StandardMaterial3D\" load_steps={len(ext) + 1} format=3]", ""]
    lines += ext + ["", "[resource]", 'resource_name = "kilnyard_material"']
    if "BaseColor" in ids:
        lines.append(f'albedo_texture = ExtResource("{ids["BaseColor"]}")')
    if "ORM" in ids:
        o = ids["ORM"]
        lines += [
            "metallic = 1.0",
            f'metallic_texture = ExtResource("{o}")',
            f"metallic_texture_channel = {CH_BLUE}",
            "roughness = 1.0",
            f'roughness_texture = ExtResource("{o}")',
            f"roughness_texture_channel = {CH_GREEN}",
            "ao_enabled = true",
            f'ao_texture = ExtResource("{o}")',
            f"ao_texture_channel = {CH_RED}",
        ]
    if "Normal" in ids:
        lines += ["normal_enabled = true", f'normal_texture = ExtResource("{ids["Normal"]}")']
    if "Emissive" in ids:
        lines += ["emission_enabled = true", f'emission_texture = ExtResource("{ids["Emissive"]}")']
    return "\n".join(lines) + "\n"


def _check_saved_material(path: Path, maps_res: dict[str, str], before: bytes) -> list[str]:
    """Problems with a StandardMaterial3D .tres saved by Godot (empty list = fine).
    Godot leaves out properties at their default (RED channel, metallic 0, ...)."""
    if not path.exists():
        return [f"{path.name} was not saved"]
    raw = path.read_bytes()
    if raw == before:
        return [f"{path.name} was not rewritten"]
    t = raw.decode("utf-8", errors="replace")
    probs = []

    def prop(name: str) -> str | None:
        m = re.search(rf"^{name}\s*=\s*(.+)$", t, re.M)
        return m.group(1).strip() if m else None

    if prop("metallic_texture_channel") != str(CH_BLUE):
        probs.append(f"metallic_texture_channel={prop('metallic_texture_channel')} (want {CH_BLUE})")
    if prop("roughness_texture_channel") != str(CH_GREEN):
        probs.append(f"roughness_texture_channel={prop('roughness_texture_channel')} (want {CH_GREEN})")
    if prop("ao_texture_channel") not in (None, str(CH_RED)):
        probs.append(f"ao_texture_channel={prop('ao_texture_channel')} (want {CH_RED})")
    if prop("ao_enabled") != "true":
        probs.append("ao_enabled is not true")
    try:
        if float(prop("metallic") or 0) <= 0:
            probs.append("metallic is 0, so the metallic map has no effect")
    except ValueError:
        probs.append(f"metallic={prop('metallic')}")
    for k in ("ORM", "BaseColor", "Normal"):
        if k in maps_res and maps_res[k] not in t:
            probs.append(f"{k} texture {maps_res[k]} not referenced")
    if "Normal" in maps_res and prop("normal_enabled") != "true":
        probs.append("normal_enabled is not true")
    return probs


def _imported(project_dir: Path, fs_file: Path, since: float) -> bool:
    """True when Godot has imported the current content of ``fs_file``.

    Godot keeps ``.godot/imported/<name>-<hash>.md5`` with ``source_md5="..."``.
    If that matches the file we just copied, the import is current - also when
    Godot skipped a re-import because the content did not change. Falls back to
    the file's mtime when the md5 file cannot be parsed."""
    imp = project_dir / ".godot" / "imported"
    want = hashlib.md5(fs_file.read_bytes()).hexdigest()
    for md5 in imp.glob(f"{fs_file.name}-*.md5"):
        try:
            text = md5.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        m = re.search(r'source_md5\s*=\s*"([0-9a-f]{32})"', text)
        if m:
            if m.group(1) == want:
                return True
        elif md5.stat().st_mtime >= since - 1:
            return True
    return False


class GodotProAdapter:
    app = "godot"
    supported = "Godot MCP Pro 1.19.0+ (1.18.x works the older way), Godot 4.4-4.7"
    relay_tools = [
        "get_scene_tree", "get_node_properties", "update_property", "add_node", "delete_node",
        "add_mesh_instance", "set_material_3d", "setup_lighting", "setup_environment", "setup_camera_3d",
        "get_editor_camera", "set_editor_camera", "get_editor_screenshot", "show_editor_dock", "open_scene", "save_scene",
        "get_editor_errors", "get_output_log", "execute_editor_script", "reload_project",
        "focus_node", "wait_for_import",
    ]
    guidance = (
        "Call stage_run('engine'): the hub copies the approved model and textures into the Godot "
        "project, waits for the import, builds the ORM material and a preview scene, and takes a "
        "screenshot. You may add light/camera with the godot tools before or after."
    )

    def __init__(self, name: str = "godot_pro", server: str = "godot_pro"):
        self.name = name
        self.server = server

    async def app_version(self, call: CallFn) -> str | None:
        for tool in ("get_project_info", "get_editor_info"):
            try:
                r = await call(tool, {}, purpose="app version", trusted=True)
                p = r.payload
                if isinstance(p, dict):
                    v = p.get("godot_version") or p.get("version") or p.get("engine_version")
                    if v:
                        return str(v) if not isinstance(v, dict) else v.get("string") or str(v)
            except Exception:  # noqa: BLE001
                continue
        return None

    async def wait_editor(self, call: CallFn, timeout: float = 60.0, ctx: StageContext | None = None) -> None:
        """Wait until the Godot editor plugin has connected to this server.

        The plugin polls ports 6505-6514 with a back-off of up to 30 s, so a
        freshly started server can be unconnected for a while (seen on the
        first real run, 2026-12-07). Newer MCP Pro has ``wait_for_editor``;
        otherwise (or if it fails) retry ``get_project_info``."""
        if (ctx is None or new_tools_enabled(ctx.options)) and await has_tool(call, "wait_for_editor"):
            try:
                r = await call("wait_for_editor", {"timeout_sec": timeout}, purpose="wait for editor",
                               trusted=True, timeout=timeout + 15)
                p = r.payload
                if not isinstance(p, dict) or p.get("connected", True):
                    return
                why = f"not connected: {p}"
            except Exception as e:  # noqa: BLE001
                why = str(e)
            if ctx is not None:
                ctx.notes.append(f"wait_for_editor did not work ({why[:200]}); retried get_project_info")
        deadline = time.monotonic() + timeout
        last = ""
        while True:
            try:
                await call("get_project_info", {}, purpose="wait for editor", trusted=True, timeout=15)
                return
            except Exception as e:  # noqa: BLE001
                last = str(e)
                if "not connected" not in last.lower() or time.monotonic() > deadline:
                    raise AdapterError(f"Godot editor is not reachable: {last}") from e
            await anyio.sleep(2)

    # --------------------------------------------------------- file side
    def target_dir(self, ctx: StageContext) -> Path:
        if ctx.project_dir is None:
            raise AdapterError("[godot] project_dir is not set in hub.toml")
        if not (ctx.project_dir / "project.godot").exists():
            raise AdapterError(f"{ctx.project_dir} is not a Godot project (no project.godot)")
        return res_to_fs(ctx.project_dir, res_dir(ctx.asset_id))

    def backup(self, ctx: StageContext, dest: Path) -> list[str]:
        """Copy what is in res://kilnyard/<asset>/ now (the checkpoint)."""
        src = self.target_dir(ctx)
        saved = []
        if src.exists():
            dest.mkdir(parents=True, exist_ok=True)
            for f in src.iterdir():
                if f.is_file() and not f.name.endswith(".import"):
                    shutil.copy2(f, dest / f.name)
                    saved.append(f.name)
        return saved

    def restore_files(self, ctx: StageContext, backup: Path) -> None:
        dst = self.target_dir(ctx)
        dst.mkdir(parents=True, exist_ok=True)
        if backup.exists():
            for f in backup.iterdir():
                shutil.copy2(f, dst / f.name)

    def place_files(self, ctx: StageContext, glb: Path, maps: dict[str, Path]) -> dict[str, Any]:
        dst = self.target_dir(ctx)
        dst.mkdir(parents=True, exist_ok=True)
        rd = res_dir(ctx.asset_id)
        copied: list[Path] = []
        g = dst / f"{ctx.asset_id}.glb"
        shutil.copyfile(glb, g)
        copied.append(g)
        maps_res: dict[str, str] = {}
        for k, p in maps.items():
            t = dst / f"{ctx.asset_id}_{k}.png"
            shutil.copyfile(p, t)
            copied.append(t)
            maps_res[k] = f"{rd}/{t.name}"
        mat = dst / f"{ctx.asset_id}_mat.tres"
        mat.write_text(material_tres(maps_res), encoding="utf-8")
        shots = res_to_fs(ctx.project_dir, f"{GODOT_IMPORT_ROOT}/.hub_screens")  # type: ignore[arg-type]
        shots.mkdir(parents=True, exist_ok=True)
        (shots / ".gdignore").touch()
        return {"glb_res": f"{rd}/{g.name}", "material_res": f"{rd}/{mat.name}", "maps_res": maps_res,
                "copied": copied, "material_file": mat}

    # ------------------------------------------------------- editor side
    async def wait_import(self, call: CallFn, ctx: StageContext, files: list[Path], since: float) -> dict[str, Any]:
        timeout = float(ctx.options.get("import_timeout", 120))
        if new_tools_enabled(ctx.options) and await has_tool(call, "wait_for_import"):
            rd = res_dir(ctx.asset_id)
            paths = [f"{rd}/{f.name}" for f in files]
            try:
                r = await call("wait_for_import", {"paths": paths, "timeout_sec": timeout},
                               purpose="wait for import", trusted=True, timeout=timeout + 30)
                p = r.payload if isinstance(r.payload, dict) else {}
                # Trust it, but check the files ourselves too (md5 Godot recorded == copied file).
                ours = [f.name for f in files if not _imported(ctx.project_dir, f, since)]  # type: ignore[arg-type]
                if p.get("all_imported") and not ours:
                    return {"imported": [f.name for f in files], "method": "wait_for_import",
                            "waited_ms": p.get("waited_ms")}
                why = f"all_imported={p.get('all_imported')}, not current by md5: {ours}"
            except Exception as e:  # noqa: BLE001
                why = str(e)
            ctx.notes.append(f"wait_for_import did not work ({why[:300]}); waited on .godot/imported instead")
        await call("reload_project", {}, purpose="rescan filesystem", trusted=True)
        deadline = time.monotonic() + timeout
        pending = list(files)
        rescans = 1
        while pending and time.monotonic() < deadline:
            pending = [f for f in pending if not _imported(ctx.project_dir, f, since)]  # type: ignore[arg-type]
            if pending:
                await anyio.sleep(0.5)
                if time.monotonic() > deadline - timeout / 2 and rescans == 1:
                    await call("reload_project", {}, purpose="rescan filesystem (again)", trusted=True)
                    rescans += 1
        if pending:
            raise AdapterError(
                f"Godot did not import {[p.name for p in pending]} within {timeout:.0f}s "
                "(is the editor open on this project with Godot MCP Pro connected?)")
        return {"imported": [f.name for f in files], "rescans": rescans, "method": "md5 polling"}

    async def build_scene(self, call: CallFn, ctx: StageContext, placed: dict[str, Any]) -> dict[str, Any]:
        rd = res_dir(ctx.asset_id)
        scene = f"{rd}/{ctx.asset_id}_preview.tscn"
        node = ctx.asset_id
        reuse = False
        try:
            await call("create_scene", {"path": scene, "root_type": "Node3D",
                                        "root_name": f"{ctx.asset_id.title().replace('-', '').replace('_', '')}Preview",
                                        "force": True}, purpose="preview scene", trusted=True)
        except Exception as e:  # noqa: BLE001
            # MCP Pro refuses to overwrite a scene that is open in the editor (seen on the
            # real run, 2026-12-07). Reuse it and replace the model node instead.
            if "open scene" not in str(e).lower():
                raise
            reuse = True
        await call("open_scene", {"path": scene}, purpose="open preview scene", trusted=True)
        if reuse:
            try:
                await call("delete_node", {"node_path": node}, purpose="remove previous model", trusted=True)
            except Exception:  # noqa: BLE001 - node may not be there
                pass
        await call("add_mesh_instance", {"mesh_file": placed["glb_res"], "name": node},
                   purpose="place model", trusted=True)
        method = None
        if new_tools_enabled(ctx.options) and await self._material_via_tool(call, ctx, placed, node):
            method = "set_material_3d"
        if method is None:
            # Fallback: the .tres the hub wrote, assigned with a load()-only editor script.
            placed["material_file"].write_text(material_tres(placed["maps_res"]), encoding="utf-8")
            code = (
                "var root = EditorInterface.get_edited_scene_root()\n"
                f"var n = root.get_node_or_null(\"{node}\")\n"
                "if n == null:\n"
                f"\t_mcp_print(\"missing node {node}\")\n"
                "else:\n"
                f"\tn.material_override = ResourceLoader.load(\"{placed['material_res']}\", \"\", "
                "ResourceLoader.CACHE_MODE_REPLACE)\n"
                "\t_mcp_print(\"material set\")\n"
            )
            r = await call("execute_editor_script", {"code": code}, purpose="assign ORM material", trusted=True)
            if "missing node" in " ".join(r.texts):
                raise AdapterError(f"node {node} not found in the preview scene")
            method = "hub .tres + editor script"
        await call("save_scene", {"path": scene}, purpose="save preview scene", trusted=True)
        return {"scene_res": scene, "node": node, "reused_open_scene": reuse, "material_method": method,
                "material_file": placed["material_file"]}

    async def _material_via_tool(self, call: CallFn, ctx: StageContext, placed: dict[str, Any], node: str) -> bool:
        """set_material_3d(orm_texture, target='override', save_path) of newer MCP Pro.
        Checks the saved .tres; False (and a note) if anything is off."""
        maps = placed["maps_res"]
        if "ORM" not in maps or not await has_tool(call, "set_material_3d"):
            return False
        args: dict[str, Any] = {"node_path": node, "orm_texture": maps["ORM"], "target": "override",
                                "save_path": placed["material_res"]}
        if "BaseColor" in maps:
            args["albedo_texture"] = maps["BaseColor"]
        if "Normal" in maps:
            args["normal_texture"] = maps["Normal"]
        if "Emissive" in maps:
            args["emission_texture"] = maps["Emissive"]
        before = placed["material_file"].read_bytes() if placed["material_file"].exists() else b""
        try:
            r = await call("set_material_3d", args, purpose="ORM material", trusted=True)
            p = r.payload if isinstance(r.payload, dict) else {}
            if p.get("missing_textures"):
                raise AdapterError(f"missing_textures {p['missing_textures']}")
            problems = _check_saved_material(placed["material_file"], maps, before)
            if problems:
                raise AdapterError("; ".join(problems))
            return True
        except Exception as e:  # noqa: BLE001
            ctx.notes.append(f"set_material_3d did not give the expected material ({str(e)[:300]}); "
                             "used the hub's own .tres")
            return False

    async def screenshot(self, call: CallFn, ctx: StageContext, path: Path) -> Path | None:
        name = f"{ctx.asset_id}_v{ctx.version}.png"
        res = f"{GODOT_IMPORT_ROOT}/.hub_screens/{name}"
        fs = res_to_fs(ctx.project_dir, res)  # type: ignore[arg-type]
        if new_tools_enabled(ctx.options) and await has_tool(call, "focus_node"):
            try:
                await call("focus_node", {"node_path": ctx.asset_id,
                                          "view": ctx.options.get("view", "three_quarter"),
                                          "fill": float(ctx.options.get("fill", 0.8))},
                           purpose="frame the model", trusted=True)
                if fs.exists():
                    fs.unlink()
                await call("get_editor_screenshot", {"save_path": res, "source": "viewport_3d"},
                           purpose="3D viewport screenshot", trusted=True, timeout=90)
                if fs.exists():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(fs, path)
                    return path
                why = "no file written"
            except Exception as e:  # noqa: BLE001
                why = str(e)
            ctx.notes.append(f"focus_node / viewport_3d screenshot did not work ({why[:200]}); "
                             "took the whole editor instead")
        try:
            await call("show_editor_dock", {"name": "3D"}, purpose="show 3D view", trusted=True)
        except Exception:  # noqa: BLE001 - older plugin
            pass
        if fs.exists():
            fs.unlink()
        await call("get_editor_screenshot", {"save_path": res}, purpose="editor screenshot", trusted=True)
        if not fs.exists():
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(fs, path)
        return path
