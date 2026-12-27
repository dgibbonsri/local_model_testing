#!/usr/bin/env bash
# Model Performance Sweep - Linux/macOS launcher
# Opens the GUI launcher; run it to pick models, options, and start the sweep.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

if command -v python3 >/dev/null 2>&1; then
    exec python3 launcher.py
elif command -v python >/dev/null 2>&1; then
    exec python launcher.py
else
    echo "ERROR: Python 3 was not found on PATH." >&2
    echo "Install Python 3 (e.g. 'sudo apt install python3') or add it to PATH, then run this again." >&2
    exit 1
fi
