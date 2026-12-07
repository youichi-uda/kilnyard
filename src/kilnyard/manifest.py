"""Work folder + manifest.json for one asset.

Layout (PROPOSAL §8)::

    <workspace>/<asset-id>/
        manifest.json
        00-brief/brief.md
        10-model/v1/ v2/ ...
        20-texture/v1/ ...
        30-review/            (review sheet)
        40-engine/v1/ ...

Rules
- A redo never deletes the previous version: each run of a stage gets its own
  ``vN`` folder.
- The next stage takes only *files* written by the previous approved version
  as input. Their sha256 is recorded, so a file changed behind the hub's back is
  detected (``verify()`` / ``approved_output()``).
- ``manifest.json`` is written atomically (temp file in the same folder, fsync,
  ``os.replace``), so a crash leaves either the old or the new manifest, never a
  half-written one, and the hub can resume from it.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any

from .naming import MANIFEST_FILENAME, MANIFEST_SCHEMA

# Stage order for pipeline A. "review" (the sheet) is produced, not run.
STAGES: tuple[str, ...] = ("model", "texture", "engine")
STAGE_DIRS: dict[str, str] = {
    "brief": "00-brief",
    "model": "10-model",
    "texture": "20-texture",
    "review": "30-review",
    "engine": "40-engine",
}

# Status values (PROPOSAL §8: 未実行・実行中・確認待ち・承認・差し戻し・失敗)
PENDING = "pending"
RUNNING = "running"
AWAITING_REVIEW = "awaiting_review"
APPROVED = "approved"
REVISED = "revised"      # a version that was sent back; a newer version exists
FAILED = "failed"
STALE = "stale"          # approved/awaiting, but an upstream stage was revised since
STATUSES = (PENDING, RUNNING, AWAITING_REVIEW, APPROVED, REVISED, FAILED, STALE)

DEFAULT_CONVENTIONS = {
    "units": "meter",
    "up_axis": "Y",            # glTF is Y-up by definition
    "normal_map": "OpenGL",    # Godot / glTF convention
    "model_format": "glb",     # source of truth; FBX is a side output for Painter
    "texture_names": ["BaseColor", "Normal", "ORM", "Emissive", "Opacity"],
    "orm_packing": {"R": "AO", "G": "Roughness", "B": "Metallic"},
}

_ASSET_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class ManifestError(Exception):
    """Invalid operation on the manifest (wrong order, unknown stage, ...)."""


def now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def sha256_file(path: str | os.PathLike[str], chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def slugify(text: str, fallback: str = "asset") -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (s[:40].strip("-") or fallback)


class Manifest:
    """In-memory manifest bound to an asset folder. Call ``save()`` after edits
    (the mutating helpers below save for you)."""

    def __init__(self, asset_dir: Path, data: dict[str, Any]):
        self.asset_dir = Path(asset_dir)
        self.data = data
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ io
    @property
    def path(self) -> Path:
        return self.asset_dir / MANIFEST_FILENAME

    @classmethod
    def create(
        cls,
        workspace: str | os.PathLike[str],
        asset_id: str,
        brief: str,
        target_engine: str = "godot",
        conventions: dict[str, Any] | None = None,
    ) -> "Manifest":
        if not _ASSET_ID_RE.match(asset_id):
            raise ManifestError(
                f"asset_id must match {_ASSET_ID_RE.pattern!r}, got {asset_id!r}")
        asset_dir = Path(workspace) / asset_id
        if (asset_dir / MANIFEST_FILENAME).exists():
            raise ManifestError(f"asset {asset_id!r} already exists in {workspace}")
        for d in STAGE_DIRS.values():
            (asset_dir / d).mkdir(parents=True, exist_ok=True)
        brief_path = asset_dir / STAGE_DIRS["brief"] / "brief.md"
        atomic_write_text(brief_path, brief.rstrip() + "\n")
        ts = now_iso()
        data: dict[str, Any] = {
            "schema": MANIFEST_SCHEMA,
            "asset_id": asset_id,
            "brief": brief,
            "target_engine": target_engine,
            "created_at": ts,
            "updated_at": ts,
            "conventions": {**DEFAULT_CONVENTIONS, **(conventions or {})},
            "brief_file": {"path": _rel(asset_dir, brief_path), "sha256": sha256_file(brief_path)},
            "stages": {s: {"status": PENDING, "current_version": 0, "versions": []} for s in STAGES},
            "review_sheet": None,
            "log": [],
        }
        m = cls(asset_dir, data)
        m.save()
        return m

    @classmethod
    def load(cls, asset_dir: str | os.PathLike[str]) -> "Manifest":
        asset_dir = Path(asset_dir)
        p = asset_dir / MANIFEST_FILENAME
        if not p.exists():
            raise ManifestError(f"no manifest at {p}")
        data = json.loads(p.read_text(encoding="utf-8"))
        if data.get("schema") != MANIFEST_SCHEMA:
            raise ManifestError(f"unsupported manifest schema {data.get('schema')!r}")
        return cls(asset_dir, data)

    def save(self) -> None:
        with self._lock:
            self.data["updated_at"] = now_iso()
            atomic_write_text(self.path, json.dumps(self.data, ensure_ascii=False, indent=2) + "\n")

    # -------------------------------------------------------------- helpers
    @property
    def asset_id(self) -> str:
        return self.data["asset_id"]

    def stage(self, name: str) -> dict[str, Any]:
        if name not in self.data["stages"]:
            raise ManifestError(f"unknown stage {name!r}; stages are {list(STAGES)}")
        return self.data["stages"][name]

    def current(self, name: str) -> dict[str, Any] | None:
        st = self.stage(name)
        if st["current_version"] == 0:
            return None
        return st["versions"][st["current_version"] - 1]

    def require_current(self, name: str) -> dict[str, Any]:
        v = self.current(name)
        if v is None:
            raise ManifestError(f"stage {name!r} has not been started")
        return v

    def status(self, name: str) -> str:
        return self.stage(name)["status"]

    def version_dir(self, name: str, version: int | None = None) -> Path:
        st = self.stage(name)
        n = version or st["current_version"]
        if n < 1:
            raise ManifestError(f"stage {name!r} has no version yet")
        return self.asset_dir / STAGE_DIRS[name] / f"v{n}"

    def abspath(self, rel: str) -> Path:
        return self.asset_dir / rel

    def rel(self, path: str | os.PathLike[str]) -> str:
        return _rel(self.asset_dir, Path(path))

    def _set_status(self, name: str, status: str) -> None:
        assert status in STATUSES, status
        st = self.stage(name)
        st["status"] = status
        v = self.current(name)
        if v is not None:
            v["status"] = status

    # ------------------------------------------------------------ lifecycle
    def upstream_ok(self, name: str) -> None:
        idx = STAGES.index(name)
        for prev in STAGES[:idx]:
            if self.status(prev) != APPROVED:
                raise ManifestError(
                    f"stage {name!r} needs {prev!r} approved first (it is {self.status(prev)!r})")

    def begin_version(self, name: str, adapter: dict[str, Any] | None = None) -> dict[str, Any]:
        """Start the first version of a stage (or a new one after a failure /
        stale upstream). Use ``revise()`` to redo after human feedback."""
        with self._lock:
            self.upstream_ok(name)
            st = self.stage(name)
            if st["status"] in (RUNNING, AWAITING_REVIEW):
                raise ManifestError(
                    f"stage {name!r} is {st['status']!r}; approve it or use stage_revise")
            if st["status"] == APPROVED:
                raise ManifestError(
                    f"stage {name!r} is already approved; use stage_revise to redo it")
            prev = self.current(name)
            if prev is not None and prev["status"] in (FAILED, STALE):
                prev["status"] = REVISED if prev["status"] == STALE else FAILED
            v = self._new_version(name, adapter, reason="start" if prev is None else "restart")
            self.save()
            return v

    def _new_version(self, name: str, adapter: dict[str, Any] | None, reason: str,
                     based_on: int | None = None) -> dict[str, Any]:
        st = self.stage(name)
        n = st["current_version"] + 1
        d = self.asset_dir / STAGE_DIRS[name] / f"v{n}"
        d.mkdir(parents=True, exist_ok=True)
        v = {
            "version": n,
            "status": RUNNING,
            "reason": reason,
            "based_on": based_on,
            "dir": _rel(self.asset_dir, d),
            "started_at": now_iso(),
            "finished_at": None,
            "adapter": adapter or {},
            "inputs": [],
            "outputs": [],
            "checkpoints": {},
            "checks": [],
            "images": [],
            "notes": [],
            "approval": None,
            "error": None,
        }
        st["versions"].append(v)
        st["current_version"] = n
        st["status"] = RUNNING
        return v

    def revise(self, name: str, note: str, adapter: dict[str, Any] | None = None) -> dict[str, Any]:
        """Human sends a stage back. The current version is kept (status
        ``revised``) and a new version starts. Downstream stages that already
        ran become ``stale``."""
        with self._lock:
            self.upstream_ok(name)
            cur = self.require_current(name)
            if cur["status"] == RUNNING:
                raise ManifestError(
                    f"stage {name!r} v{cur['version']} is still running; run stage_run first")
            cur["notes"].append({"at": now_iso(), "by": "human", "kind": "revise", "text": note})
            cur["status"] = REVISED
            v = self._new_version(name, adapter or cur.get("adapter"), reason="revise",
                                  based_on=cur["version"])
            v["notes"].append({"at": now_iso(), "by": "human", "kind": "request", "text": note})
            self._mark_downstream_stale(name)
            self.save()
            return v

    def _mark_downstream_stale(self, name: str) -> None:
        for later in STAGES[STAGES.index(name) + 1:]:
            st = self.stage(later)
            if st["status"] in (APPROVED, AWAITING_REVIEW, RUNNING):
                self._set_status(later, STALE)

    def finish_run(self, name: str) -> dict[str, Any]:
        with self._lock:
            v = self.require_current(name)
            if v["status"] != RUNNING:
                raise ManifestError(f"stage {name!r} is {v['status']!r}, not running")
            v["finished_at"] = now_iso()
            self._set_status(name, AWAITING_REVIEW)
            self.save()
            return v

    def fail(self, name: str, error: str) -> None:
        with self._lock:
            v = self.current(name)
            if v is not None:
                v["error"] = error
                v["finished_at"] = now_iso()
            self._set_status(name, FAILED)
            self.save()

    def approve(self, name: str, comment: str = "", by: str = "human") -> dict[str, Any]:
        with self._lock:
            v = self.require_current(name)
            if v["status"] != AWAITING_REVIEW:
                raise ManifestError(
                    f"only a stage awaiting review can be approved; {name!r} is {v['status']!r}")
            problems = self.verify(name)
            if problems:
                raise ManifestError(
                    "outputs changed since the run; re-run the stage. " + "; ".join(problems))
            v["approval"] = {"at": now_iso(), "by": by, "comment": comment}
            if comment:
                v["notes"].append({"at": now_iso(), "by": by, "kind": "approve", "text": comment})
            self._set_status(name, APPROVED)
            self.save()
            return v

    # ----------------------------------------------------- files & records
    def _file_record(self, role: str, path: Path, **extra: Any) -> dict[str, Any]:
        path = Path(path)
        if not path.exists():
            raise ManifestError(f"file for {role!r} does not exist: {path}")
        rec = {"role": role, "path": self.rel(path), "sha256": sha256_file(path),
               "bytes": path.stat().st_size}
        rec.update(extra)
        return rec

    def add_output(self, name: str, role: str, path: Path, **extra: Any) -> dict[str, Any]:
        v = self.require_current(name)
        rec = self._file_record(role, path, **extra)
        v["outputs"] = [o for o in v["outputs"] if o["role"] != role] + [rec]
        self.save()
        return rec

    def add_input(self, name: str, role: str, path: Path, from_stage: str | None = None,
                  from_version: int | None = None) -> dict[str, Any]:
        v = self.require_current(name)
        rec = self._file_record(role, path, from_stage=from_stage, from_version=from_version)
        v["inputs"] = [i for i in v["inputs"] if i["role"] != role] + [rec]
        self.save()
        return rec

    def add_checkpoint(self, name: str, label: str, path: Path, app: str) -> dict[str, Any]:
        v = self.require_current(name)
        rec = self._file_record(label, path, app=app, at=now_iso())
        v["checkpoints"][label] = rec
        self.save()
        return rec

    def add_image(self, name: str, label: str, path: Path) -> dict[str, Any]:
        v = self.require_current(name)
        rec = self._file_record(label, path)
        v["images"] = [i for i in v["images"] if i["role"] != label] + [rec]
        self.save()
        return rec

    def set_checks(self, name: str, results: list[dict[str, Any]]) -> None:
        v = self.require_current(name)
        v["checks"] = results
        self.save()

    def add_note(self, name: str, text: str, by: str = "ai", kind: str = "note") -> None:
        v = self.require_current(name)
        v["notes"].append({"at": now_iso(), "by": by, "kind": kind, "text": text})
        self.save()

    def output(self, name: str, role: str, version: int | None = None) -> dict[str, Any] | None:
        st = self.stage(name)
        n = version or st["current_version"]
        if n < 1:
            return None
        for o in st["versions"][n - 1]["outputs"]:
            if o["role"] == role:
                return o
        return None

    def approved_output(self, name: str, role: str) -> Path:
        """Path of an output of the approved version of ``name``, checked
        against its recorded sha256. This is the only way a later stage gets
        its input."""
        if self.status(name) != APPROVED:
            raise ManifestError(f"stage {name!r} is not approved")
        rec = self.output(name, role)
        if rec is None:
            raise ManifestError(f"approved {name!r} has no output {role!r}")
        p = self.abspath(rec["path"])
        if not p.exists():
            raise ManifestError(f"{rec['path']} is missing")
        if sha256_file(p) != rec["sha256"]:
            raise ManifestError(f"{rec['path']} changed after approval (sha256 mismatch)")
        return p

    def verify(self, name: str | None = None) -> list[str]:
        """Re-hash every recorded output/checkpoint; return a list of problems."""
        problems: list[str] = []
        names = [name] if name else list(STAGES)
        for n in names:
            for v in self.stage(n)["versions"]:
                recs = list(v["outputs"]) + list(v["checkpoints"].values())
                for rec in recs:
                    p = self.abspath(rec["path"])
                    if not p.exists():
                        problems.append(f"{n} v{v['version']}: missing {rec['path']}")
                    elif sha256_file(p) != rec["sha256"]:
                        problems.append(f"{n} v{v['version']}: sha256 mismatch {rec['path']}")
        return problems

    # ------------------------------------------------------------------ log
    def log_call(self, *, stage: str | None, app: str, tool: str, arguments: dict[str, Any],
                 ok: bool, duration_ms: int, error: str | None = None,
                 blocked: bool = False) -> None:
        with self._lock:
            v = self.current(stage) if stage in self.data["stages"] else None
            entry = {
                "at": now_iso(),
                "stage": stage,
                "version": v["version"] if v else None,
                "app": app,
                "tool": tool,
                "arguments": _truncate_args(arguments),
                "ok": ok,
                "blocked": blocked,
                "duration_ms": duration_ms,
            }
            if error:
                entry["error"] = error[:2000]
            self.data["log"].append(entry)
            self.save()

    def summary(self) -> dict[str, Any]:
        out: dict[str, Any] = {"asset_id": self.asset_id, "brief": self.data["brief"],
                               "target_engine": self.data["target_engine"], "stages": {}}
        for s in STAGES:
            st = self.stage(s)
            v = self.current(s)
            out["stages"][s] = {
                "status": st["status"],
                "version": st["current_version"],
                "checks": [
                    {"id": c["id"], "status": c["status"]} for c in (v["checks"] if v else [])
                ],
            }
        out["review_sheet"] = self.data.get("review_sheet")
        return out


def _rel(base: Path, p: Path) -> str:
    try:
        return Path(os.path.relpath(Path(p).resolve(), Path(base).resolve())).as_posix()
    except ValueError:  # different drive on Windows
        return Path(p).resolve().as_posix()


def _truncate_args(args: dict[str, Any], limit: int = 4000) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in args.items():
        if isinstance(v, str) and len(v) > limit:
            out[k] = v[:limit] + f"... [{len(v) - limit} chars truncated, sha256={hashlib.sha256(v.encode()).hexdigest()[:16]}]"
        else:
            out[k] = v
    return out
