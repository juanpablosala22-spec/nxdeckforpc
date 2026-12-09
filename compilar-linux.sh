#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Falta Python 3. Instalalo desde los repositorios de CachyOS." >&2
  exit 1
fi

# Kivy necesita Tkinter para el módulo auxiliar del overlay.
if ! python3 -c 'import tkinter' >/dev/null 2>&1; then
  echo "No se encuentra Tkinter. En CachyOS/Arch instalá: sudo pacman -S tk" >&2
  exit 1
fi

python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip setuptools wheel
.venv/bin/python -m pip install kivy pyinstaller
.venv/bin/pyinstaller --noconfirm --clean NXDeck.spec

echo
echo "Compilación terminada: $(pwd)/dist/NXDeck/NXDeck"
echo "Podés iniciarlo con: ./ejecutar-NXDeck.sh"
