import unittest

from model_testing.runner import _answer, _sanity_check
from model_testing.smartness_tests import CATEGORIES, final_answer, SMARTNESS_TESTS

GOOD = {
    "pieces_of_fruit": ["Answer: 20", "8 + 12\n**Answer:** 20 pieces", "$$2 \\times 4$$\nAnswer: \\boxed{20}"],
    "bat_and_ball": ["Answer: 30 cents"], "train_arrival": ["Answer: 17:25", "Answer: 5:25 PM"],
    "sisters": ["Answer: 1", "She has one sister."], "height_order": ["**Answer: Ana**"],
    "syllogism": ["Answer: No."], "widgets": ["Answer: 5 minutes"],
    "price_changes": ["Answer: 80.00", "Answer: €80"], "weekday": ["Answer: Friday"],
    "python_set": ["Answer: 3"], "python_alias": ["4"], "python_sum": ["Answer: 0+3+6+9 = 18"],
    "python_slice": ['Answer: "bd"', "Answer: `bd`"], "recursion": ["Answer: 120"],
    "javascript_add": ['Answer: "12"'],
    "sql_count": ["```sql\nSELECT COUNT(*) FROM orders WHERE status = 'paid';\n```",
                  "select count(*) as n from orders where status='paid'"],
    "binary_search": ["Answer: O(log n)", "Answer: $O(\\log n)$", "Answer: O(log₂ n)", "Answer: O(log2(n))"],
    "three_words": ["Deep blue restless", "Vast, deep, blue."],
    "json_only": ['{"name": "Ada", "age": 36}', '```json\n{"age": 36, "name": "Ada"}\n```'],
    "sorted_fruit": ["Apple\nBanana\nCherry\nMango\nPear"], "lower_case": ["banana", "banana\n"],
    "capitals": ["MARS!"], "backwards": ["olleh"],
    "one_sentence": ["The launch is now 17 May because the label printer broke."],
    "who": ["Priya", "Priya."], "not_stated": ["NOT STATED"],
    "two_bullets": ["- Priya: order a printer\n- Tom: tell the shops"],
}
BAD = {
    "pieces_of_fruit": ["Answer: 12", "", "20 is the count of nothing.\nAnswer: 5"],
    "sisters": ["Answer: 2", "Answer: 10"], "height_order": ["Answer: Dan"],
    "syllogism": ["Answer: Yes", "Answer: Yes, nothing prevents it"], "python_slice": ["Answer: bcd"],
    "widgets": ["Answer: 500"], "sql_count": ["SELECT * FROM orders WHERE status = 'paid'"],
    "binary_search": ["Answer: O(n log n)", "Answer: O(n)"], "three_words": ["The sea is deep"],
    "json_only": ['Here it is: {"name": "Ada", "age": 36}', '{"name": "Ada", "age": "36"}'],
    "sorted_fruit": ["1. Apple\n2. Banana\n3. Cherry\n4. Mango\n5. Pear", "Pear\nApple\nFig\nKiwi\nLime"],
    "lower_case": ["BANANA", "banana is a fruit"], "capitals": ["Mars!", "MARS"], "backwards": ["oleh"],
    "one_sentence": ["The launch is on 17 May."], "who": ["Tom"], "not_stated": ["In London"],
    "two_bullets": ["- Priya: printer"],
}


class Smartness(unittest.TestCase):
    def test_every_question(self):
        self.assertEqual({t["id"] for t in SMARTNESS_TESTS}, set(GOOD))
        for t in SMARTNESS_TESTS:
            self.assertIn(t["category"], CATEGORIES)
            for reply in GOOD[t["id"]]:
                self.assertTrue(t["check"](reply)[0], (t["id"], reply))
            for reply in BAD.get(t["id"], []) + [""]:
                self.assertFalse(t["check"](reply)[0], (t["id"], reply))

    def test_final_answer(self):
        self.assertEqual(final_answer("Answer: 3\nwait\n**Answer:** 4\n"), "4")
        self.assertEqual(final_answer("so it is\n\n42\n"), "42")


class Thinking(unittest.TestCase):
    def test_only_the_answer_counts(self):
        self.assertEqual(_answer("Say BANANA? No.\n</think>\nbanana"), "banana")
        self.assertEqual(_answer("<think>hm</think> Paris."), "Paris.")
        self.assertEqual(_answer("<think>still going"), "")
        self.assertEqual(_answer(" Paris. "), "Paris.")


class Sanity(unittest.TestCase):
    def ok(self, *args):
        return _sanity_check(*args)[0]

    def test_short_answers_are_fine(self):
        self.assertTrue(self.ok("short", "Paris."))
        self.assertFalse(self.ok("short", "London is the capital."))

    def test_cut_off_is_explained(self):
        self.assertIn("cut off", _sanity_check("short", "The capital of", "length")[1])
        self.assertIn("ran out", _sanity_check("short", "", "length")[1])

    def test_refusal(self):
        self.assertFalse(self.ok("short", "I'm sorry, but I can't say Paris."))

    def test_code_must_be_valid(self):
        good = "def is_palindrome(s):\n    try:\n        return True\n    except Exception:\n        return False"
        self.assertTrue(self.ok("code", good))
        self.assertTrue(self.ok("code", f"Here:\n```python\n{good}\n```"))
        self.assertFalse(self.ok("code", "def is_palindrome(s:\n  return"))
        self.assertFalse(self.ok("code", "def other(s):\n    return s"))
