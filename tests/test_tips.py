"""Explanations that show when the pointer rests on something."""
import unittest

from model_testing import tips


class Widget:
    def __init__(self, master=None):
        self.master = master


class PiPage(Widget):
    pass


class LauncherApp(Widget):
    pass


class TipsTest(unittest.TestCase):
    def setUp(self):
        self.app = LauncherApp()
        self.on_pi = Widget(PiPage(self.app))

    def test_innermost_part_wins(self):
        self.assertEqual(tips.control(self.on_pi, "Models"), tips.CONTROLS["PiPage"]["Models"])
        self.assertEqual(tips.control(Widget(self.app), "Models"), tips.CONTROLS["LauncherApp"]["Models"])
        self.assertEqual(tips.control(self.on_pi, "Refresh"), tips.CONTROLS["LauncherApp"]["Refresh"])
        self.assertEqual(tips.control(self.on_pi, "Close"), tips.CONTROLS[""]["Close"])

    def test_numbers(self):
        wanted = tips.CONTROLS["LauncherApp"]["Undo for # model"]
        for text in ("Undo for 1 model", "Undo for 1,200 models"):
            self.assertEqual(tips.control(self.app, text), wanted)

    def test_unknown_text_has_no_tip(self):
        self.assertEqual(tips.control(self.app, "Something else"), "")
        self.assertEqual(tips.control(self.app, ""), "")
        self.assertEqual(tips.heading(self.app, ""), "")

    def test_headings(self):
        self.assertEqual(tips.heading(self.on_pi, "Status"), tips.HEADINGS["PiPage"]["Status"])
        self.assertEqual(tips.heading(self.on_pi, "Good for"), tips.HEADINGS[""]["Good for"])


if __name__ == "__main__":
    unittest.main()
