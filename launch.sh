#!/usr/bin/env bash
# Model Performance Sweep - Linux/macOS launcher
# Opens the GUI launcher; run it to pick models, options, and start the sweep.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

if command -v python3 >/dev/null 2>&1; then
    PY=python3
elif command -v python >/dev/null 2>&1; then
    PY=python
else
    echo "ERROR: Python 3 was not found on PATH." >&2
    echo "Install Python 3 with your package manager or add it to PATH, then run this again." >&2
    exit 1
fi

# The GUI needs tkinter, which many distros package separately from Python.
if ! tk_error=$("$PY" -c 'import tkinter' 2>&1); then
    echo "ERROR: Python's tkinter GUI library could not be loaded by $PY." >&2
    echo "${tk_error##*$'\n'}" >&2
    if command -v dnf >/dev/null 2>&1; then
        hint="sudo dnf install python3-tkinter"
    elif command -v apt-get >/dev/null 2>&1; then
        hint="sudo apt install python3-tk"
    elif command -v pacman >/dev/null 2>&1; then
        hint="sudo pacman -S tk"
    elif command -v zypper >/dev/null 2>&1; then
        hint="sudo zypper install python3-tk"
    elif command -v brew >/dev/null 2>&1; then
        hint="brew install python-tk"
    else
        hint="install the tkinter package for your Python version"
    fi
    echo "To fix it: $hint" >&2
    echo "Then run this again." >&2
    exit 1
fi

exec "$PY" launcher.py
