"""What the Models and Programs pages share: downloading, installing and deleting in the background."""
from __future__ import annotations

import threading
from tkinter import messagebox, ttk

from .ollama_client import Cancelled


class SomeFailed(Exception):
    """Not everything in a batch worked."""


class DownloadPage(ttk.Frame):
    """The page that uses this makes `info`, `progress` and `stop_btn`, and has _draw(), _draw_buttons() and _table()."""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.pulling = False  # downloading, installing or deleting
        self.stop_event = threading.Event()

    def _say(self, text):
        self.info.configure(text=text)

    def _confirm_delete(self, what, note):
        return messagebox.askyesno(
            "Delete download", f"Delete {what} from {self.folder}?\n\n{note} "
            "Getting this copy back means downloading it again.",
            icon="warning", default="no", parent=self.app)

    def _delete(self, what, job):
        """Run job(folder), which returns the bytes it freed."""
        app, folder = self.app, self.folder
        self._busy(True)
        self.stop_btn.configure(state="disabled")

        def work():
            try:
                freed = job(folder)
                app.call(lambda: self._finished(
                    f"Deleted the download of {what}. {freed / 1e9:.2f} GB freed.", "ok"))
            except Exception as e:
                error = str(e)
                app.call(lambda: self._finished(error, "error"))
        threading.Thread(target=work, daemon=True).start()

    def _ready(self):
        if self.app.running:
            self.app.notify("Wait for the test to finish: this would slow it down.", "warn")
        elif self.app.pi_page.working:
            self.app.notify("Wait for the Pi page to finish.", "warn")
        elif self.app.downloading():
            self.app.notify("Wait for the download to finish, or stop it.", "warn")
        else:
            return True
        return False

    def _batch(self, items, kind, verb, doing, success):
        """Do several things in turn. items: (name, job(progress), which may return a remark).

        One that fails does not keep the others from being done.
        """
        remarks, total = [], len(items)

        def run(progress):
            if total == 1:
                remarks.append(items[0][1](progress))
                return
            failed = []
            for number, (name, job) in enumerate(items, 1):
                if self.stop_event.is_set():
                    raise Cancelled()

                def show(status, done, size, label=f"{name} ({number} of {total})"):
                    self.app.call(lambda: self._progress(label, doing, status, done, size))
                try:
                    remark = job(show)
                    remarks.append(remark and f"{name}: {remark}")
                except Cancelled:
                    raise
                except Exception as e:
                    failed.append(f"{name}: {e}")
            if failed:
                raise SomeFailed(f"{total - len(failed)} of {total} {kind} done. Could not {verb} " + " ".join(failed))
        self._work(items[0][0] if total == 1 else f"{total} {kind}", verb, doing,
                   lambda: " ".join([success, *filter(None, remarks)]), run)

    def _work(self, name, verb, doing, success, job):
        """Run job(progress) in the background and report how it went."""
        app = self.app
        app.notify(f"{doing} {name}…")

        def progress(status, done, total):
            app.call(lambda: self._progress(name, doing, status, done, total))

        def work():
            try:
                job(progress)
                app.call(lambda: self._finished(success() if callable(success) else success, "ok",
                                                refresh=verb == "install"))
            except Cancelled:
                app.call(lambda: self._finished(
                    f"Stopped. Starting {name} again continues where it left off.", "warn", refresh=verb == "install"))
            except SomeFailed as e:
                error = str(e)
                app.call(lambda: self._finished(error, "error", refresh=verb == "install"))
            except Exception as e:
                error = f"Could not {verb} {name}. {e}"
                app.call(lambda: self._finished(error, "error"))
        threading.Thread(target=work, daemon=True).start()

    def _progress(self, name, doing, status, done, total):
        if total and status.startswith(("pulling", "checking")):
            self.progress.configure(value=done / total)
            text = (f"{'Checking' if status == 'checking' else doing} {name}: "
                    f"{done / 1e9:.2f} of {total / 1e9:.2f} GB")
        else:
            text = f"{name}: {status}"
        self._say(text)

    def _finished(self, message, kind, refresh=False):
        self._busy(False)
        self._say(message)
        if kind == "ok":
            self.started.untick()
        self._draw()
        if refresh:
            self.app.refresh_models(message)
        else:
            self.app.notify(message, kind)

    def _busy(self, on):
        self.pulling = on
        self.stop_event.clear()
        self.progress.configure(value=0)
        if on:
            self.started = self._table()  # its ticks are cleared when all is done
        self._draw_buttons()
        self.stop_btn.configure(state="normal")
        if on:
            self.stop_btn.pack(side="left")
            self.progress.pack(fill="x", pady=(self.app.px(6), 0))
        else:
            self.stop_btn.pack_forget()
            self.progress.pack_forget()
