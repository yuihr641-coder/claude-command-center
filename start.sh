#!/usr/bin/env sh
# Claude Command Center launcher (macOS / Linux / Git Bash).
# Usage:  ./start.sh [project-path] [--port N] [--open]
# With no path it watches the folder you run it from.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
PROJ="$(pwd)"
case "${1:-}" in
  ""|--*) ;;
  *) PROJ="$(cd "$1" && pwd)"; shift ;;
esac
if command -v python3 >/dev/null 2>&1; then PY=python3; else PY=python; fi
exec "$PY" "$DIR/server.py" --project "$PROJ" --app "$@"
