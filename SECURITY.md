# Security

## What Kilnyard can do on your machine

Kilnyard runs on your PC with your user's permissions. It starts the Blender, Painter and Godot MCP servers you
configured in `hub.toml`, and relays tool calls from your AI client to them. Some of those tools run code inside the
apps (`execute_python`, `execute_blender_code`, `execute_editor_script`).

The hub checks that code **statically** and blocks obvious dangers (deleting or moving files, network access, starting
processes, `exec`/`eval`, writes outside the work folder and the Godot project). This is a guard against accidents,
**not a sandbox**: code can be written to get past static rules, and a test (`tests/test_guard.py`) records one known
way. Do not point the hub at prompts, briefs or files you do not trust, keep backups, and read what the AI is about to
run when it matters.

Kilnyard does not open network ports itself and sends nothing over the internet. The child servers may open local
ports to talk to their apps (for example Godot MCP Pro uses 6505–6514 on localhost).

`manifest.json` and the logs contain local file paths and the code that was run. Check them before sharing.

## Reporting a vulnerability

Please do not open a public issue for a security problem. Use GitHub's
[private vulnerability reporting](https://github.com/youichi-uda/kilnyard/security/advisories/new) for this repository, with the steps to reproduce,
the versions, and what an attacker would need to control (the prompt, a file, the network).

You can expect an answer within two weeks. Supported version: the latest release.

Problems in Blender MCP Pro, Painter MCP Pro or Godot MCP Pro themselves belong to those products; report them there.
