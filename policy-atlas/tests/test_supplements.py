from pathlib import Path
import sqlite3
import tempfile
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import unittest
from unittest.mock import patch

from agent import run_agent
from app import create_app
import store


class SupplementTests(unittest.TestCase):
    question = "南通出差住宿限额是多少？"
    request_docs = {"reviewer": "复核岗位", "note": "请补充当期住宿标准。", "decision": "request_documents"}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "atlas.sqlite"
        self.app = create_app(self.path)
        self.client = self.app.test_client()
        self.original = self.client.post("/api/runs", json={
            "question": self.question, "travel_date": "2026-06-10", "applicant_role": "实习生"
        }).json
        self.url = "/api/runs/" + self.original["id"] + "/review"
        self.client.post(self.url, json={})
        self.client.post(self.url + "/resolve", json=self.request_docs)

    def add(self, text, title="补充制度", **dates):
        return self.client.post("/api/documents", json={"title": title, "body": text, **dates}).json["id"]

    def data(self, ids, revision=0, **extra):
        return {"expected_revision": revision, "document_ids": ids, "reviewer": "材料核对岗", "note": "补充文件已核对。", **extra}

    def post(self, data):
        return self.client.post(self.url + "/supplements", json=data)

    def test_rounds_provenance_replay_and_closure(self):
        unrelated = self.add("列车换乘时须保留车票。")
        first = self.post(self.data([unrelated]))
        self.assertEqual(first.status_code, 201)
        self.assertEqual((first.json["review"]["state"], first.json["supplement"]["status"]),
                         ("awaiting_documents", "insufficient"))
        current = self.add("南通出差住宿每晚限额为390元，仅适用于实习生。", valid_from="2026-06-10")
        expired = self.add("南通出差住宿每晚限额为490元，仅适用于实习生。", valid_to="2026-06-09")
        other = self.add("南通出差住宿每晚限额为590元，仅适用于项目负责人。")
        # Full-library retrieval may find a current policy that is not attached.
        second = self.post(self.data([expired, other], 1)).json
        self.assertEqual((second["supplement"]["status"], second["review"]["state"]),
                         ("answered", "awaiting_documents"))
        final = self.post(self.data([current, expired], 2)).json
        review, round3 = final["review"], final["supplement"]
        self.assertEqual((review["state"], review["revision"], round3["closes_case"]), ("resolved", 3, True))
        self.assertEqual(review["note"], self.request_docs["note"])
        self.assertEqual(self.client.get("/api/reviews?state=resolved").json["total"], 1)
        child = self.client.get("/api/runs/" + round3["run_id"]).json
        for key in ("travel_date", "question", "applicant_role"):
            self.assertEqual(child[key], self.original[key])
        self.assertEqual((child["review_parent_id"], child["mode"]), (self.original["id"], "offline"))
        self.assertEqual([c["document_id"] for c in child["citations"]], [current])
        self.assertEqual(round3["citations"], child["citations"])
        self.assertEqual(self.post(self.data([expired, current], 2)).json["supplement"], round3)
        self.assertEqual(self.post(self.data([unrelated])).json["supplement"], first.json["supplement"])
        self.assertEqual(self.post(self.data([unrelated], 3)).status_code, 409)
        restarted = create_app(self.path).test_client()
        self.assertEqual(restarted.get(self.url).json["review"], review)
        self.assertEqual(restarted.get("/api/runs/" + self.original["id"]).json, self.original)
        self.assertEqual(restarted.get("/api/runs/" + child["id"]).json, child)

    def test_competing_submitters_keep_one_child(self):
        doc = self.add("南通出差住宿每晚限额为390元。")
        data = self.data([doc])
        barrier = Barrier(8)
        def run(_):
            with self.app.test_client() as client:
                barrier.wait(8)
                res = client.post(self.url + "/supplements", json=data)
                return res.status_code, res.json["supplement"]["run_id"]
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(run, range(8)))
        self.assertEqual(sorted(status for status, _ in results), [200] * 7 + [201])
        self.assertEqual(len({rid for _, rid in results}), 1)
        self.assertEqual(self.post({**data, "note": "不同说明"}).status_code, 409)
        self.assertEqual(len(self.client.get("/api/runs").json), 2)

    def test_partial_failure_rolls_back_and_same_request_can_retry(self):
        doc = self.add("南通出差住宿每晚限额为390元。")
        payload = self.data([doc])
        def fail_after_run(*args, **kwargs):
            run_agent(*args, **kwargs)
            raise sqlite3.OperationalError("injected write failure")
        with self.assertLogs(self.app.logger.name, level="ERROR"), patch("reviews.run_agent", side_effect=fail_after_run):
            self.assertEqual(self.post(payload).status_code, 503)
        self.assertEqual(len(self.client.get("/api/runs").json), 1)
        self.assertEqual(self.client.get(self.url).json["review"]["revision"], 0)
        self.assertEqual(self.post(payload).status_code, 201)
        self.assertEqual(self.post(payload).status_code, 200)

    def test_conflict_continues_on_original_case_and_inputs_validate(self):
        low = self.add("南通出差住宿每晚限额为390元。")
        high = self.add("南通出差住宿每晚限额为510元。")
        for override in ({"document_ids": []}, {"document_ids": [True]}, {"document_ids": [low,low]},
                         {"expected_revision": -1}, {"expected_revision": True}, {"note": " "},
                         {"reviewer": "甲\n乙"}, {"question": "替换原始问题"}):
            with self.subTest(override=override):
                self.assertEqual(self.post(self.data([high], **override)).status_code, 400)
        self.assertEqual(self.post(self.data([low], 5)).status_code, 409)
        self.assertEqual(self.post(self.data([low, high + 90])).status_code, 404)
        result = self.post(self.data([low, high])).json
        self.assertEqual((result["supplement"]["status"],result["review"]["state"]), ("conflict","awaiting_documents"))
        self.assertEqual(self.client.post("/api/runs/" + result["supplement"]["run_id"] + "/review", json={}).status_code, 409)
        self.assertEqual(self.client.get("/api/reviews?state=awaiting_documents").json["total"], 1)
        self.assertEqual(self.post(self.data([high], 1)).status_code, 201)

    def test_previous_release_request_documents_remains_followable(self):
        # Remove this feature's schema to mimic the previous two-state release.
        with store.connect(self.path) as db:
            db.executescript("DROP VIEW review_cases; DROP TABLE review_supplements;")
            old = dict(db.execute("SELECT * FROM reviews").fetchone())
            self.assertEqual(old["state"], "resolved")
        restored = create_app(self.path).test_client()
        case = restored.get(self.url).json["review"]
        self.assertEqual((case["state"],case["revision"],case["closed_at"]), ("awaiting_documents",0,None))
        for key in ("reviewer", "note", "opened_at", "resolved_at", "decision"):
            self.assertEqual(case[key], old[key])
        doc = self.add("南通出差住宿每晚限额为390元。")
        self.assertEqual(restored.post(self.url + "/supplements", json=self.data([doc])).status_code, 201)


class MaterialsTests(unittest.TestCase):
    def test_counts_distinct_positive_required_materials_per_activity(self):
        with tempfile.TemporaryDirectory() as tmp:
            client = create_app(Path(tmp) / "materials.db").test_client()
            def add(title, body):
                return client.post("/api/documents", json={"title": title, "body": body}).json["id"]
            def ask(text):
                return client.post("/api/runs", json={"question": text}).json
            question = "办理水运托运后，审核人需核验哪两项凭证？"
            first = add("船票", "水运托运报销须提供实名船票作为凭证。")
            add("船票副本制度", "水运托运报销须提供实名船票作为凭证。")
            add("其他业务", "陆运托运报销须提供支付回单作为凭证。")
            self.assertEqual((ask(question)["status"], ask(question)["citations"]), ("insufficient", []))
            second = add("支付回单", "水运托运报销应提交支付回单作为凭证。")
            run = ask(question)
            self.assertEqual(run["status"], "answered")
            self.assertTrue({first, second} <= {c["document_id"] for c in run["citations"]})
            self.assertEqual(ask("办理铁路押运后，审核人需核验哪两项凭证？")["status"], "insufficient")
            self.assertEqual(ask(question.replace("两项","三项"))["status"], "insufficient")
            add("互为替代", "水运托运报销须提供实名船票或支付回单作为凭证。")
            self.assertEqual(ask(question)["status"], "insufficient")
