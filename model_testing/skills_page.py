"""The skill lists of the Pi page."""
from __future__ import annotations

import webbrowser
from tkinter import messagebox, ttk
import tkinter as tk

from . import skills, ui
from .pi import PiError


def short(text, most=280):
    return text if len(text) <= most else text[:most].rsplit(" ", 1)[0] + "…"


class SkillLists:
    """Part of PiPage: its Skills and Find skills lists, and skills in the offline folder."""

    def _build_skills(self, lists, button):
        px = self.app.px
        self.skills, self.found_skills, self.saved_skills = [], [], []
        self.skills_searched = None
        self.skill_page_btn = button("skills", "Web page", self.open_skill)
        self.skill_open_btn = button("skills", "Open folder", self.open_skill_folder)
        self.skill_update_btn = button("skills", "Update", self.update_skill)
        self.skill_update_all_btn = button("skills", "Update all", lambda: self.update_skill(every=True))
        self.skill_save_btn = button("skills", "Save to folder", self.save_skill)
        self.skill_remove_btn = button("skills", "Remove…", self.remove_skill, "Danger.TButton")
        self.skill_words = tk.StringVar()
        entry = ttk.Entry(self.buttons["find_skills"], textvariable=self.skill_words, width=30)
        entry.pack(side="left")
        entry.bind("<Return>", lambda _e: self.search_skills())
        self.skill_search_btn = button("find_skills", "Search", self.search_skills)
        self.found_page_btn = button("find_skills", "Web page", self.open_skill)
        self.found_save_btn = button("find_skills", "Save to folder", self.save_skill)
        self.found_install_btn = button("find_skills", "Install", self.install_skill, "Accent.TButton")
        return {
            "skills": ui.Table(lists, [
                ("name", "Skill", 200, "w", False), ("source", "From", 230, "w", False),
                ("status", "Status", 170, "w", False), ("about", "What it does", 360, "w", True)],
                px, height=8, on_select=self._draw_buttons),
            "find_skills": ui.Table(lists, [
                ("name", "Skill", 220, "w", False), ("repo", "GitHub repository", 250, "w", False),
                ("installs", "Installs", 100, "e", False), ("status", "Status", 110, "w", False),
                ("about", "What it does", 280, "w", True)],
                px, height=8, on_select=self._draw_buttons)}

    # ---- drawing ----

    def _draw_skills(self):
        problem = ""
        try:
            self.skills = skills.installed()
        except PiError as e:
            self.skills, problem = [], str(e)
        seen, rows = set(), []
        for s in self.skills:
            status = ("Name used twice" if s.name in seen else f"From {s.package}" if s.package
                      else "Link" if s.linked else "Edited by you" if s.changed else "Installed")
            seen.add(s.name)
            rows.append({"id": s.id, "sort": {}, "tags": ("muted",) if s.package else (), "cells": {
                "name": s.name, "status": status, "about": s.about or "No description, so Pi skips it",
                "source": s.repo or (s.package and "Pi package") or (
                    "Shared folder" if s.shared else "Your own files")}})
        self.tables["skills"].set_rows(rows)
        own = sum(not s.package for s in self.skills)
        self.captions["skills"] = problem or (
            f"{own} skills of your own and {len(self.skills) - own} from packages. Pi picks the right one by "
            "itself; type /skill:name in Pi to force one." if rows
            else "No skills yet. Look for some under Find skills.")
        self.tables["find_skills"].set_rows({
            "id": f["id"], "sort": {"installs": f["installs"]}, "cells": {
                "name": f["name"], "repo": f["repo"], "about": f["about"] or "See its web page",
                "installs": "—" if f["installs"] is None else f"{f['installs']:,}",
                "status": "Installed" if f["name"] in seen else ""}} for f in self.found_skills)
        self.captions["find_skills"] = (
            f"{len(self.found_skills)} skills. Anyone can publish one, and it can tell Pi to run programs: "
            "read its web page first." if self.found_skills
            else "Search skills.sh, or type a GitHub repository, such as anthropics/skills, to list "
                 "every skill in it.")

    def _saved_skill_rows(self):
        self.saved_skills = skills.list_saved(self.folder)
        mine = {s.name: s for s in reversed(self.skills)}
        for s in self.saved_skills:
            have = mine.get(s.name)
            total = skills.size(s.folder)
            yield {"id": s.id, "sort": {"size": total}, "cells": {
                "name": s.name, "version": "Skill", "computer": "Any", "size": f"{total / 1e6:,.1f}",
                "about": s.about or "—", "status": "Ready to install" if not have
                else "Installed" if skills.contents(have.folder) == skills.contents(s.folder)
                else "Yours is different"}}

    def _draw_skill_buttons(self, enable):
        skill, found, free = self._skill(), self._found_skill(), not self.working
        enable(self.skill_page_btn, skill and skill.repo)
        enable(self.skill_open_btn, skill)
        enable(self.skill_update_btn, free and skill and self._updatable(skill))
        enable(self.skill_update_all_btn, free and any(map(self._updatable, self.skills)))
        enable(self.skill_save_btn, free and skill and not skill.package)
        enable(self.skill_remove_btn, free and skill and not skill.package)
        enable(self.skill_search_btn, free)
        enable(self.found_page_btn, found)
        enable(self.found_save_btn, free and found)
        enable(self.found_install_btn, free and found)
        if self.view == "skills":
            text = f"{skill.folder}\n{short(skill.about)}" + (f"\nNeeds: {short(skill.needs, 120)}" if skill.needs else "") if skill else ""
            if skill and not skill.package and not self._updatable(skill):
                text += "\nThis app didn't install it, so it can't update it."
            self.details.configure(text=text)
        elif self.view == "find_skills":
            self.details.configure(text=f"{found['name']} from {found['repo']}\n{short(found['about'])}" if found else "")

    @staticmethod
    def _updatable(skill):
        return bool(skill.repo) and not skill.package and not skill.linked

    def _skill(self):
        chosen = self.tables["skills"].selected()
        return next((s for s in self.skills if s.id == chosen), None)

    def _found_skill(self):
        chosen = self.tables["find_skills"].selected()
        return next((f for f in self.found_skills if f["id"] == chosen), None)

    def _saved_skill(self):
        chosen = self.tables["folder"].selected()
        return next((s for s in self.saved_skills if s.id == chosen), None)

    def _new_saved_skills(self):
        have = {s.name for s in self.skills}
        return [s for s in self.saved_skills if s.name not in have]

    # ---- actions ----

    def open_skill(self):
        if self.view == "skills":
            skill = self._skill()
            url = skill and skill.repo and f"https://github.com/{skill.repo}/tree/HEAD/{skill.path}"
        else:
            url = (self._found_skill() or {}).get("page")
        if url:
            webbrowser.open(url)

    def open_skill_folder(self):
        skill = self._skill()
        if skill:
            self.app.open_path(skill.folder)

    def search_skills(self):
        words = self.skill_words.get().strip()
        repo = skills.repo_of(words)
        if len(words) < 2:
            self.app.notify("Type at least two letters, or a GitHub repository.", "warn")
            return

        def done(found):
            self.found_skills = found
            return f"Found {len(found)} skills." if found else f"No skills found for {words}."
        self._work(f"Looking for {words}…", lambda progress: skills.list_repository(
            repo, progress, self.stop_event.is_set) if repo else skills.search(words), done)

    def install_skill(self):
        found = self._found_skill()
        if not found:
            return
        if any(s.name == found["name"] for s in self.skills):
            self.app.notify(f"A skill named {found['name']} is already installed.", "warn")
            return
        if messagebox.askyesno(
                "Install skill", f"Install {found['name']} from {found['repo']}?\n\nA skill tells Pi what to do, "
                "and Pi can run programs on your computer. Only install ones you trust.", icon="warning",
                default="no", parent=self.app):
            self._work(f"Installing {found['name']}…", lambda progress: skills.install(
                found["name"], found["repo"], found["path"], progress, self.stop_event.is_set),
                lambda name: f"Installed the skill {name}. Restart Pi or type /reload in it.")

    def update_skill(self, every=False):
        chosen = [s for s in (self.skills if every else [self._skill()]) if s and self._updatable(s)]
        edited = [s.name for s in chosen if s.changed]
        if not chosen or edited and not messagebox.askyesno(
                "Update skills", f"You edited {', '.join(edited)}. Updating replaces your changes. Go on?",
                icon="warning", default="no", parent=self.app):
            return
        self._work("Updating skills…", lambda progress: skills.update(chosen, progress, self.stop_event.is_set),
                   lambda names: f"Updated {', '.join(names)}. Type /reload in Pi." if names
                   else "Already the newest version.")

    def remove_skill(self):
        skill = self._skill()
        if not skill or skill.package:
            return
        if skill.linked:
            text = "Only the link is removed. The files it points to stay."
        else:
            text = f"This deletes {skill.folder} for good."
            if not skill.repo:
                text += " This app doesn't know where it came from, so it can't download it again."
            if skill.shared:
                text += " Other AI programs on this computer may use it too."
        if messagebox.askyesno("Remove skill", f"Remove {skill.name}?\n\n{text}", icon="warning",
                               default="no", parent=self.app):
            self._change(lambda: skills.remove(skill), f"Removed the skill {skill.name}.")

    def save_skill(self):
        folder = self.folder
        if self.view == "skills":
            skill = self._skill()
            if skill:
                self._save_skills([skill])
            return
        found = self._found_skill()
        if found:
            self._work(f"Saving {found['name']}…", lambda progress: skills.save_from(
                found["name"], found["repo"], found["path"], folder, progress, self.stop_event.is_set),
                lambda name: f"Saved the skill {name} in {folder}.")

    def save_all_skills(self):
        self._save_skills([s for s in self.skills if not s.package])

    def _save_skills(self, chosen):
        folder, first = self.folder, {}
        for s in chosen:
            first.setdefault(s.name, s)

        def job(progress):
            for s in first.values():
                progress(f"Saving {s.name}…")
                skills.save(s, folder)
        what = f"the skill {chosen[0].name}" if len(first) == 1 else f"{len(first)} skills"
        self._work(f"Saving {what}…", job, lambda _r: f"Saved {what} in {folder}.")
