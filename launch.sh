#!/usr/bin/env bash
# Local Model Manager - Linux/macOS launcher
# Opens the GUI launcher; run it to pick models, options, and start the benchmark.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

# Python installed for this user by this app or by this script; the app uses the same place.
OWN="${XDG_DATA_HOME:-$HOME/.local/share}/local-model-manager/python"

works() { "$1" -c 'import sys, tkinter; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; }

find_python() {
    for PY in python3 python "$OWN/current/bin/python3"; do
        if works "$PY"; then return 0; fi
    done
    return 1
}

# Unpack the copy of Python in the offline folder, which is in or next to this app's folder.
install_saved_python() {
    case "$(uname -s) $(uname -m)" in
        "Linux x86_64") kind=x86_64-unknown-linux-gnu ;;
        "Linux aarch64"|"Linux arm64") kind=aarch64-unknown-linux-gnu ;;
        "Darwin arm64") kind=aarch64-apple-darwin ;;
        "Darwin x86_64") kind=x86_64-apple-darwin ;;
        *) return 1 ;;
    esac
    for file in ./*/programs/python/*/cpython-*-"$kind"-install_only_stripped.tar.gz \
                ../programs/python/*/cpython-*-"$kind"-install_only_stripped.tar.gz \
                ../*/programs/python/*/cpython-*-"$kind"-install_only_stripped.tar.gz; do
        [ -f "$file" ] || continue
        # The checksum was saved with the download.
        sum=$( (sha256sum "$file" 2>/dev/null || shasum -a 256 "$file") | cut -d ' ' -f 1)
        if [ -z "$sum" ] || ! grep -qs "sha256:$sum" "$(dirname "$file")"/../*.json; then
            echo "$file is damaged or incomplete, so it is not used." >&2
            continue
        fi
        version=$(basename "$(dirname "$file")")
        echo "Installing Python $version for your account in $OWN"
        mkdir -p "$OWN"
        work=$(mktemp -d "$OWN/unpack.XXXXXX")
        if tar -xzf "$file" -C "$work" && [ -x "$work/python/bin/python3" ]; then
            [ -e "$OWN/$version" ] || mv "$work/python" "$OWN/$version"
            rm -rf "$work"
            rm -f "$OWN/current"
            ln -s "$OWN/$version" "$OWN/current"
            return 0
        fi
        rm -rf "$work"
    done
    return 1
}

if ! find_python && ! { install_saved_python && find_python; }; then
    if command -v python3 >/dev/null 2>&1; then
        echo "ERROR: Python 3.10 or newer with its window library, tkinter, is needed. This computer has:" >&2
        python3 --version >&2
        python3 -c 'import tkinter' 2>&1 | tail -n 1 >&2 || true
    else
        echo "ERROR: Python 3 was not found." >&2
    fi
    if command -v dnf >/dev/null 2>&1; then
        hint="sudo dnf install python3-tkinter"
    elif command -v apt-get >/dev/null 2>&1; then
        hint="sudo apt install python3-tk"
    elif command -v pacman >/dev/null 2>&1; then
        hint="sudo pacman -S python tk"
    elif command -v zypper >/dev/null 2>&1; then
        hint="sudo zypper install python3-tk"
    elif command -v brew >/dev/null 2>&1; then
        hint="brew install python-tk"
    else
        hint="install Python 3 and its tkinter package"
    fi
    echo "Without admin rights: on a computer where this app works, open Models > Programs," >&2
    echo "download Python for this computer, and copy the offline folder next to this app." >&2
    echo "Or: $hint" >&2
    echo "Then run this again." >&2
    exit 1
fi

exec "$PY" launcher.py
