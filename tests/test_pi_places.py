import os
import tempfile
import unittest
from unittest import mock

from model_testing import pi, pi_places
from model_testing.pi_places import AGENT


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = folder.name
        patch = mock.patch.dict(os.environ, HOME=self.home, USERPROFILE=self.home, SHELL="/bin/bash")
        patch.start()
        self.addCleanup(patch.stop)
        for name in (*pi_places.VARIABLES, "XDG_CONFIG_HOME", "ZDOTDIR"):
            os.environ.pop(name, None)

    def path(self, *names):
        return os.path.join(self.home, *names)

    def write(self, name, text):
        os.makedirs(os.path.dirname(self.path(name)), exist_ok=True)
        with open(self.path(name), "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def read(self, name):
        with open(self.path(name), encoding="utf-8", newline="") as f:
            return f.read()


@unittest.skipIf(os.name == "nt", "Windows has no shell startup files")
class ShellTests(Case):
    def test_found_when_started_from_an_icon(self):
        for line, value in (('export PI_CODING_AGENT_DIR="$HOME/my pi"', self.path("my pi")),
                            ("export PI_CODING_AGENT_DIR=~/pi  # moved", self.path("pi")),
                            ("PI_CODING_AGENT_DIR='/x/$y'", "/x/$y")):
            os.environ.pop(AGENT, None)
            self.write(".bashrc", f"alias a=b\n{line}\n#export PI_CODING_AGENT_DIR=/old\n")
            pi_places.load()
            self.assertEqual(pi.agent_dir(), value)
            self.assertEqual(pi_places.current(AGENT), (value, self.path(".bashrc")))

    def test_set_change_and_remove_leave_the_rest(self):
        self.write(".bashrc", "alias a=b")  # no line break at the end
        os.chmod(self.path(".bashrc"), 0o600)
        self.assertEqual(pi_places.save(AGENT, "/data/my pi"), self.path(".bashrc"))
        self.assertEqual(self.read(".bashrc"), "alias a=b\nexport PI_CODING_AGENT_DIR='/data/my pi'\n")
        self.assertEqual(os.stat(self.path(".bashrc")).st_mode & 0o777, 0o600)
        self.assertEqual(os.environ[AGENT], "/data/my pi")
        pi_places.save(AGENT, "/other")
        self.assertEqual(self.read(".bashrc"), "alias a=b\nexport PI_CODING_AGENT_DIR=/other\n")
        pi_places.save(AGENT, "")
        self.assertEqual(self.read(".bashrc"), "alias a=b\n")
        self.assertEqual(pi.agent_dir(), self.path(".pi", "agent"))

    def test_line_in_a_block_keeps_the_file_valid(self):
        self.write(".profile", f"if true; then\n  export {AGENT}=/a\nfi\n")
        pi_places.save(AGENT, "")
        self.assertEqual(self.read(".profile"), "if true; then\n  :\nfi\n")

    def test_unclear_lines_are_refused(self):
        text = f'[ -d /a ] && export {AGENT}=/a\n'
        self.write(".bashrc", text)
        with self.assertRaisesRegex(pi.PiError, "by hand"):
            pi_places.save(AGENT, "/b")
        self.assertEqual(self.read(".bashrc"), text)

    def test_other_shells(self):
        with mock.patch.dict(os.environ, SHELL="/usr/bin/fish"):
            pi_places.save(AGENT, "/a b")
            self.assertEqual(self.read(".config/fish/config.fish"), f"set -gx {AGENT} '/a b'\n")
            self.assertEqual(pi_places._from_files(AGENT)[0], "/a b")
        with mock.patch.dict(os.environ, SHELL="/bin/zsh"):
            pi_places.save(AGENT, "/z")
            self.assertEqual(self.read(".zshenv"), f"export {AGENT}=/z\n")


@unittest.skipUnless(os.name == "nt", "needs the Windows registry")
class WindowsTests(Case):
    def test_user_variable(self):
        name = "MODEL_TESTING_CHECK"  # not Pi's own, so nothing real is changed
        self.addCleanup(pi_places._to_registry, name, "")
        with mock.patch.object(pi_places, "VARIABLES", (name,)):
            pi_places.save(name, r"C:\my pi")
            os.environ.pop(name)
            pi_places.load()  # as in a newly started app
            self.assertEqual(os.environ[name], r"C:\my pi")
            self.assertEqual(pi_places.current(name), (r"C:\my pi", "Windows user variable"))
            pi_places.save(name, "")
            self.assertEqual(pi_places.current(name), ("", ""))


class CopyTests(Case):
    def test_everything_but_the_program(self):
        for name in ("old/settings.json", "old/skills/a/SKILL.md", "old/install/x", "old/bin/pi"):
            self.write(name, "old")
        self.write("new/skills/a/SKILL.md", "mine")
        pi_places.copy_settings(self.path("old"), self.path("new"))
        self.assertEqual(sorted(os.listdir(self.path("new"))), ["settings.json", "skills"])
        self.assertEqual(self.read("new/skills/a/SKILL.md"), "mine")
        self.assertTrue(os.path.exists(self.path("old", "settings.json")))
        with self.assertRaises(pi.PiError):
            pi_places.copy_settings(self.path("old"), self.path("old", "inside"))
