"""Adapter base.

A stage is written in app-neutral operations ("export the model", "take a
screenshot", "save a checkpoint"). An adapter turns them into tool calls on one
concrete server (official MCP or MCP Pro). The hub gives each adapter a
``call`` function that relays to the child and records the call in the
manifest log.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Protocol

from ..children import CallResult

CallFn = Callable[..., Awaitable[CallResult]]


async def has_tool(call: CallFn, name: str) -> bool:
    """True if the child server lists ``name``. The hub attaches ``has_tool`` to
    the call function; a call function without it (tests) counts as "no"."""
    probe = getattr(call, "has_tool", None)
    if probe is None:
        return False
    try:
        return bool(await probe(name))
    except Exception:  # noqa: BLE001
        return False


def new_tools_enabled(options: dict[str, Any]) -> bool:
    """[adapters.<name>] new_tools = false forces the older tool-by-tool way."""
    v = options.get("new_tools", "auto")
    return not (v is False or str(v).lower() in ("false", "off", "no", "0"))


@dataclass
class StageContext:
    """What an adapter needs to do one stage version."""
    asset_id: str
    version: int
    version_dir: Path          # <workspace>/<asset>/<stage-dir>/vN
    params: dict[str, Any]
    options: dict[str, Any]    # [adapters.<name>] from hub.toml
    project_dir: Path | None = None   # engine project (Godot)
    notes: list[str] = field(default_factory=list)  # adapter remarks (e.g. fallbacks) -> manifest notes


class Adapter(Protocol):
    name: str           # e.g. "blender_pro"
    server: str         # [servers.<server>] key used to start the child
    app: str            # "blender" | "painter" | "godot"
    supported: str      # human readable "tested with" line for the manifest / README
    relay_tools: list[str]   # glob patterns of child tools the AI may call during this stage
    guidance: str       # short instructions returned by stage_begin


class AdapterError(Exception):
    pass


def py_str(s: str | Path) -> str:
    """Python literal for a path/string embedded in generated code."""
    return repr(str(Path(s).as_posix()) if isinstance(s, Path) else s)
