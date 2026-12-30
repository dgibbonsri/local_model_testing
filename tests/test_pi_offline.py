import base64
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest import mock

from model_testing import pi, pi_offline
from model_testing.pi import PiError

HERE = pi_offline.this_computer()
SYSTEM, CHIP = pi_offline.COMPUTERS[HERE]


def checksum(data):
    return "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()


def locked(name, data=b"x", version="1.0.0", **more):
    url = f"https://registry.npmjs.org/{name}/-/{name.rpartition('/')[2]}-{version}.tgz"
    return {"version": version, "resolved": url, "integrity": checksum(data), **more}


class OfflineCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = folder.name
        os.makedirs(os.path.join(self.dir, "pi", "files"))

    def save(self, name="@me/tool", version="1.0.0", computer=HERE, files=True, extra=None):
        lock = {"packages": {"": {}, f"node_modules/{name}": locked(name, version=version, bin={"t": "t.js"}),
                             **(extra or {})}}
        packages = pi_offline._npm_packages(lock, computer)
        for p in packages.values() if files else ():
            if p["file"]:
                with open(os.path.join(self.dir, "pi", "files", p["file"]), "wb") as f:
                    f.write(b"x")
        pi_offline._save_record(self.dir, name, computer, {
            "version": version, "source": f"npm:{name}", "about": "Helps", "packages": packages, "parts": []})
        return packages


class SavingTests(OfflineCase):
    def test_only_files_for_that_computer(self):
        suits = pi_offline._suits
        self.assertTrue(suits({}, "Linux"))
        self.assertTrue(suits({"os": ["linux"], "cpu": ["x64"], "libc": ["glibc"]}, "Linux"))
        self.assertFalse(suits({"os": ["linux"], "libc": ["musl"]}, "Linux"))
        self.assertFalse(suits({"os": ["darwin"]}, "Windows"))
        self.assertFalse(suits({"cpu": ["x64"]}, "Mac (Apple chip)"))
        self.assertTrue(suits({"os": ["!win32"]}, "Linux"))
        self.assertFalse(suits({"os": ["!win32"]}, "Windows"))

    def test_reads_a_lock_file(self):
        found = pi_offline._npm_packages({"packages": {
            "": {"name": "saved"},
            "node_modules/@me/tool": locked("@me/tool", dependencies={"dep": "^1"}),
            "node_modules/@me/tool/node_modules/dep": locked("dep"),
            "node_modules/alias": {**locked("real"), "name": "real"},
            "node_modules/inside": {"version": "1.0.0", "inBundle": True},
            "node_modules/other-system": locked("other-system", os=["aix"], optional=True)}}, HERE)
        self.assertEqual(set(found), {"@me/tool@1.0.0", "dep@1.0.0", "real@1.0.0", "other-system@1.0.0"})
        self.assertEqual(found["@me/tool@1.0.0"]["file"], "@me+tool-1.0.0.tgz")
        self.assertIsNone(found["other-system@1.0.0"]["file"])

    def test_refuses_what_npm_does_not_have(self):
        for entry in ({"version": "1.0.0", "resolved": "git+ssh://git@github.com/a/b.git#1"},
                      {**locked("a"), "integrity": None}, {**locked("a"), "version": "../../x"}):
            with self.assertRaises(PiError):
                pi_offline._npm_packages({"packages": {"node_modules/a": entry}}, HERE)

    def test_list_and_replacing_a_version(self):
        self.save()
        self.save("other", files=False)
        tool, other = pi_offline.list_saved(self.dir)
        self.assertEqual((tool.name, tool.source, tool.complete, tool.size), ("@me/tool", "npm:@me/tool", True, 1))
        self.assertFalse(other.complete)
        self.save(version="1.1.0")
        self.assertEqual([s.version for s in pi_offline.list_saved(self.dir) if s.name == "@me/tool"], ["1.1.0"])
        self.assertEqual(os.listdir(os.path.join(self.dir, "pi", "files")), ["@me+tool-1.1.0.tgz"])

    def test_a_shared_file_is_kept(self):
        shared = {"node_modules/dep": locked("dep")}
        self.save("a", extra=shared)
        self.save("b", extra=shared)
        self.save("a", version="2.0.0")
        self.assertIn("dep-1.0.0.tgz", os.listdir(os.path.join(self.dir, "pi", "files")))
        self.assertTrue(all(s.complete for s in pi_offline.list_saved(self.dir)))

    def test_damaged_downloads_are_not_kept(self):
        class Reply:
            headers = {}

            def __init__(self):
                self.data = [b"bad"]

            def read(self, _size):
                return self.data.pop() if self.data else b""

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                pass
        counted = []
        with mock.patch.object(pi_offline, "_open", side_effect=lambda _url: Reply()):
            with self.assertRaisesRegex(PiError, "damaged"):
                pi_offline._download("https://x/a", os.path.join(self.dir, "a.tgz"), checksum(b"good"),
                                     lambda: False, counted.append)
            self.assertEqual(sum(counted), 0)
            pi_offline._download("https://x/a", os.path.join(self.dir, "a.tgz"), checksum(b"bad"),
                                 lambda: False, counted.append)
        self.assertEqual(sorted(os.listdir(self.dir)), ["a.tgz", "pi"])


    def test_a_changed_install_script_leaves_earlier_copies_alone(self):
        script = b""

        def get(url):
            if "/install." in url:
                return script
            if url.endswith("SHASUMS256.txt"):
                return "\n".join(f"{'0' * 64}  node-v22.1.0-linux-{chip}.tar.gz" for chip in ("x64", "arm64")).encode()
            return json.dumps({"version": "1.0.0", "packages": []}).encode()
        with (mock.patch.object(pi_offline, "_get", get), mock.patch.object(pi_offline, "_latest_tag", lambda _repo: "1.0"),
              mock.patch.object(pi_offline, "_download_all", lambda jobs, *_more: [checksum(b"x")] * len(jobs))):
            for computer, script in (("Linux", b"one"), ("Linux (ARM)", b"two")):
                pi_offline.save_pi(self.dir, computer, lambda _l: None, lambda: False)
        saved = pi_offline.list_saved(self.dir)
        self.assertEqual(len(saved), 2)
        for item in saved:
            pi_offline._checked(self.dir, item.data["installer"])  # raises PiError if it is damaged


class InstallTests(OfflineCase):
    @unittest.skipUnless(os.name == "nt", "elsewhere versions are side by side")
    def test_replacing_node_while_it_runs(self):
        current = os.path.join(self.dir, "node", "current")
        os.makedirs(current)
        program = os.path.join(current, "ping.exe")
        shutil.copyfile(os.path.join(os.environ["SystemRoot"], "System32", "ping.exe"), program)

        def unpack(_archive, work):
            os.makedirs(os.path.join(work, "node-2"))
            open(os.path.join(work, "node-2", "new"), "w").close()
        running = subprocess.Popen([program, "-n", "30", "127.0.0.1"], stdout=subprocess.DEVNULL)
        try:
            with mock.patch.object(pi_offline, "_unpack", unpack):
                pi_offline.place_folder("x", os.path.join(self.dir, "node"), "node-2")
                self.assertEqual(os.listdir(current), ["new"])
        finally:
            running.kill()
            running.wait()
        with mock.patch.object(pi_offline, "_unpack", unpack), open(os.path.join(current, "new")):
            with mock.patch("time.sleep"), self.assertRaisesRegex(PiError, "in use"):
                pi_offline.place_folder("x", os.path.join(self.dir, "node"), "node-2")
        self.assertEqual(os.listdir(os.path.join(self.dir, "node")), ["current"])  # and the leftovers are gone

    def test_library_answers_like_npm(self):
        self.save(extra={"node_modules/dep": locked("dep"),
                         "node_modules/@me/tool/node_modules/dep": locked("dep", version="1.10.0"),
                         "node_modules/x/node_modules/dep": locked("dep", version="1.9.0")})
        item = pi_offline.list_saved(self.dir)[0]
        with pi_offline._Library(self.dir, item.data) as address:
            with urllib.request.urlopen(f"{address}/@me%2Ftool") as reply:
                tool = json.load(reply)
            with urllib.request.urlopen(f"{address}/dep") as reply:
                self.assertEqual(json.load(reply)["dist-tags"]["latest"], "1.10.0")
            self.assertEqual(tool["versions"]["1.0.0"]["bin"], {"t": "t.js"})
            dist = tool["versions"]["1.0.0"]["dist"]
            self.assertTrue(dist["tarball"].startswith("https://registry.npmjs.org/"))
            with urllib.request.urlopen(address + "/@me/tool/-/tool-1.0.0.tgz") as reply:
                self.assertEqual(reply.read(), b"x")
            for path in ("/nothing", "/../saved", "/%2e%2e/saved"):
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    urllib.request.urlopen(address + path)
                caught.exception.close()

    def test_uses_the_folder_and_pi_itself(self):
        self.save()
        item = pi_offline.list_saved(self.dir)[0]
        with mock.patch.object(pi, "run") as run:
            self.assertEqual(pi_offline.install(item, self.dir, lambda _l: None, lambda: False), "")
        self.assertEqual(run.call_args.args[0], ["install", "npm:@me/tool"])
        self.assertTrue(run.call_args.kwargs["env"]["npm_config_registry"].startswith("http://127.0.0.1:"))

    def test_setup_steps_that_need_internet_are_skipped(self):
        self.save(extra={"node_modules/native": locked("native", hasInstallScript=True)})
        item = pi_offline.list_saved(self.dir)[0]
        with mock.patch.object(pi, "run", side_effect=[PiError("no network"), ""]) as run:
            self.assertIn("skipped", pi_offline.install(item, self.dir, lambda _l: None, lambda: False))
        self.assertEqual(run.call_args.kwargs["env"]["npm_config_ignore_scripts"], "true")

    def test_refuses_the_wrong_computer_missing_files_and_odd_names(self):
        other = next(c for c in pi_offline.COMPUTERS if c != HERE)
        self.save("a", computer=other)
        self.save("b", files=False)
        a, b = pi_offline.list_saved(self.dir)
        with self.assertRaisesRegex(PiError, "for " + other.replace("(", r"\(").replace(")", r"\)")):
            pi_offline.install(a, self.dir, None, None)
        with self.assertRaisesRegex(PiError, "missing"):
            pi_offline.install(b, self.dir, None, None)
        for name in ("../x", "/etc/passwd", "a/b", "", None, "..", "a\\b"):
            with self.assertRaises(PiError):
                pi_offline._file(self.dir, name)

    def test_damaged_records_are_ignored(self):
        self.save()
        saved = os.path.join(self.dir, "pi", "saved")
        for i, text in enumerate(("{", "[]", '{"name": "x"}')):
            with open(os.path.join(saved, f"bad{i}.json"), "w") as f:
                f.write(text)
        self.assertEqual(len(pi_offline.list_saved(self.dir)), 1)
        self.assertEqual(pi_offline.list_saved(os.path.join(self.dir, "nowhere")), [])


if __name__ == "__main__":
    unittest.main()
