"""Saving Ollama, Python and Node.js to a folder and installing them for this user."""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

from model_testing import pi, pi_offline, pi_places, programs
from model_testing.ollama_client import Cancelled, OllamaError

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LINUX = sys.platform.startswith("linux")


def content(name):
    return name.encode() * 100


def release(program="ollama", version="1.2.3"):
    names = {"ollama": programs.OLLAMA, "python": {c: (f"python-{version}-{c[:3]}.tar.gz",) for c in programs.COMPUTERS},
             "node": {c: (f"node-v{version}-{e}",) for c, e in programs.NODE.items()}}[program]
    return programs.Release(version, {c: [
        (n, f"{programs.SAFE[program][0]}{version}/{n}", len(content(n)),
         "sha256:" + hashlib.sha256(content(n)).hexdigest()) for n in files] for c, files in names.items()})


def fake_download(files, folder, on_progress=None, should_stop=None):
    for url, _digest, _size, target in files:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "wb") as f:
            f.write(content(url.rsplit("/", 1)[1]))


def archive(path, top, *programs_in_bin):
    """A .tar.gz with small scripts in top/bin."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with tarfile.open(path, "w:gz") as tar:
        for name in programs_in_bin:
            text = f"#!/bin/sh\necho {name} \"$@\"\n".encode()
            info = tarfile.TarInfo("/".join(filter(None, [top, "bin", name])))
            info.size, info.mode = len(text), 0o755
            tar.addfile(info, io.BytesIO(text))
    with open(path, "rb") as f:
        return "sha256:" + hashlib.sha256(f.read()).hexdigest()


class Folder(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = os.path.join(work.name, "offline")
        self.home = os.path.join(work.name, "home")
        os.makedirs(self.home)
        patch = mock.patch("model_testing.programs.download_files", fake_download)
        patch.start()
        self.addCleanup(patch.stop)

    def files(self):
        return sorted(f for _, _, names in os.walk(self.folder) for f in names if not f.endswith(".json"))

    def test_save_replace_and_delete(self):
        self.assertEqual(programs.saved(self.folder), {})
        for computer in ("Linux", programs.AMD, "Windows", "Windows (ARM)"):
            programs.download("ollama", computer, self.folder, release())
        programs.download("node", "Linux", self.folder, release("node"))
        copies = programs.saved(self.folder)
        self.assertEqual(len(copies), 5)
        self.assertTrue(all(c.complete and c.version == "1.2.3" for c in copies.values()))
        self.assertGreater(programs.delete_saved(self.folder, "ollama", programs.AMD), 0)
        self.assertEqual(programs.delete_saved(self.folder, "ollama", "Windows (ARM)"), 0)  # Windows needs it
        self.assertEqual(self.files(), ["OllamaSetup.exe", "node-v1.2.3-linux-x64.tar.gz", "ollama-linux-amd64.tar.zst"])
        programs.download("ollama", "Windows", self.folder, release(version="1.3.0"))
        self.assertEqual(self.files().count("OllamaSetup.exe"), 1)  # the old one is gone
        self.assertEqual(programs.saved(self.folder)["ollama", "Windows"].version, "1.3.0")
        for program, computer in list(programs.saved(self.folder)):
            programs.delete_saved(self.folder, program, computer)
        self.assertEqual(self.files(), [])
        with self.assertRaisesRegex(OllamaError, "Could not delete"):
            programs.delete_saved(self.folder, "node", "Linux")

    def test_pi_is_saved_installed_and_deleted_like_the_others(self):
        def save(folder, computer, on_line, stopped):
            on_line("Downloading")
            os.makedirs(pi_offline._files(folder), exist_ok=True)
            names = {"node": "node.zip" if computer == "Windows" else "node.tar.gz", "installer": "shared.sh"}
            for name in names.values():
                with open(pi_offline._file(folder, name), "w") as f:
                    f.write("x")
            pi_offline._save_record(folder, pi.PI_PACKAGE, computer, {
                "version": "1.2.3", "packages": {}, **{k: {"file": n, "integrity": ""} for k, n in names.items()}})
        lines = []
        with mock.patch.object(pi_offline, "save_pi", save):
            for computer in ("Windows", programs.AMD):
                programs.download("pi", computer, self.folder, None, lambda *a: lines.append(a))
        self.assertEqual(lines[0], ("Downloading", 0, 0))
        copies = programs.saved(self.folder)
        self.assertEqual(set(copies), {("pi", "Windows"), ("pi", "Linux"), ("pi", programs.AMD)})
        self.assertEqual({(c.version, c.size, c.complete) for c in copies.values()}, {("1.2.3", 2, True)})
        with mock.patch.object(pi_offline, "install", return_value="A remark.") as run:
            self.assertEqual(programs.install("pi", copies["pi", "Linux"]), "A remark.")
            self.assertEqual(run.call_args.args[1], self.folder)
            for error, raised in ((pi.PiError("no"), OllamaError), (pi.PiStopped(), Cancelled)):
                run.side_effect = error
                with self.assertRaises(raised):
                    programs.install("pi", copies["pi", "Linux"])
        self.assertEqual(programs.delete_saved(self.folder, "pi", "Windows"), 1)  # Linux needs the other file
        self.assertEqual(self.files(), ["node.tar.gz", "shared.sh"])
        programs.delete_saved(self.folder, "pi", "Linux")
        self.assertEqual(self.files(), [])

    def test_bad_records_are_ignored(self):
        os.makedirs(os.path.join(self.folder, "programs", "node"))
        good = {"name": "node.zip", "size": 1, "digest": "sha256:" + "0" * 64}
        for data in ([], {"version": "../..", "files": [good]}, {"version": "1.0", "files": []},
                     {"version": "1.0", "files": [{**good, "name": "../evil.exe"}]}):
            with open(programs._record(self.folder, "node", "Windows"), "w", encoding="utf-8") as f:
                json.dump(data, f)
            self.assertEqual(programs.saved(self.folder), {})

    def test_damaged_copy_is_not_installed(self):
        programs.download("node", "Windows", self.folder, release("node"))
        copy = programs.saved(self.folder)["node", "Windows"]
        with open(copy.files[0][0], "r+b") as f:
            f.write(b"x")
        with mock.patch("model_testing.programs._install_node") as run, \
                self.assertRaisesRegex(OllamaError, "damaged"):
            programs.install("node", copy)
        run.assert_not_called()

    def test_windows_installers_are_for_this_user(self):
        with mock.patch("model_testing.programs._run_quietly", return_value=0) as run, \
                mock.patch.object(programs.os, "name", "nt"), \
                mock.patch.dict(os.environ, LOCALAPPDATA=self.home):
            programs._install_python("python.exe", "3.14.1")
            self.assertIn("InstallAllUsers=0", run.call_args[0][0])
            self.assertIn("InstallLauncherAllUsers=0", run.call_args[0][0])
            programs._install_ollama_windows("OllamaSetup.exe")
            self.assertIn("/VERYSILENT", run.call_args[0][0])
            run.return_value = 5
            with self.assertRaisesRegex(OllamaError, "code 5"):
                programs._install_python("python.exe", "3.14.1")

    def user(self, **more):
        """This user has an empty home folder and only the system's own commands."""
        tools = os.path.join(self.home, "tools")
        os.makedirs(tools, exist_ok=True)
        for tool in ("sh", "tar", "gzip", "mkdir", "rm", "mv", "cat", "test", "id", "zstd", "dirname", "basename",
                     "uname", "mktemp", "ln", "sha256sum", "shasum", "cut", "grep", "tail", "touch"):
            if shutil.which(tool) and not os.path.lexists(os.path.join(tools, tool)):
                os.symlink(shutil.which(tool), os.path.join(tools, tool))
        return {"HOME": self.home, "PATH": tools, "XDG_DATA_HOME": "", "XDG_CONFIG_HOME": "", **more}

    @unittest.skipIf(os.name == "nt", "Linux and Mac")
    def test_node_and_python_go_in_the_home_folder(self):
        node = os.path.join(self.folder, "node-v9.1.0-linux-x64.tar.gz")
        archive(node, "node-v9.1.0-linux-x64", "node", "npm", "npx")
        python = os.path.join(self.folder, "cpython.tar.gz")
        archive(python, "python", "python3", "python3.14")
        with mock.patch.dict(os.environ, self.user()):
            self.assertIn("PATH", programs._install_node(node))
            programs._install_python(python, "3.14.1")
            for command in ("node", "npm", "npx", "python3", "python3.14"):
                out = subprocess.run([os.path.join(self.home, ".local", "bin", command), "hi"], capture_output=True, text=True)
                self.assertEqual(out.stdout, f"{command} hi\n")
            self.assertTrue(programs.installed("node").ours)
            self.assertTrue(os.path.samefile(shutil.which("node", path=pi.environment()["PATH"]),
                                             os.path.join(self.home, ".local", "bin", "node")))

    @unittest.skipIf(os.name == "nt", "Linux and Mac")
    def test_existing_commands_are_not_hidden(self):
        env = self.user()
        os.symlink(shutil.which("true"), os.path.join(env["PATH"], "node"))
        node = os.path.join(self.folder, "node-v9.1.0-linux-x64.tar.gz")
        archive(node, "node-v9.1.0-linux-x64", "node", "npm")
        with mock.patch.dict(os.environ, env):
            programs._install_node(node)
        self.assertEqual(os.listdir(os.path.join(self.home, ".local", "bin")), ["npm"])

    @unittest.skipUnless(LINUX, "Linux only")
    def test_ollama_as_a_user_service(self):
        env, calls = self.user(), os.path.join(self.home, "calls")
        with open(os.path.join(env["PATH"], "systemctl"), "w") as f:
            f.write(f'#!/bin/sh\necho "$@" >> {calls}\n[ "$2" != cat ]\n')
        os.chmod(f.name, 0o755)
        good, bad = os.path.join(self.folder, "good.tar.gz"), os.path.join(self.folder, "bad.tar.gz")
        archive(good, "", "ollama")
        archive(bad, "", "something-else")
        with mock.patch.dict(os.environ, env), \
                mock.patch("model_testing.programs.find_ollama", return_value=None), \
                mock.patch("model_testing.programs._unpacker", lambda paths: ["gzip", "-dc", *paths]):
            self.assertFalse(programs.needs_admin("ollama"))
            self.assertEqual(programs._install_ollama_linux([good]), "")
            with self.assertRaisesRegex(OllamaError, "put back"):
                programs._install_ollama_linux([bad])
        self.assertTrue(os.path.isfile(os.path.join(self.home, ".local", "bin", "ollama")))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".local", "lib", "ollama.previous")))
        with open(os.path.join(self.home, ".config", "systemd", "user", "ollama.service")) as f:
            unit = f.read()
        self.assertIn(f'ExecStart="{self.home}/.local/bin/ollama" serve', unit)
        self.assertNotIn("User=", unit)
        with open(calls) as f:
            self.assertTrue(all(line.startswith("--user ") for line in f))

    @unittest.skipUnless(LINUX, "Linux only")
    def test_only_a_system_wide_ollama_needs_admin_rights(self):
        for path, admin, problem in ((None, False, ""), ("/usr/local/bin/ollama", True, ""),
                                     ("/usr/bin/true", False, "another way")):
            with mock.patch("model_testing.programs.find_ollama", return_value=path), \
                    mock.patch("os.path.realpath", lambda p: p), \
                    mock.patch("shutil.which", return_value="/usr/bin/pkexec"):
                self.assertEqual(programs.needs_admin("ollama"), admin)
                self.assertIn(problem, programs.cannot_install("ollama"))
                self.assertEqual(bool(problem), bool(programs.cannot_install("ollama")))
                self.assertFalse(programs.needs_admin("python") or programs.needs_admin("node"))

    @unittest.skipUnless(LINUX, "Linux only")
    def test_launch_script_installs_python_from_the_folder(self):
        """On a computer without Python; the offline folder is next to the app."""
        app = os.path.join(self.home, "app")
        os.makedirs(app)
        shutil.copy(os.path.join(ROOT, "launch.sh"), app)
        kind = programs.PYTHON_OTHERS[programs.this_computer()]
        folder = os.path.join(self.home, "my copy", "programs", "python")
        path = os.path.join(folder, "3.14.1", f"cpython-3.14.1+1-{kind}-install_only_stripped.tar.gz")
        digest = archive(path, "python", "python3")

        def launch():
            bash = shutil.which("bash")
            return subprocess.run([bash, os.path.join(app, "launch.sh")], env=env, capture_output=True, text=True)
        env = self.user()
        found = launch()
        self.assertEqual(found.returncode, 1)
        self.assertIn("damaged", found.stderr)  # its checksum isn't on record
        self.assertIn("open Programs", found.stderr)
        with open(os.path.join(folder, "linux.json"), "w") as f:
            json.dump({"digest": digest}, f)
        for _ in range(2):  # the second time it is already installed
            found = launch()
            self.assertIn("python3 launcher.py", found.stdout, found.stderr)
        self.assertNotIn("Installing", found.stdout)

    def test_newest_versions(self):
        digest, sha = "sha256:" + "a" * 64, "a" * 64
        ollama = [{"name": n, "browser_download_url": programs.SAFE["ollama"][0] + n, "size": 5, "digest": digest}
                  for n in {n for names in programs.OLLAMA.values() for n in names}]
        builds = [{"name": n, "browser_download_url": programs.SAFE["python"][1] + n, "size": 5, "digest": digest}
                  for kind in programs.PYTHON_OTHERS.values() for v in ("3.13.9", "3.14.7")
                  for n in [f"cpython-{v}+2026-{kind}-install_only_stripped.tar.gz"]]
        answers = {
            "ollama/ollama": {"tag_name": "v2.0.1", "assets": ollama},
            "python-build-standalone": {"tag_name": "2026", "assets": builds},
            "slug=python-3147": [{"resource_uri": "https://www.python.org/api/v2/downloads/release/77/"}],
            "release=77": [{"url": f"{programs.SAFE['python'][0]}python-3.14.7-{chip}.exe", "filesize": 6,
                            "sha256_sum": sha} for chip in ("amd64", "arm64")],
            "index.json": [{"version": "v27.0.0", "lts": False}, {"version": "v26.1.0", "lts": "Name"}]}

        def answer(_method, url, **_):
            if url.endswith("SHASUMS256.txt"):
                return "\n".join(f"{sha}  node-v26.1.0-{e}" for e in programs.NODE.values()), 200
            return json.dumps(next(a for part, a in answers.items() if part in url)), 200
        with mock.patch("model_testing.programs._request_json", answer), \
                mock.patch("model_testing.programs._file_size", return_value=7):
            for program, version, size in (("ollama", "2.0.1", 10), ("python", "3.14.7", 5), ("node", "26.1.0", 7)):
                found = programs.latest(program)
                self.assertEqual((found.version, set(found.files), found.size(programs.AMD)),
                                 (version, set(programs.COMPUTERS), size))
            ollama[0]["browser_download_url"] = "https://example.com/x"
            answers["index.json"] = []
            for program in ("ollama", "node"):
                with self.assertRaisesRegex(OllamaError, "could not be read"):
                    programs.latest(program)

    def test_installed_version(self):
        printed = mock.Mock(stdout="ollama version is 0.40.1\nWarning: client version is 0.40.2\n", stderr="")
        with mock.patch("model_testing.programs.find_ollama", return_value="ollama"), \
                mock.patch("subprocess.run", return_value=printed):
            self.assertEqual(programs.installed("ollama").version, "0.40.2")
        with mock.patch("model_testing.programs.find_ollama", return_value=None):
            self.assertEqual(programs.installed("ollama").version, "")

    def test_installing_trusts_system_certificates_but_never_any(self):
        for value, windows, saved in (("", True, ["1"]), ("0", True, []), ("1", True, []), ("", False, [])):
            asked = []
            with (mock.patch.object(pi_places, "WINDOWS", windows),
                  mock.patch.object(pi_places, "current", lambda name: (asked.append(name) or value, "")),
                  mock.patch.object(pi_places, "save") as save):
                pi_places.trust_system_certificates()
            self.assertEqual(save.call_args_list, [mock.call("NODE_USE_SYSTEM_CA", v) for v in saved])
            self.assertNotIn(pi_places.NO_CERTIFICATES, asked)

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_windows_path_is_extended_once(self):
        import winreg
        key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_SET_VALUE)
        self.addCleanup(key.Close)
        try:
            before = winreg.QueryValueEx(key, "Path")
            self.addCleanup(lambda: winreg.SetValueEx(key, "Path", 0, before[1], before[0]))
        except FileNotFoundError:
            before = ("", winreg.REG_EXPAND_SZ)
            self.addCleanup(lambda: winreg.DeleteValue(key, "Path"))
        for _ in range(2):
            pi_places.add_to_path([self.home])
        value, kind = winreg.QueryValueEx(key, "Path")
        self.assertEqual((value, kind), (";".join(filter(None, [before[0].rstrip(";"), self.home])), before[1]))


if __name__ == "__main__":
    unittest.main()
