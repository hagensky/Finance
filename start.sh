#!/bin/sh
# Startet die Anwendung und öffnet den Browser. Mit --demo: erfundene Daten.
cd "$(dirname "$0")" || exit 1
if ! command -v uv >/dev/null 2>&1; then
  echo "Das Programm „uv“ fehlt. Installation: https://docs.astral.sh/uv/getting-started/installation/"
  exit 1
fi
exec uv run --no-dev finanzen "$@"
