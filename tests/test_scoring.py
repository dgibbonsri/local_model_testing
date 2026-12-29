import unittest

from model_testing.questions import answer_of, final_answer, QUESTIONS

GOOD = {
    "pieces_of_fruit": ["Answer: 20", "8 + 12\n**Answer:** 20 pieces", "$$2 \\times 4$$\nAnswer: \\boxed{20}"],
    "bat_and_ball": ["Answer: 30 cents"], "train_arrival": ["Answer: 17:25", "Answer: 5:25 PM"],
    "sisters": ["Answer: 1", "She has one sister."], "height_order": ["**Answer: Ana**"],
    "syllogism": ["Answer: No."], "widgets": ["Answer: 5 minutes"],
    "price_changes": ["Answer: 80.00", "Answer: €80"], "weekday": ["Answer: Friday"],
    "python_sum": ["Answer: 0+3+6+9 = 18"],
    "python_slice": ['Answer: "bd"', "Answer: `bd`"], "recursion": ["Answer: 120"],
}
BAD = {
    "pieces_of_fruit": ["Answer: 12", "", "20 is the count of nothing.\nAnswer: 5"],
    "sisters": ["Answer: 2", "Answer: 10"], "height_order": ["Answer: Dan"],
    "syllogism": ["Answer: Yes", "Answer: Yes, nothing prevents it"], "python_slice": ["Answer: bcd"],
    "widgets": ["Answer: 500"],
}


class Questions(unittest.TestCase):
    def test_every_question(self):
        self.assertEqual({t["id"] for t in QUESTIONS}, set(GOOD))
        for t in QUESTIONS:
            for reply in GOOD[t["id"]]:
                self.assertTrue(t["check"](reply)[0], (t["id"], reply))
            for reply in BAD.get(t["id"], []) + [""]:
                self.assertFalse(t["check"](reply)[0], (t["id"], reply))

    def test_final_answer(self):
        self.assertEqual(final_answer("Answer: 3\nwait\n**Answer:** 4\n"), "4")
        self.assertEqual(final_answer("so it is\n\n42\n"), "42")


class Thinking(unittest.TestCase):
    def test_only_the_answer_counts(self):
        self.assertEqual(answer_of("Say BANANA? No.\n</think>\nbanana"), "banana")
        self.assertEqual(answer_of("<think>hm</think> Paris."), "Paris.")
        self.assertEqual(answer_of("<think>still going"), "")
        self.assertEqual(answer_of(" Paris. "), "Paris.")
