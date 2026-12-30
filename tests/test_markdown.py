"""Reading README.md for the app."""
import os
import unittest

from model_testing import markdown
from model_testing.markdown import Block, Piece

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class MarkdownTest(unittest.TestCase):
    def test_blocks(self):
        self.assertEqual(markdown.parse("""# Title
One
line.

- a
  goes on
  1. deeper

  after it
## Next
```
x  y
# no heading
```
| A | B |
|---|:-:|
| 1 | `2` |
"""), [Block("head", "Title", 1), Block("text", "One line."), Block("item", "a goes on", 1, "•"),
            Block("item", "deeper", 2, "1."), Block("text", "after it", 1), Block("head", "Next", 2),
            Block("code", "x  y\n# no heading"), Block("table", rows=(("A", "B"), ("1", "`2`")))])

    def test_inline(self):
        self.assertEqual(markdown.inline("a **b `c`** [d](#e) f*g"), [
            Piece("a "), Piece("b ", True), Piece("c", True, True), Piece(" "), Piece("d", link="#e"), Piece(" f*g")])
        self.assertEqual(markdown.anchor("Installing Ollama, Python & `Pi`'s"), "installing-ollama-python--pis")

    def test_every_link_in_the_readme_leads_somewhere(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            blocks = markdown.parse(f.read())
        places = {markdown.anchor(b.text) for b in blocks if b.kind == "head"}
        texts = [b.text for b in blocks if b.kind in ("text", "item")] + [c for b in blocks for row in b.rows for c in row]
        links = [p.link for text in texts for p in markdown.inline(text) if p.link]
        self.assertTrue(links)
        for link in links:
            self.assertTrue(link.startswith("https://") or link[1:] in places, link)
        for text in texts:  # nothing left that should have been formatted
            self.assertNotIn("**", markdown.plain(text))


if __name__ == "__main__":
    unittest.main()
