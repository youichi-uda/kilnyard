# Kilnyard

[![CI](https://github.com/youichi-uda/kilnyard/actions/workflows/ci.yml/badge.svg)](https://github.com/youichi-uda/kilnyard/actions/workflows/ci.yml) [![Release](https://img.shields.io/github/v/release/youichi-uda/kilnyard)](https://github.com/youichi-uda/kilnyard/releases) [![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE) ![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)

> From a text brief to a game-ready 3D asset with the AI you already use, with a human stop at every stage.

![Kilnyard demo: Blender builds a chest, "make the lid a bit rounder" gives v2, Painter textures it, Godot shows it, and the review sheet](docs/media/kilnyard-demo.gif)

*45-second video (1920x1080 and 1080x1080) on the [v0.1.0 release page](https://github.com/youichi-uda/kilnyard/releases/tag/v0.1.0).
Every frame comes from the apps' own screenshot tools during a real run: see [examples/video](examples/video/).*

[日本語の README](README.ja.md)

Kilnyard is **one MCP server** that runs a small asset pipeline across your DCC apps:

```
text brief ──► Blender (low-poly model, UV) ──► Substance 3D Painter (bake + PBR) ──► Godot (import + ORM material)
                 │  stop: screenshot + checks        │  stop: preview + checks           │  stop: editor screenshot
                 └─ human: "make the lid rounder" ─► v2 (v1 is kept, checkpoint restored)
                                                                                         └─► review sheet + manifest.json
```

The hub starts each app's MCP server as a child process (it is an MCP *client* to them) and does the ordering, the file
hand-off, the checks and the record keeping. Your AI client (Claude Code, Claude Desktop, or any MCP client) only sees
the hub's 11 tools.

## What it does

- **A human approves every stage.** Each stage ends with review images and check results, then waits.
  `stage_revise` sends it back with your words ("make the lid a bit rounder"); `stage_approve` moves on.
  With clients that support MCP elicitation, the hub asks you directly.
- **Checkpoints and rollback.** Before and after each version the hub saves a checkpoint (a `.blend` copy, a Painter
  `.spp`, a backup of the Godot folder). A revision restores one and starts `v2`; `v1` stays on disk.
- **manifest.json per asset.** Adapter, server and app versions; every input and output file with its sha256;
  checkpoints, check results, notes, approvals, and a log of every tool call. A file edited behind the hub's back is
  detected before approval and before the next stage uses it.
- **Review sheet.** Every stage and version on one PNG, with its check results and the notes that sent it back.
- **Checks.** Triangle budget, UVs, single mesh object; scale in metres, up axis, normal direction; texture set,
  naming, resolution, ORM channels, normal-map convention.
- **No generation service.** The LLM is your client's. Nothing is uploaded or collected.

## What you need

| Stage | App | MCP server |
|---|---|---|
| model | Blender 4.0+ | [Blender MCP Pro](https://y1uda.itch.io/blender-mcp-pro) 1.3.x, **or** the official [Blender Lab MCP](https://projects.blender.org/lab/blender_mcp) (Blender 5.1+, see [limits](#limits-and-what-is-not-verified-yet)) |
| texture | Adobe Substance 3D Painter 11.0+ | [Painter MCP Pro](https://y1uda.itch.io/painter-mcp-pro) 1.4.0+ (no official MCP exists) |
| engine | Godot 4.4–4.7 | [Godot MCP Pro](https://y1uda.itch.io/godot-mcp-pro) 1.19.0+ (no official MCP exists) |

The MCP Pro servers are sold separately on itch.io. Older Painter MCP Pro 1.3.x and Godot MCP Pro 1.18.x also work; the
hub then uses the older way (no textures-only export, no framed previews, its own import wait) and notes it in the
manifest. Kilnyard does not include any Adobe, Blender or Godot binaries.

Python 3.10+. Tested on Windows 11; the tests also run on Linux in CI.

## Install

```bash
git clone https://github.com/youichi-uda/kilnyard.git
cd kilnyard
python -m venv .venv
.venv/Scripts/pip install -e .        # Linux/macOS: .venv/bin/pip install -e .
cp examples/hub.example.toml hub.toml
```

## Configure `hub.toml`

`hub.toml` says where each MCP server is, where the work folders go, and which Godot project to use.
`${VAR}` is read from the environment. The full example is [examples/hub.example.toml](examples/hub.example.toml).

```toml
workspace = "C:/hub-work"                 # one folder per asset is created here

[stages]
model = "blender_pro"                     # or "blender_official"
texture = "painter_pro"
engine = "godot_pro"

[servers.blender_pro]                     # Blender MCP Pro: server.py from the download
command = "python"
args = ["C:/tools/blender-mcp-pro/server/server.py"]
env = { BLENDER_MCP_PRO_EAGER = "1" }     # register every tool category at start

[servers.painter_pro]                     # Painter MCP Pro: the unzipped folder
command = "python"
args = ["-m", "server.main", "--mode", "default"]
cwd = "${PAINTER_MCP_PRO_DIR}"

[servers.godot_pro]                       # Godot MCP Pro: the Node server
command = "node"
args = ["${GODOT_MCP_PRO_DIR}/server/build/index.js"]

[godot]
project_dir = "C:/godot/my-game"          # the project open in the Godot editor
```

Then start the apps:

1. **Blender**: enable the Blender MCP Pro add-on, N-panel → **BM Pro** → **Start Server**
   (or enable the Blender Lab MCP add-on and start its server).
2. **Painter**: start it with remote scripting (`--enable-remote-scripting`), see the Painter MCP Pro README.
3. **Godot**: open the project from `[godot] project_dir` and enable the Godot MCP Pro plugin
   (use the addon of the same version as the server).

You do **not** register the Blender, Painter or Godot servers with your AI client; the hub starts them from `hub.toml`.

## Register the hub with your AI client

**Claude Code**

```bash
claude mcp add kilnyard -e KILNYARD_CONFIG=C:/path/to/hub.toml -- C:/path/to/kilnyard/.venv/Scripts/kilnyard
```

**Claude Desktop** (`claude_desktop_config.json`, *Settings → Developer → Edit Config*):

```json
{
  "mcpServers": {
    "kilnyard": {
      "command": "C:/path/to/kilnyard/.venv/Scripts/kilnyard.exe",
      "env": { "KILNYARD_CONFIG": "C:/path/to/hub.toml" }
    }
  }
}
```

The hub can also be started as `kilnyard --config path/to/hub.toml` (stdio).

Then ask, for example: *"Make an old wooden treasure chest with iron bands and a lock, worn corners, for Godot. Stop
at each stage for me."* The AI calls `pipeline_start`, models in Blender through `hub_call`, runs `stage_run` and
shows you `stage_review`. Say *"make the lid a bit rounder"* → `stage_revise`; *"OK"* → `stage_approve`; and so on to
Godot and `review_sheet`.

## Tools

| Tool | What it does |
|---|---|
| `pipeline_start(brief, target_engine="godot", asset_id?)` | New work folder + manifest |
| `pipeline_status(asset_id?)` | Stages, versions, checks, next step (or all assets + child servers) |
| `stage_begin(asset_id, stage)` | `model` / `texture` / `engine`. Saves the start checkpoint. Texture: creates the Painter project from the approved FBX and bakes |
| `hub_tools(asset_id, stage)` / `hub_call(asset_id, stage, tool, arguments)` | The app tools allowed in the running stage (a curated subset), relayed through the script guard and logged |
| `stage_run(asset_id, stage, params)` | The hub exports (`model`: `{"object": "<name>"}`), takes review images, saves the result checkpoint, runs checks |
| `stage_review(asset_id, stage)` | Images (and the previous version's after a revision) + checks |
| `stage_approve(asset_id, stage, comment?)` | Only after the human said OK. Re-hashes the outputs first |
| `stage_revise(asset_id, stage, note, restore="result"\|"start")` | Send back; restore a checkpoint; new version. Later stages become stale |
| `asset_manifest(asset_id)` | The manifest, with a sha256 re-check |
| `review_sheet(asset_id)` | All stage images and versions on one PNG |

### Work folder

```
<workspace>/<asset-id>/
  manifest.json
  00-brief/brief.md
  10-model/v1/{start.blend, result.blend, <id>.glb, <id>.fbx, viewport.png}   v2/ ...
  20-texture/v1/{start.spp, result.spp, painter_export/, textures/<id>_BaseColor|Normal|ORM.png, painter_preview.png}
  30-review/sheet.png
  40-engine/v1/{start_backup.zip, <id>_mat.tres, godot_editor.png}
```

`.glb` (glTF 2.0, Y-up, metres) is the source of truth; `.fbx` is written for Painter. Textures are kept once under
neutral names: `BaseColor`, `Normal` (OpenGL), `ORM` (R=AO, G=Roughness, B=Metallic). Painter presets that write
DirectX normals or separate roughness/metallic maps are converted. In Godot the hub copies the files to
`res://kilnyard/<id>/`, waits for the import, and sets up a `StandardMaterial3D` with the ORM channels wired.

## Examples

- [examples/real-run](examples/real-run/) and [examples/real-run-2](examples/real-run-2/): two runs with Blender,
  Painter and Godot open, with the screenshots, the manifest and every step.
- [examples/video](examples/video/): how the demo video was captured and edited.
- [examples/mock-run](examples/mock-run/): the end-to-end test against mock servers.

## Limits and what is not verified yet

- **Tested on Windows 11** with Blender 5.2.3 + Blender MCP Pro 1.3.3, Substance 3D Painter 12.2 + Painter MCP Pro
  1.4.0, and Godot 4.5.1 + Godot MCP Pro 1.19.0. Other versions and other operating systems are untested with the
  real apps.
- **One texture set** per asset. A second texture set gets a warning and is ignored. To use two materials on one mesh,
  mask them in Painter (the demo uses an ID map from vertex colours).
- **The official Blender Lab MCP adapter has not been run** against a live server. It is written from the repository;
  the launch command and the exact return values are unconfirmed.
- **MCP elicitation** (the hub asking you directly for approval) is not confirmed in Claude Code or Claude Desktop.
  Without it, an approval is recorded as "via the AI client": the hub cannot prove a human said OK.
- **One mesh object** per model. Godot MCP Pro's `add_mesh_instance` uses only the first mesh of a `.glb`.
- A child server that crashes is restarted on the next call, but a dropped connection after Blender reopens a file is
  not reconnected automatically.
- Review images use each editor's default lighting.
- Unreal, Unity, Marmoset Toolbag and other engines and tools are not supported yet.

## Rules this tool is built around

1. **You run it on your own PC, with your own licences, on your own instructions.** It is not a cloud service and must
   not be used to process work for third parties as a service.
2. **No feature sends outputs to AI training.** The hub does not collect or upload anything.
3. **No Adobe or Marmoset binaries, SDKs or presets are included.** The hub only talks to the apps you installed,
   through their MCP servers.
4. **It is not meant to run unattended.** Every stage waits for a human. That is the design, and it is also the safe
   side of the apps' terms.

## The script guard is not a security guarantee

Some app tools run code (`execute_python` in Blender and Painter, `execute_blender_code` in Blender Lab MCP,
`execute_editor_script` in Godot). The hub checks such code **statically** before passing it on and blocks obvious
dangers: deleting or moving files, network access, starting processes, dynamic code (`exec`, `eval`), and writes
outside the work folder and the Godot project. Tools whose language it cannot check (Painter `execute_js`) are blocked.

This is a seatbelt against accidents, **not a sandbox**. Code can be written to get past static rules
(`importlib.import_module("o" + "s")` passes today, and a test says so). The child servers and the apps run with your
user's permissions. Keep backups, read what the AI is about to run when it matters, and do not point the hub at prompts
or files you do not trust. The rules can be changed in `[guard]` of `hub.toml`. See [SECURITY.md](SECURITY.md).

## Development

```bash
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"
.venv/Scripts/python -m pytest          # mock child servers over real stdio MCP; no apps needed
```

Optional, against the real servers (the apps need not run):
`KILNYARD_REAL_PAINTER=path/to/painter-mcp-pro KILNYARD_REAL_GODOT=path/to/godot-mcp-pro/server/build/index.js pytest tests/test_real_schemas.py`

Layout: `manifest.py` (work folder, states, versions, sha256, atomic save), `children.py` (child MCP servers),
`pipeline.py` (stages), `adapters/` (blender_pro, blender_official, painter_pro, godot_pro), `checks/`, `guard.py`,
`sheet.py`, `server.py`. Names (product, environment prefix, Godot folder) live in `src/kilnyard/naming.py`.
Development notes (Japanese) are in [docs/STATUS-v0.1.md](docs/STATUS-v0.1.md).
See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).

## Licence

MIT. See [LICENSE](LICENSE). Blender MCP Pro, Painter MCP Pro and Godot MCP Pro are separate products with their own
licences. Adobe Substance 3D Painter, Blender and Godot are trademarks of their owners.
