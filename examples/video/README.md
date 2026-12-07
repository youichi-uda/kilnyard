# Kilnyard 45-second video (2026-12-07)

The videos and the raw frames are **not in the git repository** (they would make every clone
about 35 MB heavier). They are attached to the GitHub Release [v0.1.0](https://github.com/youichi-uda/kilnyard/releases/tag/v0.1.0):

| Release file | What |
|---|---|
| `kilnyard_45s_1920x1080.mp4` | landscape, 45.0 s, 30 fps, H.264, no audio track |
| `kilnyard_45s_1080x1080.mp4` | square for X, same cut; the picture sits between a title band and a subtitle band |
| `kilnyard-video-raw-v0.1.0.zip` | `raw/`: the original frames (one near-lossless mp4 per scene, 10 fps, one frame per capture) and the review sheet |

In the repository:

| File | What |
|---|---|
| `capture.py` | drives the apps through the hub and saves every frame |
| `make_video.py` | edits the frames into both videos (Pillow + ffmpeg) |
| `raw/capture_*.json` | the capture logs (which frame, which camera angle, which layer was switched on) |
| `../../docs/media/kilnyard-demo.gif` | the 21-second GIF at the top of the main README |

## Scenes

| Time | Seconds | Scene | Source |
|---|---|---|---|
| 0:00 | 3 | the prompt typed on a title card, with an English line under it | drawn |
| 0:03 | 10 | Blender builds the chest step by step (sped up), while the view orbits | `raw/a_build.mp4`, 31 frames |
| 0:13 | 7 | "make the lid a bit rounder": v1, the lid morphs, v2 | `raw/b_revise.mp4`, 20 frames |
| 0:20 | 12 | Painter: baked mesh, the wood smart material layer by layer, then the iron on the bands and lock (sped up) | `raw/c_paint.mp4`, 42 frames |
| 0:32 | 8 | Godot: one turn of the chest; the iron is metallic, the wood is not | `raw/d_godot.mp4`, 96 frames |
| 0:40 | 5 | the review sheet, and "Blender: official MCP or MCP Pro · Painter & Godot: MCP Pro" | `raw/e_sheet.png` |

## How the frames were taken

Nothing was recorded from the desktop. Every frame comes from the app's own screenshot tool,
called through the hub (`HubCore.relay_call`), so other windows on the screen never appear:

- Blender (MCP Pro): `execute_python` builds one step and moves the 3D view, then
  `get_viewport_screenshot`. The revise morph re-runs the whole build with the lid going from
  squashed (0.55) to round (1.0).
- Painter (MCP Pro 1.4.0): `take_viewport_screenshot` at 1920x1080 with `frame_mesh`,
  `frame_yaw`, `hide_panels`, `hide_2d_view`. Painter was restored without being activated
  before each shot, and `capture.py` stops if a shot is not `win32.PrintWindow`.
  Two smart materials: "Wood Chest Stylized", and "Iron Forged Old" masked to the iron parts.
  In Blender the bands, arcs and lock get the vertex colour red and the wood black (colour
  attribute `ID`); Painter bakes the ID map from it (`bake_id(source="VertexColor")`) and a
  Color Selection effect on the iron group's mask picks red. So it stays one texture set. The
  wood layers are hidden, then switched on one by one, and the iron group last.
  MCP Pro for Painter 1.4.0 registers `add_color_selection_effect` only in mode `full`; the hub
  runs `default`, so `capture.py` makes the same Painter API calls with `execute_python`.
  The review-sheet image uses the adapter options `frame_yaw = -40`, `frame_pitch = 20`.
- Godot (MCP Pro 1.19.0): `focus_node(yaw_degrees, pitch_degrees, fill)` then
  `get_editor_screenshot(source="viewport_3d")`. The turntable is shot after `stage_run`, while
  the engine stage waits for review, so these camera-only calls go to the Godot server directly.

The asset went through the normal flow (model v1 → revise → v2, texture v1, engine v1, all
approved); the review sheet at the end is the one the hub built for it.

```
python examples/video/capture.py --config hub.toml --frames <frames> --phase model
python examples/video/capture.py --config hub.toml --frames <frames> --phase texture
python examples/video/capture.py --config hub.toml --frames <frames> --phase engine
python examples/video/capture.py --config hub.toml --frames <frames> --phase finish
```

## How the videos were made

```
python examples/video/make_video.py --frames <frames> --out examples/video
```

`make_video.py` draws every 30 fps frame with Pillow (cross-fades between captured frames,
5-frame dips to black between scenes, English subtitles in Segoe UI, the prompt in Meiryo) and
pipes it to ffmpeg:

```
ffmpeg -y -f rawvideo -pix_fmt rgb24 -s 1920x1080 -r 30 -i - -an -c:v libx264 -preset slow -crf 18 -pix_fmt yuv420p -movflags +faststart kilnyard_45s_1920x1080.mp4
ffmpeg -y -f rawvideo -pix_fmt rgb24 -s 1080x1080 -r 30 -i - -an -c:v libx264 -preset slow -crf 18 -pix_fmt yuv420p -movflags +faststart kilnyard_45s_1080x1080.mp4
```

`--still <seconds>` writes one PNG instead, for checking a layout.

To rebuild from `raw/` (unzip the Release file into `examples/video/raw/`; the mp4s are yuv444p: ffmpeg reads them, browsers may not):

```
for s in a_build b_revise c_paint d_godot; do mkdir -p frames/$s; ffmpeg -i raw/$s.mp4 -start_number 0 frames/$s/%04d.png; done
mkdir -p frames/e_sheet; cp raw/e_sheet.png frames/e_sheet/sheet.png
python examples/video/make_video.py --frames frames --out .
```

The raw mp4s were made with
`ffmpeg -framerate 10 -i <scene>/%04d.png -c:v libx264 -preset slow -crf 8 -pix_fmt yuv444p <scene>.mp4`
(crf 14 for `d_godot`).

The GIF (5 parts of the landscape video, sped up, 10 fps, 640 px wide, 128 colours):

```
ffmpeg -i kilnyard_45s_1920x1080.mp4 -filter_complex "[0:v]trim=3:13,setpts=(PTS-STARTPTS)/2.5[s0];[0:v]trim=13:20,setpts=(PTS-STARTPTS)/1.75[s1];[0:v]trim=20:32,setpts=(PTS-STARTPTS)/2.5[s2];[0:v]trim=32:40,setpts=(PTS-STARTPTS)/2[s3];[0:v]trim=40:44.5,setpts=(PTS-STARTPTS)/1[s4];[s0][s1][s2][s3][s4]concat=n=5:v=1:a=0,fps=10,scale=640:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=128:stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle" -loop 0 docs/media/kilnyard-demo.gif
```

## Checked

- Metallic: in the exported ORM map the wood pixels average 0.0 and the iron pixels 1.0; the
  Godot material (`chest_mat.tres`) has `metallic = 1.0` with the ORM blue channel.
- The lid: `transform_apply` also applies the location, so the old "flatten below z = 0" did
  nothing and the lower half of the lid stayed inside the body; its end caps lay in the body's
  end faces and showed as a dent until the parts were joined. The lid is now cut at z = H
  (a clean half cylinder) and flat shaded.

## Known limits

- Fonts are Windows fonts (Segoe UI, Meiryo); on another OS change `FONTS` in `make_video.py`.
