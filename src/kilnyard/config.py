"""hub.toml loading.

Example (see examples/hub.example.toml)::

    workspace = "D:/hub-work"

    [stages]            # which adapter runs each stage
    model = "blender_pro"      # or "blender_official"
    texture = "painter_pro"
    engine = "godot_pro"

    [servers.blender_pro]      # how to start the child MCP server (stdio)
    command = "python"
    args = ["C:/tools/blender-mcp-pro/server/server.py"]
    env = { BLENDER_MCP_PRO_LICENSE = "${BLENDER_MCP_PRO_LICENSE}" }

``${VAR}`` in ``command``/``args``/``env``/``cwd`` is expanded from the hub's own
environment, so licence keys never have to be written into the file.
"""

from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover
    import tomli as tomllib  # type: ignore

from .naming import CONFIG_FILENAME, ENV_PREFIX

_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class ConfigError(Exception):
    pass


def expand(value: str, env: dict[str, str] | None = None) -> str:
    env = os.environ if env is None else env
    return _VAR_RE.sub(lambda m: env.get(m.group(1), ""), value)


@dataclass
class ServerConfig:
    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    cwd: str | None = None
    start_timeout: float = 60.0
    call_timeout: float = 600.0

    def resolved(self) -> "ServerConfig":
        return ServerConfig(
            name=self.name,
            command=expand(self.command),
            args=[expand(a) for a in self.args],
            env={k: expand(v) for k, v in self.env.items()},
            cwd=expand(self.cwd) if self.cwd else None,
            start_timeout=self.start_timeout,
            call_timeout=self.call_timeout,
        )


DEFAULT_STAGES = {"model": "blender_pro", "texture": "painter_pro", "engine": "godot_pro"}

DEFAULT_CHECKS: dict[str, Any] = {
    "max_triangles": 2000,
    "require_uv": True,
    "min_size_m": 0.05,          # bounding-box largest side, metres
    "max_size_m": 5.0,
    "texture_required": ["BaseColor", "Normal", "ORM"],
    "texture_max_px": 2048,
    "texture_min_px": 256,
    "outward_normal_ratio_min": 0.9,
}


@dataclass
class HubConfig:
    workspace: Path
    stages: dict[str, str]
    servers: dict[str, ServerConfig]
    godot_project_dir: Path | None = None
    checks: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_CHECKS))
    guard: dict[str, Any] = field(default_factory=dict)
    adapter_options: dict[str, dict[str, Any]] = field(default_factory=dict)
    log_dir: Path | None = None
    source: Path | None = None

    def server(self, name: str) -> ServerConfig:
        if name not in self.servers:
            raise ConfigError(
                f"server {name!r} is not configured in [servers.{name}] of {self.source or CONFIG_FILENAME}")
        return self.servers[name]


def load_config(path: str | os.PathLike[str] | None = None) -> HubConfig:
    if path is None:
        path = os.environ.get(f"{ENV_PREFIX}_CONFIG") or CONFIG_FILENAME
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"config not found: {p} (set {ENV_PREFIX}_CONFIG or create {CONFIG_FILENAME})")
    raw = tomllib.loads(p.read_text(encoding="utf-8"))
    return config_from_dict(raw, base=p.parent, source=p)


def config_from_dict(raw: dict[str, Any], base: Path | None = None,
                     source: Path | None = None) -> HubConfig:
    base = base or Path.cwd()
    ws = os.environ.get(f"{ENV_PREFIX}_WORKSPACE") or raw.get("workspace") or "workspace"
    workspace = (base / expand(ws)).resolve()
    servers = {}
    for name, s in (raw.get("servers") or {}).items():
        if "command" not in s:
            raise ConfigError(f"[servers.{name}] needs 'command'")
        servers[name] = ServerConfig(
            name=name,
            command=s["command"],
            args=list(s.get("args", [])),
            env=dict(s.get("env", {})),
            cwd=s.get("cwd"),
            start_timeout=float(s.get("start_timeout", 60)),
            call_timeout=float(s.get("call_timeout", 600)),
        )
    godot = raw.get("godot") or {}
    gpd = godot.get("project_dir")
    checks = dict(DEFAULT_CHECKS)
    checks.update(raw.get("checks") or {})
    stages = dict(DEFAULT_STAGES)
    stages.update(raw.get("stages") or {})
    log_dir = raw.get("log_dir")
    project_dir = (base / expand(gpd)).resolve() if gpd else None
    adapters = {k: v for k, v in (raw.get("adapters") or {}).items()}
    eng = stages.get("engine")
    eng_server = servers.get((adapters.get(eng) or {}).get("server", eng)) if eng else None
    if eng_server is not None and str(eng).startswith("godot") and godot.get("bind_editor", True):
        # Godot MCP Pro (after 1.18.1): bind the hub's server to the editor that has this project
        # open, alone, and let calls wait for the editor to dial in. Older servers ignore these.
        if project_dir is not None:
            eng_server.env.setdefault("GODOT_MCP_PROJECT", str(project_dir))
        eng_server.env.setdefault("GODOT_MCP_EXCLUSIVE", "1")
        eng_server.env.setdefault("GODOT_MCP_CONNECT_WAIT_MS", "30000")
    return HubConfig(
        workspace=workspace,
        stages=stages,
        servers=servers,
        godot_project_dir=project_dir,
        checks=checks,
        guard=dict(raw.get("guard") or {}),
        adapter_options=adapters,
        log_dir=(base / expand(log_dir)).resolve() if log_dir else None,
        source=source,
    )
