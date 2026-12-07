"""Stage logic: begin / run / revise / approve, relay with guard, manifest logging.

The MCP server (server.py) is a thin layer over ``HubCore`` so the whole flow
can be tested without an MCP client.
"""

from __future__ import annotations

import shutil
import time
import zipfile
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

from . import manifest as M
from .adapters.base import AdapterError, StageContext
from .adapters.blender import BlenderOfficialAdapter, BlenderProAdapter
from .adapters.godot import GodotProAdapter
from .adapters.painter import PainterProAdapter
from .checks.mesh import check_orientation, check_poly_uv, result
from .checks.textures import check_textures, normalize_textures
from .children import CallResult, ChildError, ChildPool, ChildToolError
from .config import HubConfig
from .guard import Guard
from .manifest import Manifest, ManifestError, slugify
from .sheet import build_sheet

ADAPTERS = {
    "blender_pro": BlenderProAdapter,
    "blender_official": BlenderOfficialAdapter,
    "painter_pro": PainterProAdapter,
    "godot_pro": GodotProAdapter,
}
STAGE_APP = {"model": "blender", "texture": "painter", "engine": "godot"}


class HubError(Exception):
    pass


class HubCore:
    def __init__(self, cfg: HubConfig, pool: ChildPool):
        self.cfg = cfg
        self.pool = pool
        cfg.workspace.mkdir(parents=True, exist_ok=True)
        roots: list[Any] = [cfg.workspace]
        if cfg.godot_project_dir:
            roots.append(cfg.godot_project_dir)
        self.guard = Guard(roots, cfg.guard)
        self._manifests: dict[str, Manifest] = {}
        self.adapters = {}
        for stage, aname in cfg.stages.items():
            if aname not in ADAPTERS:
                raise HubError(f"unknown adapter {aname!r} for stage {stage!r}; known: {sorted(ADAPTERS)}")
            opts = cfg.adapter_options.get(aname, {})
            self.adapters[stage] = ADAPTERS[aname](name=aname, server=opts.get("server", aname))

    # ------------------------------------------------------------ manifests
    def manifest(self, asset_id: str) -> Manifest:
        m = self._manifests.get(asset_id)
        if m is None:
            m = Manifest.load(self.cfg.workspace / asset_id)
            self._manifests[asset_id] = m
        return m

    def list_assets(self) -> list[dict[str, Any]]:
        out = []
        for d in sorted(self.cfg.workspace.iterdir()) if self.cfg.workspace.exists() else []:
            if (d / "manifest.json").exists():
                try:
                    out.append(self.manifest(d.name).summary())
                except ManifestError as e:
                    out.append({"asset_id": d.name, "error": str(e)})
        return out

    # ---------------------------------------------------------------- calls
    def _caller(self, m: Manifest, stage: str):
        adapter = self.adapters[stage]

        async def call(tool: str, arguments: dict[str, Any], *, purpose: str = "", trusted: bool = False,
                       timeout: float | None = None) -> CallResult:
            t0 = time.monotonic()
            if not trusted:
                v = self.guard.check_tool_call(adapter.server, tool, arguments)
                if not v.allowed:
                    m.log_call(stage=stage, app=adapter.app, tool=tool, arguments=arguments, ok=False,
                               duration_ms=0, error=v.message(), blocked=True)
                    raise HubError(v.message())
            try:
                child = await self.pool.get(adapter.server)
                r = await child.call(tool, arguments, timeout=timeout)
            except (ChildToolError, ChildError, TimeoutError) as e:
                m.log_call(stage=stage, app=adapter.app, tool=tool, arguments=arguments, ok=False,
                           duration_ms=int((time.monotonic() - t0) * 1000), error=str(e) or repr(e))
                raise
            entry_args = dict(arguments)
            if purpose:
                entry_args["_hub_purpose"] = purpose
            m.log_call(stage=stage, app=adapter.app, tool=tool, arguments=entry_args, ok=True,
                       duration_ms=r.duration_ms)
            return r

        async def has_tool(name: str) -> bool:
            child = await self.pool.get(adapter.server)
            return name in child.tools

        call.has_tool = has_tool  # type: ignore[attr-defined]
        return call

    async def _adapter_record(self, m: Manifest, stage: str) -> dict[str, Any]:
        a = self.adapters[stage]
        call = self._caller(m, stage)
        child = await self.pool.get(a.server)
        return {"name": a.name, "server": a.server, "app": a.app, "server_info": child.server_info,
                "app_version": await a.app_version(call), "supported": a.supported}

    def _ctx(self, m: Manifest, stage: str, params: dict[str, Any] | None = None) -> StageContext:
        v = m.require_current(stage)
        return StageContext(asset_id=m.asset_id, version=v["version"], version_dir=m.version_dir(stage),
                            params=params or {}, options=self.cfg.adapter_options.get(self.adapters[stage].name, {}),
                            project_dir=self.cfg.godot_project_dir)

    # ------------------------------------------------------------ pipeline
    def pipeline_start(self, brief: str, target_engine: str = "godot", asset_id: str | None = None) -> dict[str, Any]:
        if target_engine != "godot":
            raise HubError("v0.1 supports target_engine='godot' only (Unreal/Unity are planned for v0.2/v0.3)")
        if not asset_id:
            base = slugify(brief)
            asset_id, n = base, 2
            while (self.cfg.workspace / asset_id).exists():
                asset_id = f"{base}-{n}"
                n += 1
        m = Manifest.create(self.cfg.workspace, asset_id, brief, target_engine)
        self._manifests[asset_id] = m
        return {"asset_id": asset_id, "workspace": str(m.asset_dir),
                "next": "stage_begin(asset_id, 'model')",
                "stages": {s: self.adapters[s].name for s in M.STAGES}}

    def status(self, asset_id: str | None = None) -> Any:
        if asset_id is None:
            return {"workspace": str(self.cfg.workspace), "assets": self.list_assets(),
                    "servers": self.pool.status(), "stages": {s: a.name for s, a in self.adapters.items()}}
        m = self.manifest(asset_id)
        s = m.summary()
        s["next"] = self._next_step(m)
        return s

    def _next_step(self, m: Manifest) -> str:
        for s in M.STAGES:
            st = m.status(s)
            if st in (M.PENDING, M.FAILED, M.STALE):
                return f"stage_begin('{m.asset_id}', '{s}')"
            if st == M.RUNNING:
                return f"work with hub_call, then stage_run('{m.asset_id}', '{s}', ...)"
            if st == M.AWAITING_REVIEW:
                return (f"stage_review('{m.asset_id}', '{s}'); then the human approves "
                        f"(stage_approve) or asks for changes (stage_revise)")
        return f"all stages approved - review_sheet('{m.asset_id}')"

    async def stage_begin(self, asset_id: str, stage: str) -> dict[str, Any]:
        m = self.manifest(asset_id)
        a = self.adapters.get(stage)
        if a is None:
            raise HubError(f"unknown stage {stage!r}")
        if m.status(stage) == M.RUNNING:  # idempotent: e.g. after stage_revise
            return self._begin_info(m, stage, already=True)
        try:
            m.begin_version(stage)
        except ManifestError as e:
            raise HubError(str(e)) from e
        v = m.require_current(stage)
        try:
            v["adapter"] = await self._adapter_record(m, stage)
            m.save()
            call = self._caller(m, stage)
            ctx = self._ctx(m, stage)
            if stage == "model":
                cp = ctx.version_dir / "start.blend"
                await a.checkpoint(call, cp)
                m.add_checkpoint(stage, "start", cp, a.app)
            elif stage == "texture":
                fbx = m.approved_output("model", "fbx")
                m.add_input(stage, "fbx", fbx, "model", m.stage("model")["current_version"])
                cp = ctx.version_dir / "start.spp"
                info = await a.setup(call, ctx, fbx, cp)
                m.add_checkpoint(stage, "start", cp, a.app)
                m.add_note(stage, f"project created and baked at {info['resolution']}px", by="hub")
            elif stage == "engine":
                glb = m.approved_output("model", "glb")
                m.add_input(stage, "glb", glb, "model", m.stage("model")["current_version"])
                for k in ("BaseColor", "Normal", "ORM", "Emissive"):
                    if m.output("texture", f"tex.{k}"):
                        m.add_input(stage, f"tex.{k}", m.approved_output("texture", f"tex.{k}"),
                                    "texture", m.stage("texture")["current_version"])
                self._engine_checkpoint(m, ctx)
        except (AdapterError, ChildError, ChildToolError, ManifestError, TimeoutError, HubError) as e:
            m.fail(stage, f"stage_begin: {e}")
            raise HubError(f"stage_begin({stage}) failed: {e}") from e
        return self._begin_info(m, stage)

    def _engine_checkpoint(self, m: Manifest, ctx: StageContext) -> None:
        a = self.adapters["engine"]
        tmp = ctx.version_dir / "_backup"
        saved = a.backup(ctx, tmp)
        z = ctx.version_dir / "start_backup.zip"
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            for name in saved:
                zf.write(tmp / name, name)
        shutil.rmtree(tmp, ignore_errors=True)
        m.add_checkpoint("engine", "start", z, "godot")

    def _begin_info(self, m: Manifest, stage: str, already: bool = False) -> dict[str, Any]:
        a = self.adapters[stage]
        v = m.require_current(stage)
        return {"asset_id": m.asset_id, "stage": stage, "version": v["version"],
                "status": m.status(stage), "already_running": already,
                "guidance": a.guidance,
                "brief": m.data["brief"],
                "human_notes": [n["text"] for n in v["notes"] if n.get("by") == "human"],
                "relay": f"hub_tools('{m.asset_id}', '{stage}') lists the {a.app} tools you may call with hub_call",
                "conventions": m.data["conventions"]}

    async def stage_run(self, asset_id: str, stage: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        m = self.manifest(asset_id)
        if m.status(stage) != M.RUNNING:
            raise HubError(f"stage {stage!r} is {m.status(stage)!r}; call stage_begin (or stage_revise) first")
        params = params or {}
        a = self.adapters[stage]
        call = self._caller(m, stage)
        ctx = self._ctx(m, stage, params)
        chk = self.cfg.checks
        try:
            if stage == "model":
                obj = params.get("object") or params.get("object_name")
                if not obj:
                    raise HubError("stage_run('model') needs params={'object': '<mesh object name>'}")
                exp = await a.export(call, ctx, obj)
                m.add_output(stage, "glb", exp["glb"], format="glTF 2.0 binary", up_axis="Y", units="m")
                m.add_output(stage, "fbx", exp["fbx"], format="FBX", purpose="Painter input")
                try:
                    await a.frame(call, obj)
                except (AdapterError, ChildToolError) as e:  # a badly framed image is not fatal
                    m.add_note(stage, f"could not frame the view: {e}", by="hub")
                shot = await a.screenshot(call, ctx.version_dir / "viewport.png")
                m.add_image(stage, "viewport", shot)
                cp = ctx.version_dir / "result.blend"
                await a.checkpoint(call, cp)
                m.add_checkpoint(stage, "result", cp, a.app)
                checks = check_poly_uv(exp["glb"], chk) + check_orientation(exp["glb"], chk)
                checks.append(result("app.export_info", "pass", "values reported by Blender", **(exp["info"] or {})))
            elif stage == "texture":
                cp = ctx.version_dir / "result.spp"
                await a.checkpoint(call, cp)
                m.add_checkpoint(stage, "result", cp, a.app)
                exp = await a.export(call, ctx)
                rep = exp.get("reported") or {}
                info = normalize_textures(exp["files"], ctx.version_dir / "textures", asset_id, exp.get("preset"),
                                          normal_format=rep.get("normal_format"))
                if rep.get("normal_format") or rep.get("packed_orm") is not None:
                    info["reported"] = {k: v for k, v in rep.items() if v is not None}
                    if rep.get("packed_orm") is False and "ORM" in info["maps"]:
                        m.add_note(stage, "Painter reported no packed ORM, but an ORM map was found", by="hub")
                for k, p in info["maps"].items():
                    m.add_output(stage, f"tex.{k}", Path(p), map=k,
                                 convention="OpenGL" if k == "Normal" else None,
                                 packing=m.data["conventions"]["orm_packing"] if k == "ORM" else None)
                m.add_note(stage, f"Painter preset: {exp.get('preset')}", by="hub")
                shot = await a.preview(call, ctx.version_dir / "painter_preview.png", ctx)
                if shot:
                    m.add_image(stage, "painter_preview", shot)
                else:
                    m.add_note(stage, "Painter preview image could not be taken", by="hub")
                checks = check_textures(info["maps"], chk, asset_id, info)
            elif stage == "engine":
                glb = m.approved_output("model", "glb")
                maps = {k: m.approved_output("texture", f"tex.{k}") for k in ("BaseColor", "Normal", "ORM", "Emissive")
                        if m.output("texture", f"tex.{k}")}
                await a.wait_editor(call, float(ctx.options.get("connect_timeout", 60)), ctx)
                since = time.time()
                placed = a.place_files(ctx, glb, maps)
                imp = await a.wait_import(call, ctx, placed["copied"], since)
                scene = await a.build_scene(call, ctx, placed)
                placed["material_file"] = scene.pop("material_file", placed["material_file"])
                rec_mat = ctx.version_dir / placed["material_file"].name
                shutil.copyfile(placed["material_file"], rec_mat)
                m.add_output(stage, "material", rec_mat, res_path=placed["material_res"])
                v = m.require_current(stage)
                v["engine"] = {"project_dir": str(ctx.project_dir), "glb_res": placed["glb_res"],
                               "material_res": placed["material_res"], "maps_res": placed["maps_res"],
                               "scene_res": scene["scene_res"], "imported": imp}
                m.save()
                shot = await a.screenshot(call, ctx, ctx.version_dir / "godot_editor.png")
                if shot:
                    m.add_image(stage, "godot_editor", shot)
                checks = [result("engine.import", "pass", f"imported {len(imp['imported'])} files", **imp),
                          result("engine.material", "pass",
                                 "StandardMaterial3D: albedo, normal (OpenGL), ORM R=AO G=Rough B=Metal",
                                 material=placed["material_res"], method=scene.get("material_method")),
                          result("engine.scene", "pass", f"preview scene {scene['scene_res']}", **scene)]
            else:
                raise HubError(f"unknown stage {stage!r}")
        except (AdapterError, ChildError, ChildToolError, ManifestError, TimeoutError, HubError) as e:
            for n in ctx.notes:
                m.add_note(stage, n, by="hub")
            m.fail(stage, f"stage_run: {e}")
            raise HubError(f"stage_run({stage}) failed: {e} - fix and call stage_begin('{asset_id}', '{stage}') "
                           "to start a new version") from e
        for n in ctx.notes:
            m.add_note(stage, n, by="hub")
        m.set_checks(stage, checks)
        m.finish_run(stage)
        return {"asset_id": asset_id, "stage": stage, "version": ctx.version, "status": m.status(stage),
                "checks": [{"id": c["id"], "status": c["status"], "message": c["message"]} for c in checks],
                **({"hub_notes": ctx.notes} if ctx.notes else {}),
                "next": f"stage_review('{asset_id}', '{stage}') and show it to the human"}

    def stage_review(self, asset_id: str, stage: str) -> dict[str, Any]:
        m = self.manifest(asset_id)
        v = m.require_current(stage)
        prev = None
        if v.get("based_on"):
            prev = m.stage(stage)["versions"][v["based_on"] - 1]
        def imgs(ver):
            return [str(m.abspath(i["path"])) for i in ver["images"]] if ver else []
        return {
            "asset_id": asset_id, "stage": stage, "version": v["version"], "status": v["status"],
            "checks": v["checks"],
            "notes": v["notes"],
            "outputs": [{"role": o["role"], "path": o["path"], "sha256": o["sha256"][:16]} for o in v["outputs"]],
            "images": imgs(v),
            "previous_version": prev["version"] if prev else None,
            "previous_images": imgs(prev),
            "previous_checks": prev["checks"] if prev else None,
            "ask_human": "Show the images and checks to the human. Approve only when the human says OK; "
                         "otherwise call stage_revise with their words.",
        }

    def stage_approve(self, asset_id: str, stage: str, comment: str = "", by: str = "human") -> dict[str, Any]:
        m = self.manifest(asset_id)
        m.approve(stage, comment, by=by)
        return {"asset_id": asset_id, "stage": stage, "status": m.status(stage), "next": self._next_step(m)}

    async def stage_revise(self, asset_id: str, stage: str, note: str, restore: str = "result") -> dict[str, Any]:
        if restore not in ("result", "start"):
            raise HubError("restore must be 'result' (edit the last version) or 'start' (redo from before it)")
        m = self.manifest(asset_id)
        cur = m.require_current(stage)
        src = cur["checkpoints"].get(restore)
        engine_noop = stage == "engine" and restore == "result"  # the files in Godot are the result
        if src is None and not engine_noop:
            raise HubError(f"{stage} v{cur['version']} has no {restore!r} checkpoint; available: {list(cur['checkpoints'])}")
        src_path = m.abspath(src["path"]) if src else None
        if src and M.sha256_file(src_path) != src["sha256"]:
            raise HubError(f"checkpoint {src['path']} changed on disk (sha256 mismatch); not restoring it")
        m.revise(stage, note)
        a = self.adapters[stage]
        call = self._caller(m, stage)
        ctx = self._ctx(m, stage)
        try:
            if stage == "model":
                await a.restore(call, src_path)
                cp = ctx.version_dir / "start.blend"
                await a.checkpoint(call, cp)
                m.add_checkpoint(stage, "start", cp, a.app)
            elif stage == "texture":
                cp = ctx.version_dir / "start.spp"
                await a.restore(call, src_path, cp)
                m.add_checkpoint(stage, "start", cp, a.app)
                for i in cur["inputs"]:
                    m.add_input(stage, i["role"], m.abspath(i["path"]), i.get("from_stage"), i.get("from_version"))
            elif stage == "engine":
                if restore == "start":
                    tgt = a.target_dir(ctx)
                    with zipfile.ZipFile(src_path) as zf:
                        zf.extractall(tgt)
                self._engine_checkpoint(m, ctx)
            if src:
                m.add_note(stage, f"restored {restore} checkpoint of v{cur['version']} ({src['path']})", by="hub")
        except (AdapterError, ChildError, ChildToolError, TimeoutError) as e:
            m.fail(stage, f"stage_revise: {e}")
            raise HubError(f"stage_revise({stage}) could not restore the checkpoint: {e}") from e
        return self._begin_info(m, stage)

    def build_review_sheet(self, asset_id: str) -> Path:
        m = self.manifest(asset_id)
        out = m.asset_dir / M.STAGE_DIRS["review"] / "sheet.png"
        build_sheet(m, out)
        m.data["review_sheet"] = {"path": m.rel(out), "sha256": M.sha256_file(out), "at": M.now_iso()}
        m.save()
        return out

    # ---------------------------------------------------------------- relay
    async def relay_tools(self, asset_id: str, stage: str) -> list[dict[str, Any]]:
        a = self.adapters[stage]
        child = await self.pool.get(a.server)
        await child.refresh_tools()
        out = []
        for t in child.tools.values():
            if any(fnmatch(t.name, p) for p in a.relay_tools):
                out.append({"name": t.name, "description": (t.description or "")[:300],
                            "input_schema": t.inputSchema})
        return out

    async def relay_call(self, asset_id: str, stage: str, tool: str, arguments: dict[str, Any]) -> CallResult:
        m = self.manifest(asset_id)
        a = self.adapters[stage]
        if m.status(stage) != M.RUNNING:
            raise HubError(f"{stage} is {m.status(stage)!r}; hub_call works only while the stage is running "
                           f"(stage_begin / stage_revise)")
        if not any(fnmatch(tool, p) for p in a.relay_tools):
            raise HubError(f"{a.app} tool {tool!r} is not relayed during {stage}; see hub_tools")
        return await self._caller(m, stage)(tool, arguments)
