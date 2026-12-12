import unittest

from review_yield import summarize


class ReviewYieldTests(unittest.TestCase):
    def test_review_capacity(self):
        from review_yield import coverage
        data = dict(amount_only_baseline=dict(true_positive=3, false_positive=2,
                                              true_negative=0, false_negative=1),
                    classification=dict(groups_checked=6), review_worklist=dict(opened_cases=4))
        result = coverage(data, 2)
        self.assertEqual(result["amount_only_flagged_shifts"], 3)
        self.assertEqual(result["recorded_case_worklist_shifts"], 2)
        for value in (0, -1, False):
            with self.assertRaises(ValueError):
                coverage(data, value)

    def test_count_types_and_empty_worklist(self):
        report = {
            "amount_only_baseline": dict.fromkeys(
                ("true_positive", "false_positive", "true_negative", "false_negative"), 0),
            "classification": {"groups_checked": 0},
            "review_worklist": {"opened_cases": 0},
        }
        self.assertIsNone(summarize(report)["amount_only_precision"])
        for section, field in (("classification", "groups_checked"), ("review_worklist", "opened_cases")):
            for value in (-1, "0", 0.0, False, None):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    summarize({**report, section: {field: value}})
