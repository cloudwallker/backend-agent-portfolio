import unittest

from review_yield import summarize


class ReviewYieldTests(unittest.TestCase):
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
