"""Product naming in one place.

Product name: Kilnyard (decided 2026-12-07). Everything user-visible reads
from here; a rename is this file plus the package directory and pyproject.
"""

PRODUCT_NAME = "Kilnyard"           # display name (README, review sheet)
SERVER_NAME = "kilnyard"            # name reported in MCP initialize and the CLI
ENV_PREFIX = "KILNYARD"            # environment variables: KILNYARD_CONFIG, KILNYARD_WORKSPACE
CONFIG_FILENAME = "hub.toml"
MANIFEST_FILENAME = "manifest.json"
MANIFEST_SCHEMA = "kilnyard.manifest/0.1"
GODOT_IMPORT_ROOT = "res://kilnyard"  # where the hub copies files inside a Godot project
