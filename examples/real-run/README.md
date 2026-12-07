# Real run: treasure chest (2026-12-07)

The first run of Kilnyard against real applications, driven over stdio MCP by
`drive.py` the way an AI client would call the hub.

| App | Version | MCP server |
|---|---|---|
| Blender | 5.2.3 LTS | Blender MCP Pro 1.3.3 (`BLENDER_MCP_PRO_EAGER=1`) |
| Adobe Substance 3D Painter | (installed build, `--enable-remote-scripting`) | Painter MCP Pro (`server.main --mode default`) |
| Godot | 4.5.1 stable | Godot MCP Pro 1.18.x (Node server + editor plugin) |

Brief: 「古い木の宝箱。鉄の帯と錠前、角は擦り減っている」 (an old wooden chest with iron bands, a lock and worn corners).

## What happened, step by step

| Step | Files | Result |
|---|---|---|
| model v1 | `01_blender_model_v1.png`, `steps/03_model_v1.json` | 276 tris, 0.80 x 0.57 x 0.54 m. `orient.normals` warned (88 % outward; overlapping bands/lock). A script with `import subprocess` was blocked by the guard before it reached Blender. |
| human fix: "蓋をもう少し丸く" | `steps/10_model.json` | `stage_revise` restored `result.blend` through the addon and opened v2. |
| model v2 | `02_blender_model_v2_after_revise.png`, `03_blender_v1_vs_v2.png` | Rounder lid, 372 tris. Approved. |
| texture v1 | `04_painter_preview.png`, `05_textures_BaseColor_Normal_ORM.png` | Painter project from the FBX, mesh maps baked (17 s), smart material, exported with the glTF PBR preset and renamed to BaseColor / Normal (OpenGL) / ORM. All texture checks passed. Approved. |
| engine v1 | - | Failed: the Godot plugin had not connected to the freshly started server yet. Fixed in the hub (`wait_editor`). |
| engine v2 | `06_godot_engine_v2_import_dialog.png` | Imported, material and preview scene OK, but the screenshot caught Godot's re-import dialog. Sent back. |
| engine v3 | - | Failed: Godot MCP Pro refuses `create_scene(force)` on a scene that is open in the editor. Fixed in the hub (reuse the open scene, replace the node). |
| engine v4 | `07_godot_engine_v4.png` | 4 files imported, StandardMaterial3D with ORM (R=AO, G=Rough, B=Metal), `material_override` set, scene saved. Approved. |
| review sheet | `08_review_sheet.png`, `manifest.json` | Every version, including the failed and sent-back ones, with checks and notes. |

`manifest.json` is the run's manifest with the local folder replaced by `<run>`.
`model_chest.py` generates the bpy code used for the chest (`steps/03`, `steps/10`).

## Re-running

```
python examples/real-run/drive.py --config <your hub.toml> examples/real-run/steps/01_start.json --out shots/
```

then the other step files in order. The hub.toml used is the one in
`examples/hub.example.toml` with `[workspace] dir` and `[godot] project_dir`
pointing at a scratch folder and a new Godot project with the MCP Pro plugin
enabled.
