"""Programs page of the desktop app: installing Ollama, Python, Node.js and Pi, and copies of their installers."""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from tkinter import messagebox, ttk

from . import pi_places, programs, tuning, ui
from .download_page import DownloadPage
from .ollama_client import too_old

PI_SIZE = "about 90 MB"  # Pi with Node.js and its search tools


class ProgramsPage(DownloadPage):
    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.installed = {}       # program -> programs.Installed
        self.releases = {}        # program -> newest version, once its maker was asked
        self.release_problems = {}
        self.looking = False      # for versions of programs
        self.look_online = False  # once more when done, then also for the newest versions
        self.copies = {}          # (program, computer) -> programs.Copy in the download folder
        px = app.px
        box = ui.card(self, px=px)
        box.outer.pack(fill="both", expand=True)
        row = ttk.Frame(box, style="Plain.TFrame")
        row.pack(fill="x", pady=(0, px(6)))
        ttk.Label(row, text="Download for", style="Muted.TLabel").pack(side="left")
        self.target = ttk.Combobox(row, state="readonly", width=20, values=programs.COMPUTERS)
        self.target.set(programs.this_computer())
        self.target.bind("<<ComboboxSelected>>", lambda _e: (self.target.selection_clear(), self._draw()))
        ui.tip(self.target, "The kind of computer the downloaded installers are for.")
        self.target.pack(side="left", padx=px(8))

        def button(text, command, style="TButton"):
            return ttk.Button(row, text=text, command=command, style=style)
        self.save_program_btn = button("Download", self.save_program)
        self.save_programs_btn = button("Download all", self.save_all_programs)
        self.program_btn = button("Install", self.install_program, "Accent.TButton")
        self.saved_program_btn = button("Install downloaded", self.install_saved_program)
        self.delete_program_btn = button("Delete…", self.delete_program, "Danger.TButton")
        self.stop_btn = button("Stop", self.stop_event.set, "Danger.TButton")
        self.work = ttk.Frame(box, style="Plain.TFrame")  # how the work goes, or went
        self.info = ttk.Label(self.work, style="Card.TLabel", justify="left")
        ui.wrap(self.info, self.work)
        self.info.pack(anchor="w", pady=(0, px(6)))
        self.progress = ttk.Progressbar(self.work, maximum=1.0)
        self.caption = ttk.Label(box, style="Muted.TLabel", justify="left")
        ui.wrap(self.caption, box)
        self.caption.pack(anchor="w", pady=(0, px(6)))
        self.table = ui.Table(box, [
            ("name", "Program", 110, "w", False), ("here", "On this computer", 230, "w", False),
            ("newest", "Newest", 100, "w", False), ("saved", "Downloaded", 100, "w", False),
            ("size", "Size (MB)", 90, "e", False), ("status", "Status", 200, "w", True)],
            px, height=8, on_select=self._draw_buttons, snug=("here",), many=True)
        self.table.pack(fill="both", expand=True)
        self._draw()

    @property
    def folder(self):
        return self.app.models_page.folder

    def opened(self):
        """The page came to the front. The folder may have changed, for example a USB stick was plugged in."""
        self._draw()
        self.look_for_programs()

    def _table(self):
        return self.table

    def _say(self, text):
        super()._say(text)
        if not text:
            self.work.pack_forget()
        elif not self.work.winfo_manager():
            self.work.pack(fill="x", before=self.caption)

    def look_for_programs(self, online=True):
        """Find out which versions are installed here and, if `online`, which are the newest."""
        if self.looking:
            self.look_online = self.look_online or online
            return
        self.looking, known = True, dict(self.releases)

        def look(program):
            release, problem = known.get(program), ""
            if not release and online:
                try:
                    release = programs.latest(program)
                except Exception as e:
                    problem = str(e)
            return program, programs.installed(program), release, problem

        def work():
            with ThreadPoolExecutor(max_workers=len(programs.PROGRAMS)) as pool:
                found = list(pool.map(look, programs.PROGRAMS))
            self.app.call(lambda: self._found_programs(found))
        threading.Thread(target=work, daemon=True).start()

    def _found_programs(self, found):
        self.looking, self.release_problems = False, {}
        for program, here, release, problem in found:
            self.installed[program] = here
            if release:
                self.releases[program] = release
            if problem:
                self.release_problems[program] = problem
        self._draw()
        if self.look_online:
            self.look_online = False
            self.look_for_programs()
        self.app.draw_home()

    def _draw(self):
        self.copies, computer = programs.saved(self.folder), self.target.get()
        rows = []
        for program, title in programs.PROGRAMS.items():
            copy, release, here = (self.copies.get((program, computer)), self.releases.get(program),
                                   self.installed.get(program))
            newest = release.version if release else ""
            size = copy.size if copy else release.size(computer) if release else 0
            status = ("Not downloaded" if not copy else "Files are missing" if not copy.complete
                      else f"{newest} is available" if too_old(copy.version, newest) else "Ready to install")
            rows.append({"id": program, "sort": {"size": size},
                         "tags": ("error",) if copy and not copy.complete else (),
                         "cells": {"name": title, "newest": newest or "—", "saved": copy.version if copy else "—",
                                   "size": f"{size / 1e6:,.0f}" if size else "—", "status": status,
                                   "here": "Looking…" if not here else "Not installed" if not here.version
                                   else ("Installed" if here.version == "?" else here.version)
                                   + (" (whole system)" if programs.needs_admin(program) else
                                      "" if here.ours else " (installed another way)")}})
        self.table.set_rows(rows)
        problem = next(iter(self.release_problems.values()), "")
        self.caption.configure(text=(
            "Installs for your account only, without admin rights"
            + (". Exception: updating the Ollama this whole computer shares."
               if programs.needs_admin("ollama") else ".")
            + "\nFor a computer without internet: choose its type, press Download all, then copy this app "
            "and the download folder there, side by side."
            + f"\nDownload folder: {self.folder}" + (f"\n{problem}" if problem else "")))
        self._draw_buttons()

    def _chosen_programs(self):
        chosen = self.table.chosen()
        return [p for p in programs.PROGRAMS if p in chosen]  # in the order to install them

    def _is_older(self, program):
        """Is the newest version of this program not on this computer?"""
        here, release = self.installed.get(program), self.releases.get(program)
        return bool(here and release and (here.version in ("", "?") or too_old(here.version, release.version)))

    def _is_saved(self, program):
        """Is the newest version of this program downloaded?"""
        copy, release = self.copies.get((program, self.target.get())), self.releases.get(program)
        return bool(copy and copy.complete and release and copy.version == release.version)

    def _program_choices(self):
        """What each button can do with the chosen programs."""
        chosen, computer = self._chosen_programs(), self.target.get()
        copies = [p for p in chosen if (p, computer) in self.copies]
        return {self.save_program_btn: [p for p in chosen if p in self.releases and not self._is_saved(p)],
                self.program_btn: [p for p in chosen if self._is_older(p)],
                self.saved_program_btn: [p for p in copies if programs.suits(computer)
                                         and self.copies[p, computer].complete],
                self.delete_program_btn: copies}

    def _draw_buttons(self):
        choices, ticks = self._program_choices(), bool(self.table.ticked())
        update = all(self.installed[p].version for p in choices[self.program_btn])
        for button, label in ((self.save_program_btn, "Download"), (self.saved_program_btn, "Install downloaded"),
                              (self.program_btn, "Update" if update else "Install"), (self.delete_program_btn, "Delete…")):
            ui.count(button, label, ticks and len(choices[button]))
        wanted = {button for button, useful in choices.items() if useful}
        if self.releases:
            wanted.add(self.save_programs_btn)
        buttons = [self.save_program_btn, self.save_programs_btn, self.program_btn, self.saved_program_btn,
                   self.delete_program_btn]
        for button in buttons:
            button.configure(state="disabled" if self.pulling else "normal")
        ui.show_buttons(buttons, wanted, side="left", padx=(0, self.app.px(6)))

    def save_program(self):
        self._save_programs(self._chosen_programs())

    def save_all_programs(self):
        self._save_programs(list(programs.PROGRAMS))

    def _save_programs(self, wanted):
        computer, folder, releases = self.target.get(), self.folder, dict(self.releases)

        def is_saved(program):
            copy = self.copies.get((program, computer))
            return copy and copy.complete and copy.version == releases[program].version
        missing = [p for p in wanted if p not in releases]
        wanted = [p for p in wanted if p in releases and not is_saved(p)]
        if not self._ready():
            return
        if not wanted:
            self.app.notify(f"The newest versions for {computer} are already downloaded." if not missing
                            else self.release_problems.get(missing[0], "Try again in a moment."), "warn")
            return
        names = ", ".join(f"{programs.PROGRAMS[p]} {releases[p].version}" for p in wanted)
        size = sum(releases[p].size(computer) for p in wanted)
        if not messagebox.askyesno("Download programs", f"{names} for {computer}: "
                                   + " and ".join(filter(None, [
                                       size and f"{size / 1e9:.2f} GB", "pi" in wanted and PI_SIZE])) + "."
                                   f"\n\nDownload to {folder}?", parent=self.app):
            return

        def job(progress):
            for program in wanted:
                programs.download(program, computer, folder, releases[program], progress,
                                  self.stop_event.is_set)
        self._busy(True)
        self._work(names, "download", "Downloading", f"Downloaded {names} for {computer}.", job)

    def _confirm_install(self, wanted, older=(), updates=()):
        """Ask before installing. wanted: program -> (version, where it comes from). Returns the ones to install."""
        if not self._ready():
            return []
        problems = [f"{programs.PROGRAMS[p]}: {programs.cannot_install(p)}" for p in wanted if programs.cannot_install(p)]
        wanted = {p: about for p, about in wanted.items() if not programs.cannot_install(p)}
        if not wanted:
            if problems:
                self._say(problems[0])
                self.app.notify(problems[0], "warn")
            return []
        notes = [f"{programs.PROGRAMS[p]} {wanted[p][0]} is OLDER than the {self.installed[p].version} on this computer."
                 for p in older if p in wanted]
        admin = [p for p in wanted if programs.needs_admin(p)]
        if admin:
            notes.append("This Ollama is installed for the whole system, so you will be asked for an admin password.")
        if len(admin) < len(wanted):
            notes.append("Installing is for your account only, without admin rights.")
        if "pi" in wanted:
            notes.append("Close Pi first if it is open." if "pi" in updates else
                         "Pi: Node.js is included, and is installed too if this computer has none that works.")
        if {"node", "pi"} & set(wanted) - set(updates) and pi_places.installing_sets_certificates():
            notes.append(pi_places.ABOUT_CERTIFICATES)
        if "ollama" in wanted:
            notes.append("Your models and settings are kept. Programs using Ollama are interrupted for a moment.")
        for p in wanted:
            here, title = self.installed.get(p), programs.PROGRAMS[p]
            if p not in ("ollama", "pi") and here and here.version and not here.ours:
                notes.append(f"The {title} {here.version} you already have ({here.path}) stays as it is"
                             + (", and terminals keep using it. Pi will use the new one." if p == "node"
                                else ", and this app keeps using it."))
        lines = [f"{programs.PROGRAMS[p]} {version}: {how}" for p, (version, how) in wanted.items()]
        what = programs.PROGRAMS[next(iter(wanted))] if len(wanted) == 1 else f"{len(wanted)} programs"
        yes = messagebox.askyesno(f"Install {what}", f"Install {what}?\n\n" + "\n".join(lines) + "\n\n"
                                  + "\n\n".join(notes + [f"Skipped. {text}" for text in problems]),
                                  icon="warning" if older else "question", default="no" if older else "yes",
                                  parent=self.app)
        return list(wanted) if yes else []

    def install_program(self):
        """Install or update to the newest version, through the folder."""
        folder, computer, releases = self.folder, programs.this_computer(), dict(self.releases)
        wanted, there, updates = {}, set(), set()
        for p in self._program_choices()[self.program_btn]:
            copy = self.copies.get((p, computer))
            if p == "pi" and self.installed[p].version:
                updates.add(p)  # Pi updates itself, because only it knows how it was installed
                how = "Pi updates itself."
            elif copy and copy.complete and copy.version == releases[p].version:
                there.add(p)
                how = "already downloaded."
            else:
                how = (f"downloads {PI_SIZE if p == 'pi' else f'{releases[p].size(computer) / 1e6:,.0f} MB'} to {folder}, "
                       "and keeps it there until you delete it.")
            wanted[p] = (releases[p].version, how)

        def job(program, progress):
            if program in updates:
                return programs.update_pi(progress, self.stop_event.is_set)
            if program not in there:
                programs.download(program, computer, folder, releases[program], progress, self.stop_event.is_set)
            return self._run_setup(program, programs.saved(folder)[program, computer], progress)
        self._start_setup(self._confirm_install(wanted, updates=updates), wanted, job)

    def install_saved_program(self):
        computer = self.target.get()
        copies = {p: self.copies[p, computer] for p in self._program_choices()[self.saved_program_btn]}
        older = [p for p, copy in copies.items()
                 if self.installed.get(p) and too_old(copy.version, self.installed[p].version)]
        wanted = {p: (copy.version, "uses the downloaded copy.") for p, copy in copies.items()}
        self._start_setup(self._confirm_install(wanted, older), wanted,
                          lambda program, progress: self._run_setup(program, copies[program], progress))

    def _start_setup(self, chosen, wanted, job):
        if chosen:
            self._busy(True)
            names = ", ".join(f"{programs.PROGRAMS[p]} {wanted[p][0]}" for p in chosen)
            self._batch([(programs.PROGRAMS[p], lambda progress, p=p: job(p, progress)) for p in chosen],
                        "programs", "install", "Downloading", f"Installed {names}.")

    def _run_setup(self, program, copy, progress):
        """Runs in the background. Returns a remark, if there is one."""
        remark = programs.install(program, copy, progress, self.stop_event.is_set)
        if program == "ollama" and tuning.is_local(self.app.host):
            progress("starting", 0, 0)
            programs.wait_until_ready(self.app.host)
        self.app.call(self._program_changed)
        return remark

    def _program_changed(self):
        self.app.server_page.load()  # Ollama may have become a service
        self.look_for_programs()

    def delete_program(self):
        chosen, computer = self._program_choices()[self.delete_program_btn], self.target.get()
        if chosen and self._ready():
            what = f"{', '.join(programs.PROGRAMS[p] for p in chosen)} for {computer}"
            size = sum(self.copies[p, computer].size for p in chosen)
            if self._confirm_delete(f"{what} ({size / 1e6:,.0f} MB)", "Installed programs are not changed."):
                self._delete(what, lambda folder: sum(programs.delete_saved(folder, p, computer) for p in chosen))
