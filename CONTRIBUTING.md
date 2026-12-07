# Contributing

Thanks for looking. Kilnyard is small; issues and pull requests are welcome.

- **Bugs**: say which apps and MCP servers you used (versions), what you asked the AI, and attach the asset's
  `manifest.json` if you can (it lists every tool call). Remove anything private from it first: it contains local
  file paths.
- **Pull requests**: keep them small and focused. Run the tests first:

  ```bash
  python -m venv .venv
  .venv/Scripts/pip install -e ".[dev]"     # Linux/macOS: .venv/bin/pip
  .venv/Scripts/python -m pytest
  ```

  The tests use mock child servers over real stdio MCP, so no app needs to be installed. Add a test for a fix when you
  can.
- **New app or engine**: an adapter lives in `src/kilnyard/adapters/`. It declares the tools the AI may use in its
  stage (`relay_tools`), and implements setup, checkpoint, restore, export and preview. Copy the closest one.
- **Script guard**: changes to `src/kilnyard/guard.py` need a test in `tests/test_guard.py`, for what it blocks and
  for what it must let through.
- The MCP Pro servers (Blender, Painter, Godot) are separate products; problems in them are reported to them, not
  fixed here. The hub falls back to older ways when a newer tool is missing.

By contributing you agree that your contribution is licensed under the MIT licence of this project.
