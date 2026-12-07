# Changelog

All notable changes to this project are written here. Versions follow [Semantic Versioning](https://semver.org/).

## [0.1.0] - unreleased

First public version.

### Added
- One MCP server (stdio) with 11 tools: `pipeline_start`, `pipeline_status`, `stage_begin`, `hub_tools`, `hub_call`,
  `stage_run`, `stage_review`, `stage_approve`, `stage_revise`, `asset_manifest`, `review_sheet`.
- Three stages, each started as a child MCP server: model (Blender MCP Pro 1.3.x, or the official Blender Lab MCP),
  texture (Painter MCP Pro), engine (Godot MCP Pro).
- Human approval per stage; `stage_revise` restores a checkpoint (`.blend`, `.spp`, Godot folder backup) and starts a
  new version, keeping the old one; later stages become stale.
- `manifest.json` per asset: versions, inputs and outputs with sha256, checkpoints, checks, notes, approvals and a log
  of every tool call; edits made outside the hub are detected before approval.
- Checks: triangle budget, UVs, single mesh object, scale, up axis, normal direction, texture set, naming,
  resolution, ORM channels, normal-map convention. Painter exports are normalised to `BaseColor`, `Normal` (OpenGL)
  and `ORM`.
- Review sheet: every stage and version on one PNG.
- Static script guard for the code-running tools (not a sandbox).
- Newer server tools are used when present, with a fallback to the older way noted in the manifest:
  Painter MCP Pro 1.4.0 (`textures_only` export, framed `take_viewport_screenshot`, `bake_id`,
  `add_color_selection_effect` in mode `full`) and Godot MCP Pro 1.19.0 (`wait_for_editor`, `wait_for_import`,
  `set_material_3d(orm_texture, save_path)`, `focus_node`, `viewport_3d` screenshots).
- Examples: two runs with the real apps (`examples/real-run`, `examples/real-run-2`), a mock run, and the capture and
  editing scripts of the demo video (`examples/video`; the video files are release attachments).
- Tests with mock child servers over real stdio MCP; an optional schema check against the real servers.

### Known limits
- Tested with the real apps on Windows 11 only.
- One texture set per asset; one mesh object per model.
- The official Blender Lab MCP adapter has not been run against a live server.
- MCP elicitation is not confirmed in Claude Code or Claude Desktop.
