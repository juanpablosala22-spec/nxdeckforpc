#!/usr/bin/env bash
set -e
cd "$(dirname "$(readlink -f "$0")")"
if [[ -x "dist/NXDeck/NXDeck" ]]; then
  exec "dist/NXDeck/NXDeck" "$@"
fi
if [[ -x ".venv/bin/python" ]]; then
  exec ".venv/bin/python" main.py "$@"
fi
echo "NXDeck todavía no está compilado. Ejecutá primero ./compilar-linux.sh" >&2
exit 1
