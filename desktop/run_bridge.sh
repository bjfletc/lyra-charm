#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

HOST="${LYRA_BRIDGE_HOST:-0.0.0.0}"
PORT="${LYRA_BRIDGE_PORT:-8765}"

exec "$SCRIPT_DIR/.venv/bin/python" -m lyra_desktop --bridge-only --host "$HOST" --port "$PORT" "$@"
