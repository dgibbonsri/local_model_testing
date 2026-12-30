"""Ticks in lists, for doing something with several rows at once."""
import gc
import tkinter as tk
import unittest

from model_testing import tips, ui


class ManyTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as e:
            self.skipTest(str(e))
        self.root.withdraw()
        self.addCleanup(self.close)
        blank = tk.PhotoImage(master=self.root)
        self.root.tick_images, self.root.some_image = [blank, blank], blank
        self.calls = []
        self.table = ui.Table(self.root, [("name", "Name", 100, "w", True)], int, many=True,
                              on_select=lambda: self.calls.append(1))
        self.fill("abc")

    def close(self):
        self.root.destroy()
        del self.root, self.table
        gc.collect()  # now, because tkinter can't be cleaned up from a thread of a later test

    def fill(self, names):
        self.table.set_rows({"id": n, "sort": {}, "cells": {"name": n}} for n in names)

    def test_selected_row_counts_without_ticks(self):
        self.assertEqual((self.table.ticked(), self.table.chosen()), ([], ["a"]))
        self.table._pick("c")
        self.table._pick("b")
        self.assertEqual(self.table.chosen(), ["b", "c"])
        self.assertTrue(self.calls)

    def test_all_and_none(self):
        self.table._pick_all(True)
        self.assertEqual(self.table.ticked(), ["a", "b", "c"])
        self.table.untick()
        self.assertEqual(self.table.ticks(), [False] * 3)

    def test_ticks_survive_a_redraw_but_not_their_row(self):
        self.table._pick_all(True)
        self.fill("bcd")
        self.assertEqual(self.table.ticked(), ["b", "c"])
        self.assertEqual(self.table.ticks(), [True, True, False])


class CountTest(unittest.TestCase):
    def test_names_of_buttons(self):
        button = {}
        for label, wanted in (("Remove…", "Remove 3…"), ("Add to Pi", "Add 3 to Pi"), ("Install", "Install 3")):
            ui.count(button_like(button), label, 3)
            self.assertEqual(button["text"], wanted)
            ui.count(button_like(button), label, 0)
            self.assertEqual(button["text"], label)

    def test_tip_of_a_counted_button(self):
        page = type("ModelsPage", (), {"master": None})()
        self.assertIn(tips.CONTROLS["ModelsPage"]["Remove…"], tips.control(page, "Remove 3…"))


def button_like(store):
    return type("Button", (), {"configure": lambda self, **options: store.update(options)})()


if __name__ == "__main__":
    unittest.main()
