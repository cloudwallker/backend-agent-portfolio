import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from app import create_app
import store


class ManualReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "policy.sqlite3"
        self.app = create_app(self.db)
        self.client = self.app.test_client()
        self.guidance = {"reviewer": "财务复核岗", "decision": "guidance", "note": "联系制度发布部门核实适用范围。"}

    def ask(self, question="宠物寄养每天可以报销多少钱？"):
        response = self.client.post("/api/runs", json={"question": question})
        self.assertEqual(response.status_code, 201)
        return response.get_json()

    def test_review_lifecycle_retries_and_reopen(self):
        run = self.ask()
        self.assertEqual(run["status"], "insufficient")
        url = "/api/runs/" + run["id"]
        review_url = url + "/review"
        resolution = {"reviewer": "财务复核岗", "decision": "request_documents", "note": "补充可报销寄养的书面条款。"}
        self.assertIsNone(self.client.get(review_url).json["review"])
        first = self.client.post(review_url, json={})
        duplicate = self.client.post(review_url, json={})
        self.assertEqual((first.status_code, duplicate.status_code), (201, 200))
        self.assertEqual(first.json, duplicate.json)
        self.assertEqual(first.json["review"]["state"], "pending")
        response = self.client.post(review_url + "/resolve", json=resolution)
        self.assertEqual(response.status_code, 200)
        record = response.json["review"]
        self.assertEqual(record["state"], "awaiting_documents")
        self.assertEqual(record["opened_at"], first.json["review"]["opened_at"])
        self.assertGreaterEqual(record["resolved_at"], record["opened_at"])
        for key, value in resolution.items():
            self.assertEqual(record[key], value)
        restored = create_app(self.db).test_client()
        for result in (restored.get(review_url), restored.post(review_url, json={}),
                       restored.post(review_url + "/resolve", json=resolution)):
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json["review"], record)
        self.assertEqual(restored.get(url).json, run)
        self.assertEqual(restored.get("/api/runs").json[0]["review_state"], "awaiting_documents")
        self.assertEqual(restored.get("/api/reviews").json["total"], 0)
        item = restored.get("/api/reviews?state=awaiting_documents").json["items"][0]
        self.assertEqual((item["run_id"], item["question"], item["note"]), (run["id"], run["question"], resolution["note"]))

    def test_competing_submissions_and_resolutions(self):
        self.client.post("/api/documents", json={"title": "北京同期细则", "body": "北京出差住宿每人每晚报销上限为580元。"})
        run = self.ask("北京出差住宿每晚能报销多少钱？")
        self.assertEqual((run["status"], len(run["citations"])), ("conflict", 2))
        url = "/api/runs/" + run["id"] + "/review"

        def race(endpoint, inputs):
            start = Barrier(len(inputs))
            def submit(data):
                with self.app.test_client() as client:
                    start.wait(timeout=8)
                    return client.post(endpoint, json=data)
            with ThreadPoolExecutor(max_workers=len(inputs)) as pool:
                return list(pool.map(submit, inputs))

        opens = race(url, [{} for _ in range(6)])
        self.assertEqual(sorted(r.status_code for r in opens), [200] * 5 + [201])
        self.assertEqual(len({r.json["review"]["opened_at"] for r in opens}), 1)
        inputs = [{**self.guidance, "note": "意见 " + str(i)} for i in range(6)]
        resolutions = race(url + "/resolve", inputs)
        self.assertEqual(sorted(r.status_code for r in resolutions), [200] + [409] * 5)
        winner = next(r.json["review"] for r in resolutions if r.status_code == 200)
        self.assertEqual(self.client.get(url).json["review"], winner)
        self.assertEqual(self.client.get("/api/runs/" + run["id"]).json, run)

    def test_invalid_and_ineligible_requests(self):
        answered = self.ask("北京出差住宿每晚能报销多少钱？")
        self.assertEqual(answered["status"], "answered")
        answered_url = "/api/runs/" + answered["id"] + "/review"
        self.assertEqual(self.client.post(answered_url, json={}).status_code, 409)
        url = "/api/runs/" + self.ask()["id"] + "/review"
        self.assertEqual(self.client.post(url + "/resolve", json=self.guidance).status_code, 409)
        self.assertEqual(self.client.post(url, json={"state": "resolved"}).status_code, 400)
        self.assertEqual(self.client.post("/api/runs/missing/review", json={}).status_code, 404)
        self.client.post(url, json={})
        for fields in ({"reviewer": ""}, {"reviewer": "经办\n另起一行"}, {"reviewer": 1}, {"decision": []},
                       {"decision": "approved"}, {"note": " "}, {"note": "长" * 1501}):
            with self.subTest(fields=list(fields)):
                response = self.client.post(url + "/resolve", json={**self.guidance, **fields})
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.json)
        self.assertEqual(self.client.get(url).json["review"]["state"], "pending")
        self.client.post(url + "/resolve", json=self.guidance)
        for fields in ({"reviewer": "另一岗"}, {"decision": "request_documents"}, {"note": "不同意见"}):
            response = self.client.post(url + "/resolve", json={**self.guidance, **fields})
            self.assertEqual(response.status_code, 409)

    def test_queue_pagination_and_upgrade(self):
        run = self.ask()
        with store.connect(self.db) as db:
            db.execute("DROP TABLE reviews")
        self.client = create_app(self.db).test_client()
        self.assertEqual(self.client.get("/api/reviews").json["items"], [])
        self.assertEqual(self.client.get("/api/runs/" + run["id"]).json, run)
        for _ in range(21):
            self.client.post("/api/runs/" + self.ask()["id"] + "/review", json={})
        first = self.client.get("/api/reviews").json
        second = self.client.get("/api/reviews?page=2").json
        self.assertEqual((first["total"], len(first["items"]), len(second["items"])), (21, 20, 1))
        self.assertEqual(len({item["run_id"] for item in first["items"] + second["items"]}), 21)
        for query in ("page=0", "page=-1", "page=10000000", "state=unknown"):
            self.assertEqual(self.client.get("/api/reviews?" + query).status_code, 400)

    def test_trusted_hosts_and_browser_origins(self):
        with patch.dict(os.environ, {"POLICY_TRUSTED_HOSTS": "policy.example.test,127.0.0.1"}):
            client = create_app(self.db).test_client()
        approved = "https://policy.example.test"
        url = "/api/runs"
        data = {"question": "北京住宿报销标准是多少？"}
        self.assertEqual(client.get(url, base_url=approved).status_code, 200)
        self.assertEqual(client.post(url, base_url=approved, headers={"Origin": approved}, json=data).status_code, 201)
        for origin in ("https://other.example.test", "http://policy.example.test", "null"):
            response = client.post(url, base_url=approved, headers={"Origin": origin}, json=data)
            self.assertEqual(response.status_code, 400)
            self.assertIn("error", response.json)
        for host in ("outside.example.test", "sub.policy.example.test", "policy.example.test.invalid", "localhost"):
            self.assertEqual(client.get(url, base_url="https://" + host).status_code, 400)
        self.assertEqual(self.client.get(url, base_url=approved).status_code, 400)
        self.assertEqual(self.client.get(url, base_url="http://127.0.0.1:9000").status_code, 200)
        with patch.dict(os.environ, {"POLICY_TRUSTED_HOSTS": ".example.test"}):
            with self.assertRaisesRegex(ValueError, "POLICY_TRUSTED_HOSTS"):
                create_app(self.db)
