import contextlib
import io
import json
import os
import stat
import unittest
import zipfile
from unittest import mock

from model_testing import pi, skills
from model_testing.pi import PiError
from tests.test_pi import PiCase


class SkillCase(PiCase):
    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.dir, "home")
        patch = mock.patch.dict(os.environ, HOME=self.home, USERPROFILE=self.home)
        patch.start()
        self.addCleanup(patch.stop)

    def skill(self, folder, name="pdf", about="Reads PDFs", **files):
        self.write(f"{folder}/SKILL.md", f"---\nname: {name}\ndescription: {about}\n---\nDo it.\n")
        for file, text in files.items():
            self.write(f"{folder}/{file}", text)
        return os.path.join(self.dir, *folder.split("/"))

    def github(self, files, link=None):
        """Pretend that codeload.github.com has a repository with these files."""
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            for path, text in files.items():
                item = zipfile.ZipInfo(f"repo-HEAD/{path}")
                item.external_attr = (0o100755 if path.endswith(".sh") else 0o100644) << 16
                archive.writestr(item, text)
            if link:
                item = zipfile.ZipInfo(f"repo-HEAD/{link}")
                item.external_attr = (stat.S_IFLNK | 0o777) << 16
                archive.writestr(item, "/etc/passwd")
        return mock.patch.object(skills, "_open", side_effect=lambda _url: contextlib.closing(
            io.BytesIO(data.getvalue())))

    def read_text(self, name):
        with open(os.path.join(self.dir, name), encoding="utf-8") as f:
            return f.read()

    def names(self):
        return [s.name for s in skills.installed()]


def text(name, about="x", body="Do it."):
    return f"---\nname: {name}\ndescription: {about}\n---\n{body}\n"


QUIET = (lambda _line: None, lambda: False)


class ReadingTests(SkillCase):
    def test_description_forms(self):
        for top, expected in (("description: Plain: with colon", "Plain: with colon"),
                              ('description: "Say \\"hi\\""', 'Say "hi"'), ("description: 'It''s'", "It's"),
                              ("description: >-\n  Two\n  lines\nlicense: MIT", "Two lines"),
                              ("license: MIT", "")):
            self.assertEqual(skills._describe(f"---\nname: a\n{top}\n---\nbody").get("description", ""), expected)
        self.assertEqual(skills._describe("no top\n---\nname: x\n---"), {})

    def test_finds_them_where_pi_does(self):
        self.skill("skills/group/one", "one")
        self.skill("skills/group/one/inner", "inner")
        self.skill("home/.agents/skills/two", "two")
        self.skill("elsewhere/three", "three")
        self.skill("npm/node_modules/tool/skills/four", "four")
        self.write("npm/node_modules/tool/package.json", {"pi": {"skills": ["./skills"]}})
        self.write("settings.json", {"packages": ["npm:tool"], "skills": ["elsewhere"]})
        found = {s.name: s for s in skills.installed()}
        self.assertEqual(set(found), {"one", "two", "three", "four"})
        self.assertTrue(found["two"].shared)
        self.assertEqual(found["four"].package, "tool")
        self.write("settings.json", {"packages": [{"source": "npm:tool", "skills": []}]})
        self.assertNotIn("four", self.names())

    def test_repository_addresses(self):
        for typed in ("a/b", "https://github.com/a/b", "github.com/a/b.git", "https://github.com/a/b/tree/main/x"):
            self.assertEqual(skills.repo_of(typed), "a/b")
        for typed in ("pdf", "two words", "../..", "a/b c"):
            self.assertIsNone(skills.repo_of(typed))


class ChangingTests(SkillCase):
    def test_install_edit_update_remove(self):
        with self.github({"skills/pdf/SKILL.md": text("pdf"), "skills/pdf/run.sh": "echo", "README.md": "x",
                          "skills/doc/SKILL.md": text("doc")}, link="skills/pdf/secret"):
            self.assertEqual([f["name"] for f in skills.list_repository("a/b", *QUIET)], ["doc", "pdf"])
            self.assertEqual(skills.install("pdf", "a/b", "", *QUIET), "pdf")
            with self.assertRaisesRegex(PiError, "already installed"):
                skills.install("pdf", "a/b", "", *QUIET)
            with self.assertRaisesRegex(PiError, "not found"):
                skills.install("other", "a/b", "", *QUIET)
            skill = skills.installed()[0]
            self.assertEqual((skill.repo, skill.path, skill.changed), ("a/b", "skills/pdf", False))
            self.assertEqual(sorted(os.listdir(skill.folder)), [".source.json", "SKILL.md", "run.sh"])
            if os.name != "nt":
                self.assertTrue(os.access(os.path.join(skill.folder, "run.sh"), os.X_OK))
            self.assertEqual(skills.update([skill], *QUIET), [])
            self.write("skills/pdf/run.sh", "echo mine")
            self.assertTrue(skills.installed()[0].changed)
        with self.github({"moved/pdf/SKILL.md": text("pdf", "New")}):
            self.assertEqual(skills.update(skills.installed(), *QUIET), ["pdf"])
        skill = skills.installed()[0]
        self.assertEqual((skill.about, skill.path, skill.changed), ("New", "moved/pdf", False))
        self.assertEqual(os.listdir(skills.skills_dir()), ["pdf"])
        skills.remove(skill)
        self.assertEqual(self.names(), [])

    def test_one_that_was_moved_does_not_stop_the_others(self):
        with self.github({"gone/SKILL.md": text("gone"), "pdf/SKILL.md": text("pdf")}):
            for name in ("gone", "pdf"):
                skills.install(name, "a/b", "", *QUIET)
        with self.github({"pdf/SKILL.md": text("pdf", "New")}), self.assertRaisesRegex(
                PiError, "Updated pdf. gone was not found"):
            skills.update(skills.installed(), *QUIET)
        self.assertEqual({s.name: s.about for s in skills.installed()}, {"gone": "x", "pdf": "New"})

    def test_failed_update_keeps_the_old_one(self):
        with self.github({"pdf/SKILL.md": text("pdf")}):
            skills.install("pdf", "a/b", "", *QUIET)
        self.write("skills/pdf/mine.md", "keep")
        rename = os.rename

        def locked(source, target):
            if os.path.basename(source) == "new":
                raise PermissionError(13, "in use")
            rename(source, target)
        with (self.github({"pdf/SKILL.md": text("pdf", "New")}), mock.patch("os.rename", locked),
              mock.patch("time.sleep"), self.assertRaisesRegex(PiError, "in use")):
            skills.update(skills.installed(), *QUIET)
        self.assertEqual(os.listdir(skills.skills_dir()), ["pdf"])
        self.assertEqual(self.read_text("skills/pdf/mine.md"), "keep")

    def test_links_to_another_drive_are_left_out(self):
        folder = self.skill("skills/pdf")
        with mock.patch("os.path.commonpath", side_effect=ValueError("Paths don't have the same drive")):
            self.assertEqual(skills._files(folder), [])

    @unittest.skipIf(os.name == "nt", "links need special rights on Windows")
    def test_links(self):
        real = self.skill("mine/pdf", **{"notes.md": "keep"})
        os.symlink("/etc/hostname", os.path.join(real, "outside"))
        os.makedirs(skills.skills_dir())
        os.symlink(real, os.path.join(skills.skills_dir(), "pdf"))
        skill = skills.installed()[0]
        self.assertTrue(skill.linked)
        skills.save(skill, os.path.join(self.dir, "usb"))
        saved = os.path.join(self.dir, "usb", "pi", "skills", "pdf")
        self.assertFalse(os.path.islink(saved))
        self.assertEqual(sorted(os.listdir(saved)), ["SKILL.md", "notes.md"])
        skills.remove(skill)
        self.assertTrue(os.path.exists(os.path.join(real, "notes.md")))

    def test_package_skills_are_not_removed(self):
        folder = self.skill("p")
        with self.assertRaisesRegex(PiError, "belongs to"):
            skills.remove(skills.read_skill(folder, package="tool"))
        self.assertTrue(os.path.exists(folder))

    def test_offline_folder(self):
        usb = os.path.join(self.dir, "usb")
        with self.github({"SKILL.md": text("whole-repo"), "a.txt": "1"}):
            self.assertEqual(skills.save_from("whole-repo", "a/b", "", usb, *QUIET), "whole-repo")
        self.assertEqual(self.names(), [])
        saved = skills.list_saved(usb)[0]
        skills.install_saved(saved)
        mine = skills.installed()[0]
        self.assertEqual((mine.name, mine.repo, mine.changed), ("whole-repo", "a/b", False))
        self.assertEqual(skills.contents(mine.folder), skills.contents(saved.folder))
        with self.assertRaises(PiError):
            skills.install_saved(saved)

    def test_odd_names_stay_inside_the_folder(self):
        self.assertEqual(skills.read_skill(self.skill("x", "../../evil")).name, "evil")

    def test_search(self):
        reply = {"skills": [{"skillId": "pdf", "source": "a/b", "installs": 5},
                            {"skillId": "doc", "source": "example.com", "installs": 9},
                            {"skillId": "big", "source": "c/d", "installs": 7}]}
        with mock.patch.object(skills, "_get", return_value=json.dumps(reply).encode()):
            self.assertEqual([f["name"] for f in skills.search("x")], ["big", "pdf"])
        with mock.patch.object(skills, "_get", return_value=b"[]"), self.assertRaises(PiError):
            skills.search("x")

    def test_stop(self):
        with self.github({"SKILL.md": text("a")}), self.assertRaises(pi.PiStopped):
            skills.install("a", "a/b", "", lambda _line: None, lambda: True)


if __name__ == "__main__":
    unittest.main()
