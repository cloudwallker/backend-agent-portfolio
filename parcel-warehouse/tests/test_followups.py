import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from app import create_app
from sample_data import as_csv
from warehouse import connect


class FollowupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"parcels.sqlite"
        self.app = create_app(self.path,seed=False)
        self.client = self.app.test_client()
        self.sample = self.client.get("/api/samples").json["followup"]
        self.upload(self.sample["scans_csv"])
        self.ref = {"reference_at":"2026-11-05T10:00:00+08:00","window_minutes":30}

    def upload(self, body):
        response = self.client.post("/api/imports",json={"filename":"scan.csv","csv":body})
        self.assertEqual(response.status_code,201)

    def frozen(self):
        response = self.client.post("/api/followups",json=self.ref)
        self.assertEqual(response.status_code,201)
        return "/api/followups/"+response.json["id"],response.json

    def test_all_items_sorted_and_pages_do_not_change_after_receipt(self):
        path,first = self.frozen()
        self.assertEqual((first["counts"],first["total"]),({"overdue":8,"due_soon":2},10))
        p1=self.client.get(path+"?offset=0&limit=5").json
        self.upload(self.sample["receipt_csv"])
        p2=self.client.get(path+"?offset=5&limit=5").json
        self.assertEqual([r["parcel_id"] for r in p1["rows"]+p2["rows"]],[f"QUEUE-{i:03d}" for i in range(1,11)])
        self.assertEqual((p1["next_offset"],p2["next_offset"]),(5,None))
        self.assertEqual(p2,self.client.get(path+"?offset=5&limit=5").json)
        denied=self.client.post(path+"/handoffs",json={"parcel_id":"QUEUE-008","team":"客户服务"})
        self.assertEqual(denied.status_code,409)
        fresh,info=self.frozen()
        self.assertEqual(info["counts"],{"overdue":7,"due_soon":2})
        self.assertNotIn("QUEUE-008",[r["parcel_id"] for r in self.client.get(fresh).json["rows"]])
        self.assertEqual(self.client.get(path+"?offset=999").json["rows"],[])

    def test_thresholds_microseconds_latest_known_scan_and_historical_limit(self):
        date = "2026-11-05T"
        def ts(t): return date+t+"+08:00"
        values = {"PAST":"09:59:59.999999","DUE":"10:00:00","EDGE":"10:30:00","OUT":"10:30:00.000001",
                  "FUTURE-SHIP":"10:25:00","KNOWN-SIGNED":"10:25:00"}
        rows=[(key+"-S",key,"SHIPPED",ts("10:01:00" if key=="FUTURE-SHIP" else "06:00:00"),ts(t),"站一")
              for key,t in values.items()]
        rows.extend([("A1","DUE","ARRIVED",ts("09:10:00"),"","站二"),("Z1","DUE","ARRIVED",ts("09:10:00"),"","站三"),
                     ("A2","DUE","ARRIVED",ts("10:15:00"),"","站四"),("K-D","KNOWN-SIGNED","DELIVERED",ts("11:00:00"),"","站五")])
        self.upload(as_csv(rows))
        path,meta=self.frozen()
        self.assertEqual(meta["reference_at"],"2026-11-05T02:00:00.000000Z")
        by_id={r["parcel_id"]:r for r in self.client.get(path).json["rows"]}
        self.assertEqual([(key,by_id[key]["bucket"]) for key in ("PAST","DUE","EDGE")],
                         [("PAST","overdue"),("DUE","due_soon"),("EDGE","due_soon")])
        self.assertEqual(by_id["DUE"]["last_scan"]["event_id"],"A1")
        for key in ("OUT","FUTURE-SHIP","KNOWN-SIGNED"):
            self.assertNotIn(key,by_id)

    def test_eighth_parcel_concurrent_case_and_replay_after_expiry(self):
        path,meta=self.frozen()
        body={"parcel_id":"QUEUE-008","team":"网点运营"}
        with ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(lambda _: self.app.test_client().post(path+"/handoffs",json=body),range(8)))
        self.assertEqual(sorted(r.status_code for r in results),[200]*7+[201])
        self.assertEqual(len({r.json["id"] for r in results}),1)
        case=results[0].json
        evidence="/api/investigations/"+case["investigation_id"]
        snapshot=self.client.get(evidence).json
        self.assertEqual((snapshot["queue_id"],snapshot["reference_at"],snapshot["bucket"]),
                         (meta["id"],meta["reference_at"],"overdue"))
        self.assertEqual([e["event_id"] for e in snapshot["findings"][0]["evidence"]],["QUEUE-008-S","QUEUE-008-A"])
        with connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM investigation").fetchone()[0],1)
        self.upload(self.sample["receipt_csv"])
        replay=self.client.post(path+"/handoffs",json=body)
        self.assertEqual((replay.status_code,replay.json["current_state"],replay.json["status"]),(200,"on_time","open"))
        self.assertEqual(self.client.get("/api/partitions/2026-11-05").json["metrics"]["on_time"],1)
        with connect(self.path) as db:
            db.execute("UPDATE followup_query SET generated_at='2000-01-01T00:00:00.000000Z'")
        self.frozen()
        reopened=create_app(self.path,seed=False).test_client()
        self.assertEqual(reopened.get(path).status_code,404)
        self.assertEqual(reopened.get(evidence).json,snapshot)
        self.assertEqual(reopened.get("/api/handoffs/"+str(case["id"])).json["current_state"],"on_time")

    def test_queue_extends_existing_diagnostics_and_reuses_cases(self):
        diagnosis=self.client.post("/api/investigations",json={"day":"2026-11-05"}).json
        group=next(f for f in diagnosis["findings"] if f["code"]=="IN_TRANSIT")
        self.assertEqual((group["count"],len(group["parcel_ids"])),(10,5))
        self.assertNotIn("QUEUE-008",group["parcel_ids"])
        sampled={"investigation_id":diagnosis["id"],"parcel_id":group["parcel_ids"][0],"team":"客户服务"}
        existing=self.client.post("/api/handoffs",json=sampled).json
        self.assertEqual(self.client.post("/api/handoffs",json={**sampled,"parcel_id":"QUEUE-008"}).status_code,400)
        path,_=self.frozen()
        reused=self.client.post(path+"/handoffs",json={"parcel_id":sampled["parcel_id"],"team":"网点运营"})
        self.assertEqual((reused.status_code,reused.json),(200,existing))
        created=self.client.post(path+"/handoffs",json={"parcel_id":"QUEUE-008","team":"网点运营"})
        self.assertEqual(created.status_code,201)

    def test_live_clock_and_invalid_requests(self):
        earliest=datetime.now(timezone.utc)
        live=self.client.post("/api/followups",json={}).json
        actual=datetime.fromisoformat(live["reference_at"].replace("Z","+00:00"))
        self.assertLessEqual(earliest,actual)
        self.assertLessEqual(actual,datetime.now(timezone.utc))
        self.assertEqual(live["mode"],"live")
        for data in ({"window_minutes":0},{"window_minutes":1441},{"window_minutes":True},{"reference_at":None},
                     {"reference_at":"2026-11-05T10:00:00"},{"reference_at":"9999-12-31T15:00:00Z","window_minutes":1440}):
            self.assertEqual(self.client.post("/api/followups",json=data).status_code,400)
        path,_=self.frozen()
        for suffix in ("offset=-1","limit=0","limit=101","offset=xyz"):
            self.assertEqual(self.client.get(path+"?"+suffix).status_code,400)
        self.assertEqual(self.client.post(path+"/handoffs",json={"parcel_id":"X","team":"网点运营"}).status_code,400)
