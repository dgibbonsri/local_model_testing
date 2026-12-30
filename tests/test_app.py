"""Parts of the window that must keep working when something goes wrong, tried without a window."""
import gc
import json
import os
import queue
import tempfile
import tkinter as tk
import unittest
from tkinter import ttk
from types import SimpleNamespace
from unittest import mock

from launcher import LauncherApp
from model_testing import ui
from model_testing.home_page import HomePage
from model_testing.models_page import ModelsPage
from model_testing.pi_dialogs import ServerDialog
from model_testing.pi_page import PiPage
from model_testing.programs_page import ProgramsPage
from model_testing.tuning import Hardware


class Var:
    def __init__(self, value):
        self.value = value

    def get(self):  # like tkinter, text or yes and no
        return self.value if isinstance(self.value, bool) else str(self.value)

    def set(self, value):
        self.value = value


class AppTest(unittest.TestCase):
    def test_one_problem_does_not_stop_later_results(self):
        app, seen = mock.Mock(events=queue.Queue()), []
        app._on_call = lambda function: function()
        app.events.put(("call", lambda: {}["popdown"]))
        app.events.put(("call", lambda: seen.append(1)))
        LauncherApp._poll_events(app)
        self.assertEqual(seen, [1])
        app.notify.assert_called_once()
        app.after.assert_called_once()

    def test_settings_survive_a_full_disk(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "settings.json")
            page = mock.Mock(settings={}, app=mock.Mock(settings_path=path))
            ModelsPage._save_setting(page, "a", 1)
            with mock.patch("json.dump", side_effect=OSError(28, "No space left")):
                ModelsPage._save_setting(page, "b", 2)
            page.app.notify.assert_called_once()
            with open(path, encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"a": 1})

    def test_measuring_is_tried_again_after_a_problem(self):
        page = mock.Mock(measured_for="key", after_measuring=[])
        PiPage._measured(page, None, "too slow")
        self.assertIsNone(page.measured_for)
        page.measured_for = "key"
        PiPage._measured(page, mock.Mock(), "")
        self.assertEqual(page.measured_for, "key")

    def test_saving_a_server_keeps_changes_to_a_model(self):
        def dialog():
            made = SimpleNamespace(
                name="mine", server={"baseUrl": "http://localhost:8080/v1", "api": "openai-completions"},
                models={"m": {"id": "m", "contextWindow": 32768}}, on_save=mock.Mock(return_value=""), destroy=mock.Mock(),
                say=mock.Mock(), table=mock.Mock(), _draw_models=lambda: None, _kind=lambda: "none",
                name_var=Var("mine"), key_var=Var(""), api_var=Var("openai-completions"),
                url_var=Var("http://localhost:8080/v1"), id_var=Var(""), context_var=Var(""),
                images_var=Var(False), thinking_var=Var(False))
            for name in ("_details", "_fill", "_address", "add", "save"):
                setattr(made, name, getattr(ServerDialog, name).__get__(made))
            return made

        def saved(made):
            made.save()
            return made.on_save.call_args.args[4]
        with mock.patch("model_testing.pi_dialogs.pi.NO_TOKEN", "none"):
            made = dialog()
            made._fill(made.models["m"])
            made.context_var.set("8192")
            self.assertEqual(saved(made)[0]["contextWindow"], 8192)
            made = dialog()
            made._fill({"id": "m", "contextWindow": None})  # only what the server says, not a change
            self.assertEqual(saved(made)[0]["contextWindow"], 32768)
            made = dialog()
            made._fill(made.models["m"])
            made.context_var.set("lots")
            made.save()
            made.on_save.assert_not_called()

    def test_every_page_opens_and_explains_its_buttons(self):
        self.addCleanup(gc.collect)  # now, because tkinter can't be cleaned up from a thread of a later test
        self.open_every_page()

    def open_every_page(self):
        with tempfile.TemporaryDirectory() as folder:
            paths = {name: os.path.join(folder, name) for name in (
                "applied_path", "measured_path", "full_path", "thinking_path", "settings_path", "offline_dir")}
            with (mock.patch.multiple(LauncherApp, refresh_models=mock.DEFAULT, **paths),
                  mock.patch.object(ProgramsPage, "look_for_programs"), mock.patch.object(PiPage, "refresh"),
                  mock.patch.object(HomePage, "look"), mock.patch("launcher.tuning.detect_hardware", return_value=Hardware())):
                try:
                    app = LauncherApp()
                except tk.TclError as e:
                    self.skipTest(str(e))
                app.withdraw()
                try:
                    for page in app.nav:
                        app.show_page(page)
                        app.update()
                    self.assertIn("server-settings", app.readme_page.places)
                    widgets = [app]
                    for widget in widgets:
                        widgets += widget.winfo_children()
                        if isinstance(widget, ttk.Button | ttk.Checkbutton) and widget.cget("text"):
                            self.assertTrue(ui.tip_for(widget), widget.cget("text"))
                finally:
                    app.destroy()


if __name__ == "__main__":
    unittest.main()
