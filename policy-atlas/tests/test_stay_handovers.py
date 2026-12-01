import unittest

from stay_handovers import cell, finance_summary, render_csv, yuan


class FinanceExportTests(unittest.TestCase):
    def test_formula_prefix_unicode_whitespace_and_single_line_text(self):
        for value in ("=甲", "\ufeff\u2003\t＋示例", " \u00a0@示例", "\t经办人", " \r\n-5", "－５"):
            with self.subTest(text=value):
                output = cell(value)
                self.assertTrue(output.startswith("'"))
                self.assertFalse(any(c in output for c in "\t\r\n"))
        self.assertEqual(cell('原文,"条款"\n下一行'), '原文,"条款" 下一行')

    def test_signed_adjustments_and_currency_precision(self):
        self.assertEqual([yuan(c) for c in (-501,-1,0,1,2147483647)],
                         ["-5.01","-0.01","0.00","0.01","21474836.47"])

    def test_first_export_and_zero_cap_do_not_consume_other_nights_unused_allowance(self):
        nights = [
            {"date":"2026-07-01","city":"测试城","cap_cents":50000,"cents":44000,"excess_cents":0},
            {"date":"2026-07-02","city":"测试城","cap_cents":0,"cents":1200,"excess_cents":1200},
        ]
        for n in nights:
            n.update(run_id="sample",citations=[{"title":"测试制度","ordinal":1,"document_id":2,"text":"住宿限额"}])
        bill = {"reference":"EXAMPLE","revision":1,"role":"","nights":nights}
        first = finance_summary(bill,"测试岗",None)
        self.assertEqual((first["paid_cents"],first["eligible_cents"],first["excess_cents"]), (45200,44000,1200))
        self.assertEqual(first["delta_eligible_cents"],44000)
        bill["revision"] = 3
        following = finance_summary(bill,"测试岗",first)
        self.assertEqual((following["replaces_revision"],following["delta_eligible_cents"]), (1,0))
        self.assertIn("更正,440.00,0.00",render_csv(following).decode("utf-8-sig"))
