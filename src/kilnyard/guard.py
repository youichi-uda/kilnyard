"""Static blocking rules for AI-written scripts sent to child servers.

THIS IS NOT A SECURITY BOUNDARY. It is a seatbelt against obvious accidents
(deleting files, talking to the network, launching processes, writing outside
the work folders). Code can always be written to slip past static checks
(string building, getattr tricks, APIs not on the list). The README says so.

What is checked
- Python (Blender / Painter ``execute_python``, Blender Lab ``execute_blender_code``):
  parsed with ``ast``; blocked imports, blocked calls, dynamic code (``exec``,
  ``eval``, ``__import__``, ``compile``), and ``open(..., "w")`` /
  ``filepath=`` arguments that point outside the allowed roots.
- GDScript (Godot ``execute_editor_script`` etc.): regex rules for process,
  network, delete APIs and ``FileAccess.open(..., WRITE)``.
- Tools that run a language we cannot check (Painter ``execute_js``) are
  blocked outright unless allowed in ``[guard]``.

``[guard]`` in hub.toml::

    enabled = true
    allowed_roots = ["D:/hub-work", "D:/godot/demo"]   # in addition to the workspace
    extra_python_calls = ["bpy.ops.wm.quit_blender"]
    extra_gdscript_patterns = ["EditorInterface\\.restart_editor"]
    allow_tools = []        # e.g. ["painter_pro.execute_js"] to let it through unchecked
"""

from __future__ import annotations

import ast
import os
import re
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import Any

BLOCKED_PY_MODULES = {
    "socket", "ssl", "urllib", "urllib2", "urllib3", "http", "httplib", "requests",
    "httpx", "aiohttp", "ftplib", "smtplib", "poplib", "imaplib", "telnetlib",
    "xmlrpc", "websocket", "websockets", "paramiko",
    "subprocess", "multiprocessing", "pty", "ctypes", "cffi", "webbrowser",
    "winreg", "_winapi", "msvcrt",
}

BLOCKED_PY_CALLS = {
    # delete / move
    "os.remove", "os.unlink", "os.rmdir", "os.removedirs", "os.rename", "os.replace",
    "os.renames", "shutil.rmtree", "shutil.move", "shutil.copytree",
    # processes
    "os.system", "os.popen", "os.startfile", "os.kill", "os.killpg", "os.fork",
    "os.execv", "os.execve", "os.execl", "os.execle", "os.execlp", "os.execlpe",
    "os.execvp", "os.execvpe", "os.spawnl", "os.spawnle", "os.spawnv", "os.spawnve",
    "os.spawnlp", "os.spawnvp", "os.posix_spawn", "os.posix_spawnp",
    "asyncio.create_subprocess_exec", "asyncio.create_subprocess_shell",
    # environment / permissions
    "os.chmod", "os.chown", "os.putenv", "os.setuid",
    # blender: things that end the session or wipe it
    "bpy.ops.wm.quit_blender", "bpy.ops.wm.read_factory_settings",
    "bpy.ops.wm.read_homefile", "bpy.ops.preferences.addon_remove",
    "bpy.ops.preferences.addon_install", "bpy.ops.wm.url_open",
    "bpy.ops.script.python_file_run",
}

BLOCKED_PY_METHODS = {"unlink", "rmdir", "rmtree", "write_bytes", "write_text", "rename", "replace",
                      "touch", "symlink_to", "hardlink_to"}
DYNAMIC_CODE = {"exec", "eval", "compile", "__import__", "execfile", "breakpoint"}

GDSCRIPT_RULES: list[tuple[str, str]] = [
    (r"\bOS\s*\.\s*(execute|execute_with_pipe|create_process|create_instance|shell_open|shell_show_in_file_manager|kill|move_to_trash)\b",
     "process / shell / trash"),
    (r"\b(HTTPRequest|HTTPClient|StreamPeerTCP|StreamPeerTLS|TCPServer|PacketPeerUDP|UDPServer|WebSocketPeer|WebSocketMultiplayerPeer|ENetConnection|ENetMultiplayerPeer|WebRTCPeerConnection)\b",
     "network"),
    (r"\bDirAccess\b[^\n]*\b(remove|remove_absolute|rename|rename_absolute)\b|\.\s*remove\s*\(|\.\s*remove_absolute\s*\(",
     "delete / rename files"),
    (r"\bFileAccess\s*\.\s*open\s*\([^)]*FileAccess\s*\.\s*(WRITE|READ_WRITE|WRITE_READ)",
     "file write (use the hub's import tools)"),
    (r"\b(Expression|GDScript\.new|load\s*\(\s*\"[^\"]*\.gd\"\s*\)\s*\.\s*new)\b", "dynamic code"),
    (r"\bEditorInterface\s*\.\s*restart_editor\b|\bget_tree\s*\(\s*\)\s*\.\s*quit\b", "quit / restart editor"),
    (r"\bProjectSettings\s*\.\s*save\b", "writes project.godot"),
]

# (server name glob, tool) -> language. Servers are matched by the hub's adapter
# kind, so it works for both official and Pro servers.
SCRIPT_TOOLS: dict[str, tuple[str, str]] = {
    # tool name: (language, argument holding the code)
    "execute_python": ("python", "code"),
    "execute_blender_code": ("python", "code"),
    "execute_blender_code_for_cli": ("python", "code"),
    "execute_editor_script": ("gdscript", "code"),
    "execute_game_script": ("gdscript", "code"),
    "run_headless_script": ("gdscript", "code"),
    "execute_js": ("unchecked", "code"),
}


@dataclass
class Verdict:
    allowed: bool
    language: str | None = None
    reasons: list[str] = field(default_factory=list)

    def message(self) -> str:
        if self.allowed:
            return "allowed"
        return ("blocked by the hub's script rules (static check, not a guarantee): "
                + "; ".join(self.reasons)
                + ". Use the dedicated tools, or ask the human to change [guard] in hub.toml.")


def _dotted(node: ast.AST) -> str | None:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def _norm(p: str) -> str:
    p = p.replace("\\", "/")
    if p.startswith("//"):  # blender relative path -> treat as relative (inside blend dir)
        return p
    return os.path.normcase(os.path.normpath(p)).replace("\\", "/")


class Guard:
    def __init__(self, allowed_roots: list[str | os.PathLike[str]] | None = None,
                 cfg: dict[str, Any] | None = None):
        cfg = cfg or {}
        self.enabled = bool(cfg.get("enabled", True))
        roots = [str(r) for r in (allowed_roots or [])] + [str(r) for r in cfg.get("allowed_roots", [])]
        self.allowed_roots = [_norm(str(Path(r).resolve())) for r in roots if r]
        self.blocked_calls = set(BLOCKED_PY_CALLS) | set(cfg.get("extra_python_calls", []))
        self.blocked_modules = set(BLOCKED_PY_MODULES) | set(cfg.get("extra_python_modules", []))
        self.gd_rules = list(GDSCRIPT_RULES) + [(p, "custom rule") for p in cfg.get("extra_gdscript_patterns", [])]
        self.allow_tools = set(cfg.get("allow_tools", []))

    # --------------------------------------------------------------- paths
    def path_allowed(self, p: str) -> bool:
        if p.startswith("//") or p.startswith("res://") or p.startswith("user://"):
            return True  # relative to the blend file / Godot project
        if not (os.path.isabs(p) or PureWindowsPath(p).is_absolute()):
            return False  # relative to an unknown cwd: refuse
        n = _norm(p)
        return any(n == r or n.startswith(r.rstrip("/") + "/") for r in self.allowed_roots)

    # -------------------------------------------------------------- entry
    def check_tool_call(self, server: str, tool: str, arguments: dict[str, Any]) -> Verdict:
        if not self.enabled or f"{server}.{tool}" in self.allow_tools:
            return Verdict(True)
        spec = SCRIPT_TOOLS.get(tool)
        if spec is None:
            return Verdict(True)
        lang, arg = spec
        code = arguments.get(arg)
        if code is None:
            # look for any long string argument
            code = next((v for v in arguments.values() if isinstance(v, str) and "\n" in v), "")
        if lang == "python":
            return self.check_python(str(code))
        if lang == "gdscript":
            if arguments.get("allow_unsafe_editor_io"):
                return Verdict(False, "gdscript",
                               ["allow_unsafe_editor_io=true is not allowed through the hub"])
            return self.check_gdscript(str(code))
        return Verdict(False, lang, [f"{tool} runs code the hub cannot check"])

    # ------------------------------------------------------------- python
    def check_python(self, code: str) -> Verdict:
        reasons: list[str] = []
        try:
            tree = ast.parse(code)
        except SyntaxError as e:
            return Verdict(False, "python", [f"could not parse the code ({e.msg} at line {e.lineno})"])
        aliases: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    root = a.name.split(".")[0]
                    if root in self.blocked_modules:
                        reasons.append(f"import {a.name}")
                    aliases[a.asname or a.name.split(".")[0]] = a.name if a.asname else root
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod.split(".")[0] in self.blocked_modules:
                    reasons.append(f"from {mod} import ...")
                for a in node.names:
                    full = f"{mod}.{a.name}"
                    aliases[a.asname or a.name] = full
                    if full in self.blocked_calls:
                        reasons.append(f"from {mod} import {a.name}")
            elif isinstance(node, ast.Call):
                name = _dotted(node.func)
                if name:
                    head, _, rest = name.partition(".")
                    full = aliases.get(head, head) + ("." + rest if rest else "")
                    if name in DYNAMIC_CODE or full in DYNAMIC_CODE:
                        reasons.append(f"dynamic code: {name}()")
                    if full in self.blocked_calls or name in self.blocked_calls:
                        reasons.append(f"call {full}()")
                    if name in ("getattr", "setattr") and len(node.args) >= 2 and not isinstance(node.args[1], ast.Constant):
                        reasons.append(f"{name}() with a computed attribute name")
                    if name == "open" or full in ("io.open", "os.open", "codecs.open"):
                        self._check_open(node, reasons)
                if isinstance(node.func, ast.Attribute) and node.func.attr in BLOCKED_PY_METHODS:
                    reasons.append(f".{node.func.attr}() (file write/delete)")
                for kw in node.keywords:
                    if kw.arg in ("filepath", "filename", "path", "output_path", "directory") and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                        if name and ("export" in name or "save" in name or "write" in name or "render" in name):
                            if not self.path_allowed(kw.value.value):
                                reasons.append(f"{name}({kw.arg}={kw.value.value!r}) writes outside the work folders")
                    if kw.arg in ("filepath", "filename", "output_path") and not isinstance(kw.value, ast.Constant):
                        if name and ("export" in name or "save" in name):
                            reasons.append(f"{name}({kw.arg}=<computed>) - use a literal path inside the work folders")
            elif isinstance(node, ast.Attribute) and node.attr in ("__subclasses__", "__globals__", "__builtins__", "__code__"):
                reasons.append(f"introspection: .{node.attr}")
        return Verdict(not reasons, "python", sorted(set(reasons)))

    def _check_open(self, node: ast.Call, reasons: list[str]) -> None:
        mode = "r"
        if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
            mode = str(node.args[1].value)
        for kw in node.keywords:
            if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                mode = str(kw.value.value)
            elif kw.arg == "mode":
                mode = "?"
        if not any(c in mode for c in "wax+?"):
            return
        target = node.args[0] if node.args else None
        if isinstance(target, ast.Constant) and isinstance(target.value, str):
            if not self.path_allowed(target.value):
                reasons.append(f"open({target.value!r}, {mode!r}) writes outside the work folders")
        else:
            reasons.append(f"open(<computed path>, {mode!r}) - use a literal path inside the work folders")

    # ----------------------------------------------------------- gdscript
    def check_gdscript(self, code: str) -> Verdict:
        reasons = []
        stripped = re.sub(r"#[^\n]*", "", code)
        for pat, why in self.gd_rules:
            if re.search(pat, stripped):
                reasons.append(why)
        return Verdict(not reasons, "gdscript", sorted(set(reasons)))
