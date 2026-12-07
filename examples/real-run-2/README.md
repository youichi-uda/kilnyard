# Real run 2: treasure chest with the fixed MCP Pro servers (2026-12-07)

The second real run used the same apps as [real-run](../real-run/README.md)
(Blender 5.2.3 + Blender MCP Pro 1.3.3, Substance 3D Painter, Godot 4.5.1).
This time the hub talked to the **unreleased fixes** of the other two servers:

- Painter MCP Pro, branch `kilnyard-fixes`: `take_viewport_screenshot` (exact size, `frame_mesh`,
  `hide_panels`, `hide_2d_view`), `export_for_godot` (`textures_only`, `normal_format` and the
  `normal_format` / `packed_orm` / `mesh_written` in the response), `list_texture_sets` channels.
- Godot MCP Pro, branch `kilnyard-fixes` (server and addon): `wait_for_editor`,
  `wait_for_import`, `set_material_3d(orm_texture, target="override", save_path)`, `focus_node`,
  `get_editor_screenshot(source="viewport_3d")`, `create_scene(force)` on an open scene, and
  `GODOT_MCP_PROJECT` / `GODOT_MCP_EXCLUSIVE` / `GODOT_MCP_CONNECT_WAIT_MS`.

## Images

| File | What |
|---|---|
| `01_blender_model_v1.png` | model v1: the hub aims the 3D view at the object before the shot |
| `02_blender_model_v2_after_revise.png` | after the human's "蓋をもう少し丸く" |
| `03_painter_texture_v2.png` | Painter 3D view only, 1280x720, `frame_mesh` + panels hidden |
| `04_textures_BaseColor_Normal_ORM.png` | the three maps the hub keeps (ORM: R=AO, G=Rough, B=Metal) |
| `05_godot_viewport.png` | Godot 3D viewport only, after `focus_node(view="three_quarter")` |
| `06_review_sheet.png` | every version with its checks and notes |

## What happened

| Step | Result |
|---|---|
| model v1 → revise → v2 | Same as run 1. The `import subprocess` script was blocked by the guard. |
| texture v1 | Export with `textures_only` (no mesh written) and `normal_format="opengl"`; the hub took the normal format from the response. All checks passed. **The preview was bad:** the Painter window had been minimized (not by this run), `PrintWindow` failed, and the server fell back to a screen grab, which showed another application's window. That image was replaced by a placeholder (so its sha256 in `manifest.json` no longer matches) and is not in this folder. Fixed on the Painter branch (no screen-grab fallback on Windows) and in the hub (a screen grab is never kept). |
| texture revise → v2 | `stage_revise(restore="result")`: `close_project` → `open_project(v1/result.spp)` → `save_project_as(v2/start.spp)` worked. Another smart material, then a clean framed preview (the 3D view was 1162x654, so the image is slightly upscaled). |
| engine v1 | `wait_for_import` (2.2 s), `set_material_3d` with the packed ORM (the hub checked the saved `.tres`: channels B/G, metallic 1.0, AO on), `focus_node`, `viewport_3d` screenshot. No fallback was needed. |

`manifest.json` has the local folder replaced by `<run>`. The steps are in `steps/`
(run with `../real-run/drive.py`).
