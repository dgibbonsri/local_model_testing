"""Download and really install Python and Node.js for this user. Meant for GitHub's computers.

Run with:  python -m tests.real_installs
Ollama is left out because of its size.
"""
import glob
import os
import subprocess
import sys
import tempfile

from model_testing import pi, pi_places, programs


def main():
    if not os.environ.get("CI"):
        sys.exit("This installs programs, so it only runs on GitHub's computers.")
    computer = programs.this_computer()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        for program in ("node", "python"):
            release = programs.latest(program)
            programs.download(program, computer, folder, release)
            print(program, release.version, programs.install(program, programs.saved(folder)[program, computer]))
            if program == "node":
                path = os.path.join(pi.node_folder(), "current", "node.exe" if os.name == "nt" else "bin/node")
                if os.name == "nt":
                    assert pi_places.current(pi_places.SYSTEM_CERTIFICATES) == ("1", "Windows user variable")
                    assert not pi_places.accepts_any_certificate()
            elif os.name == "nt":
                (path,) = glob.glob(os.path.join(os.environ["LOCALAPPDATA"], "Programs", "Python", "Python314*",
                                                 "python.exe"))
            else:
                path = os.path.join(programs.python_folder(), "current", "bin", "python3")
            printed = subprocess.run([path, "--version"], capture_output=True, text=True, check=True).stdout
            print(path, printed)
            assert release.version in printed
        subprocess.run([path, "-c", "import tkinter"], check=True)


if __name__ == "__main__":
    main()
