import pytest

from kilnyard.guard import Guard


@pytest.fixture
def g(tmp_path):
    return Guard([tmp_path / "work"])


def py(g, code):
    return g.check_tool_call("blender_pro", "execute_python", {"code": code})


def test_plain_bpy_allowed(g):
    v = py(g, "import bpy\nbpy.ops.mesh.primitive_cube_add(size=1)\n__result__ = len(bpy.data.objects)")
    assert v.allowed, v.reasons


@pytest.mark.parametrize("code", [
    "import os\nos.remove('x')",
    "from os import remove\nremove('x')",
    "import shutil\nshutil.rmtree('C:/')",
    "import subprocess\nsubprocess.run(['calc'])",
    "import socket",
    "from urllib.request import urlopen",
    "import os as o\no.system('dir')",
    "exec('print(1)')",
    "__import__('os').system('x')",
    "getattr(__builtins__, 'ev'+'al')('1')",
    "import bpy\nbpy.ops.wm.quit_blender()",
    "from pathlib import Path\nPath('a').unlink()",
    "open('C:/Windows/evil.txt', 'w').write('x')",
    "p = 'x'\nopen(p, 'w')",
    "import bpy\nbpy.ops.export_scene.gltf(filepath='C:/elsewhere/a.glb')",
    "def (",
])
def test_blocked(g, code):
    v = py(g, code)
    assert not v.allowed
    assert "not a guarantee" in v.message()


def test_write_inside_root_allowed(g, tmp_path):
    target = (tmp_path / "work" / "a.txt").as_posix()
    v = py(g, f"open({target!r}, 'w').write('x')")
    assert v.allowed, v.reasons
    v = py(g, f"import bpy\nbpy.ops.export_scene.gltf(filepath={target!r})")
    assert v.allowed, v.reasons


def test_blender_relative_path_allowed(g):
    assert py(g, "import bpy\nbpy.ops.wm.save_as_mainfile(filepath='//x.blend', copy=True)").allowed


def test_non_script_tool_passes(g):
    assert g.check_tool_call("blender_pro", "create_object", {"type": "CUBE"}).allowed


@pytest.mark.parametrize("code", [
    "OS.execute('cmd', [])",
    "var h = HTTPRequest.new()",
    "DirAccess.remove_absolute('C:/x')",
    "var f = FileAccess.open('res://a.txt', FileAccess.WRITE)",
    "get_tree().quit()",
])
def test_gdscript_blocked(g, code):
    v = g.check_tool_call("godot_pro", "execute_editor_script", {"code": code})
    assert not v.allowed


def test_gdscript_allowed(g):
    code = 'var n = EditorInterface.get_edited_scene_root().get_node("Chest")\nn.material_override = load("res://a.tres")\n_mcp_print("ok")'
    assert g.check_tool_call("godot_pro", "execute_editor_script", {"code": code}).allowed


def test_gdscript_comment_ignored(g):
    assert g.check_tool_call("godot_pro", "execute_editor_script", {"code": "# OS.execute is bad\n_mcp_print(1)"}).allowed


def test_unsafe_io_flag_blocked(g):
    assert not g.check_tool_call("godot_pro", "execute_editor_script",
                                 {"code": "_mcp_print(1)", "allow_unsafe_editor_io": True}).allowed


def test_js_blocked_unless_allowed(tmp_path):
    assert not Guard([tmp_path]).check_tool_call("painter_pro", "execute_js", {"code": "1"}).allowed
    g = Guard([tmp_path], {"allow_tools": ["painter_pro.execute_js"]})
    assert g.check_tool_call("painter_pro", "execute_js", {"code": "1"}).allowed


def test_disabled(tmp_path):
    g = Guard([tmp_path], {"enabled": False})
    assert g.check_tool_call("blender_pro", "execute_python", {"code": "import os\nos.remove('x')"}).allowed


def test_known_bypass_is_documented(g):
    # The README says static rules can be slipped past. Keep one honest example
    # here so nobody mistakes the guard for a sandbox.
    sneaky = "import importlib\nm = importlib.import_module('o' + 's')\nm.listdir('.')"
    assert py(g, sneaky).allowed
