import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from app import create_app


class HandoffTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "warehouse.sqlite"
        self.app = create_app(self.path, seed=True)
        self.client = self.app.test_client()
        self.day = "2026-11-16"
        self.run = self.client.post("/api/investigations", json={"day": self.day}).get_json()
        finding = next(f for f in self.run["findings"] if f["code"] == "IN_TRANSIT")
        self.body = {"investigation_id": self.run["id"], "parcel_id": finding["parcel_ids"][0], "team": "网点运营"}

    def test_cited_parcel_only_and_parallel_create(self):
        for body in ({**self.body,"parcel_id":"UNLISTED"}, {**self.body,"team":"未知"}):
            self.assertEqual(self.client.post("/api/handoffs", json=body).status_code, 400)
        self.assertEqual(self.client.post("/api/handoffs",json={**self.body,"investigation_id":"missing"}).status_code,404)
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda _: self.app.test_client().post("/api/handoffs",json=self.body), range(6)))
        self.assertEqual(sorted(r.status_code for r in results), [200]*5+[201])
        self.assertEqual(len({r.get_json()["id"] for r in results}),1)
        self.assertEqual(len(results[0].get_json()["history"]),1)
        second_run = self.client.post("/api/investigations",json={"day":self.day}).get_json()
        old = self.client.post("/api/handoffs",json={**self.body,"investigation_id":second_run["id"],"team":"客户服务"})
        self.assertEqual((old.status_code,old.json["team"],old.json["investigation_id"]),(200,"网点运营",self.run["id"]))

    def test_parallel_transfer_late_data_closure_and_restart(self):
        case = self.client.post("/api/handoffs",json=self.body).get_json()
        resource = f"/api/handoffs/{case['id']}"
        self.assertEqual(case["current_state"], "in_transit")
        transfer = {"version":1,"action":"transfer","team":"客户服务","note":"待核对签收回单"}
        self.assertEqual(self.client.post(resource+"/actions",json={**transfer,"team":"网点运营"}).status_code,400)
        self.assertEqual(self.client.post(resource+"/actions",json={**transfer,"note":" "}).status_code,400)
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(lambda _: self.app.test_client().post(resource+"/actions",json=transfer).status_code,range(2)))
        self.assertEqual(sorted(statuses),[200,409])
        sample = self.client.get("/api/samples").json["late_csv"]
        self.assertEqual(self.client.post("/api/imports", json={"filename":"回单.csv","csv":sample}).status_code,201)
        updated = self.client.get(resource).json
        self.assertEqual((updated["current_state"], updated["status"], updated["team"]),("on_time","open","客户服务"))
        self.assertEqual(self.client.get("/api/investigations/"+self.run["id"]).json,self.run)
        close = {"version":2,"action":"close","note":"回单与扫描核对一致"}
        closed = self.client.post(resource+"/actions",json=close).json
        self.assertEqual(closed["status"],"closed")
        self.assertEqual(self.client.post(resource+"/actions",json={**transfer,"version":3}).status_code,409)
        self.assertEqual(self.client.get("/api/handoffs?status=open").json["cases"],[])
        resumed = create_app(self.path,seed=False).test_client()
        self.assertEqual(resumed.get(resource).json,closed)
        reopened = resumed.post(resource+"/actions",json={"action":"reopen","version":3,"note":"收到新复核要求"}).json
        self.assertEqual([e["action"] for e in reopened["history"]],["create","transfer","close","reopen"])
        self.assertEqual(reopened["version"],4)

    def test_trusted_hosts_are_exact_and_post_remains_same_origin(self):
        with patch.dict(os.environ, {"PARCEL_TRUSTED_HOSTS":"warehouse.example.org,localhost"}):
            client = create_app(self.path, seed=False).test_client()
        allowed = "https://warehouse.example.org"
        self.assertEqual(client.get("/readyz",base_url=allowed).status_code,200)
        self.assertEqual(client.get("/readyz",base_url="https://sub.warehouse.example.org").status_code,400)
        self.assertEqual(client.get("/readyz",base_url="https://other.example.org").status_code,400)
        self.assertEqual(self.client.get("/readyz",base_url=allowed).status_code,400)
        for origin, status in [(allowed,201), ("https://other.example.org",400)]:
            r = client.post("/api/investigations",base_url=allowed,headers={"Origin":origin},json={"day":self.day})
            self.assertEqual(r.status_code,status)
        with patch.dict(os.environ, {"PARCEL_TRUSTED_HOSTS":".example.org"}):
            with self.assertRaises(ValueError):
                create_app(self.path,seed=False)
