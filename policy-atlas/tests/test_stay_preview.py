import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import create_app
from stay_preview import compare_handover, night_change
from stays import check_night


class SignedPreviewTests(unittest.TestCase):
    def test_reordered_sources_do_not_change_a_decision(self):
        a, b = {"id": 15, "text": "甲"}, {"id": 21, "text": "乙"}
        original = {"cap_cents": 43000, "eligible_cents": 40000, "excess_cents": 0, "citations": [a, b]}
        self.assertEqual(night_change(original, {**original, "citations": [b, a]}), "unchanged")
        self.assertEqual(night_change(original, {**original, "cap_cents": 43001}), "amount_changed")
        self.assertEqual(night_change(original, {**original, "citations": [a]}), "evidence_changed")

    def test_amount_delta_uses_selected_signature_and_zero_is_known(self):
        signed = {"date": "2026-07-01", "city": "扬州", "paid_cents": 40210, "eligible_cents": 40100,
                  "cap_cents": 40100, "excess_cents": 110, "citations": [{"id": 1}]}
        record = {"role": "普通员工", "eligible_cents": 40100, "nights": [signed]}
        for cap, eligible, difference in [(0, 0, -40100), (40101, 40101, 1), (45000, 40210, 110)]:
            with self.subTest(cap=cap), patch("stay_preview.check_night", return_value={
                    "cap_cents": cap, "eligible_cents": eligible, "excess_cents": 40210 - eligible,
                    "citations": [{"id": 2}], "status": "answered"}) as evaluate:
                result = compare_handover(None, None, record)
                evaluate.assert_called_once_with(None, None, "扬州", signed["date"], 40210, "普通员工", record=False)
                self.assertEqual((result["delta_eligible_cents"], result["eligible_cents"]), (difference, eligible))
                self.assertEqual(result["nights"][0]["change"], "amount_changed")

    def test_policy_import_between_nights_appears_only_in_the_next_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Path(tmp) / "atlas.db")
            client = app.test_client()
            nights = [{"date": "2026-07-0" + str(day), "city": "北京", "cents": 65001} for day in (1, 2)]
            self.assertEqual(client.post("/api/stays", json={"reference": "TXN", "nights": nights}).status_code, 201)
            handover = "/api/stays/TXN/versions/1/handover"
            self.assertEqual(client.post(handover, json={"reviewer": "测试岗"}).status_code, 201)
            def import_after_reading(*args, **kwargs):
                result = check_night(*args, **kwargs)
                if args[3] == nights[0]["date"]:
                    other = app.test_client()
                    response = other.post("/api/documents", json={"title": "北京补充通知", "body": "北京住宿每晚限额为700元。"})
                    self.assertEqual(response.status_code, 201)
                return result
            with patch("stay_preview.check_night", side_effect=import_after_reading):
                old = client.get(handover + "/preview").get_json()
            self.assertEqual([n["change"] for n in old["nights"]], ["unchanged", "unchanged"])
            fresh = client.get(handover + "/preview").get_json()
            self.assertEqual([n["current"]["status"] for n in fresh["nights"]], ["conflict", "conflict"])
            self.assertEqual((fresh["eligible_cents"], fresh["delta_eligible_cents"]), (None, None))
