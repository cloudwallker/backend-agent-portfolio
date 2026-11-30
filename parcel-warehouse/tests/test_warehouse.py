import random
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import create_app
from sample_data import FIELDS, as_csv

DAY = "2026-11-01"
SHIP = ("e1", "p1", "SHIPPED", DAY + "T09:00:00+08:00", DAY + "T18:00:00+08:00", "合成仓")
ARRIVE = ("e2", "p1", "ARRIVED", DAY + "T18:30:00+08:00", "", "合成站")
DONE = ("e3", "p1", "DELIVERED", DAY + "T19:00:00+08:00", "", "合成站")


class WarehouseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "data.sqlite"
        self.app = create_app(self.db, seed=False)
        self.client = self.app.test_client()

    def upload(self, rows, filename="test.csv"):
        return self.client.post("/api/imports", json={"filename": filename, "csv": as_csv(rows)})

    def dashboard(self):
        return self.client.get("/api/dashboard").json

    def test_seed_backfill_only_two_partitions_and_replay(self):
        self.client = create_app(Path(self.tmp.name) / "demo.sqlite", seed=True).test_client()
        before = self.dashboard()
        self.assertEqual(len(before["days"]), 4)
        b = before["batches"][0]
        self.assertEqual((b["accepted"], b["duplicates"], b["rejected"]), (68, 1, 2))
        body = {
            "filename": "backfill.csv",
            "csv": self.client.get("/api/samples").json["late_csv"],
        }
        batch = self.client.post("/api/imports", json=body)
        self.assertEqual(batch.status_code, 201)
        self.assertEqual((batch.json["accepted"], batch.json["late_events"]), (2, 2))
        self.assertEqual(batch.json["affected_days"], ["2026-11-16", "2026-11-17"])
        snap = self.dashboard()
        for day in snap["days"]:
            touched = day["day"] in batch.json["affected_days"]
            self.assertEqual(day["revision"], 2 if touched else 1)
            self.assertEqual(day["on_time_rate"], 66.67 if touched else 60)
        body["csv"] = "\ufeff" + body["csv"].replace("\n", "\r\n")
        catchup = self.client.post("/api/imports", json=body)
        self.assertEqual(
            (catchup.status_code, catchup.json["id"], catchup.json["replayed"]),
            (200, batch.json["id"], True),
        )
        self.assertEqual(self.dashboard(), snap)

    def test_duplicate_equivalent_offset_conflict_and_csv_lineage(self):
        first = (
            "s",
            "tz",
            "SHIPPED",
            "2026-11-01T16:00:00Z",
            "2026-11-02T00:30:00+08:00",
            "城,仓",
        )
        same = ("s", "tz", "SHIPPED", "2026-11-02T00:00:00+08:00", "2026-11-01T16:30:00Z", "城,仓")
        conflict = (*first[:-1], "别的仓")
        signed = ("d", "tz", "DELIVERED", "2026-11-01T16:30:00Z", "", "签收点")
        b = self.upload([first, same, conflict, signed]).json
        self.assertEqual((b["accepted"], b["duplicates"], b["rejected"]), (2, 1, 1))
        self.assertEqual(b["affected_days"], ["2026-11-02"])
        d = self.dashboard()["days"][0]
        self.assertEqual((d["eligible"], d["on_time_rate"]), (1, 100))
        rejected = self.client.get("/api/imports/" + str(b["id"])).json["quarantine"][0]
        self.assertEqual((rejected["row_number"], rejected["raw"]["station"]), (4, "别的仓"))
        trace = self.client.get("/api/parcels/tz").json["events"]
        self.assertEqual(
            [(r["event_id"], r["row_number"], r["batch_id"]) for r in trace],
            [("s", 2, b["id"]), ("d", 5, b["id"])],
        )

    def test_orphan_and_canonical_shipment_relocate_a_day(self):
        result = self.upload([DONE]).json
        self.assertEqual(result["affected_days"], [])
        self.assertIsNone(self.client.get("/api/parcels/p1").json["fact"])
        self.upload([SHIP])
        metric = self.dashboard()["days"][0]
        self.assertEqual((metric["late"], metric["on_time_rate"]), (1, 0))
        earlier = (
            "s0",
            "p1",
            "SHIPPED",
            "2026-10-31T23:59:00+08:00",
            "2026-11-01T20:00:00+08:00",
            "源站",
        )
        batch = self.upload([earlier]).json
        self.assertEqual(batch["affected_days"], ["2026-10-31", DAY])
        old, new = self.dashboard()["days"]
        self.assertEqual((old["shipped"], old["on_time_rate"], old["revision"]), (0, None, 2))
        self.assertEqual((new["shipped"], new["on_time_rate"]), (1, 100))
        hist = self.client.get("/api/partitions/" + DAY).json["revisions"]
        self.assertEqual([r["shipped"] for r in hist], [0, 1])
        self.assertEqual(self.client.get("/api/parcels/p1").json["fact"]["ship_id"], "s0")

    def test_first_valid_delivery_and_utc_subsecond_boundary(self):
        invalid = ("bad", "p1", "DELIVERED", DAY + "T08:59:59+08:00", "", "前置扫描")
        self.upload([invalid, SHIP])
        metric = self.dashboard()["days"][0]
        self.assertEqual((metric["delivered"], metric["on_time_rate"]), (0, None))
        after = ("d1", "p1", "DELIVERED", DAY + "T18:00:00.000001+08:00", "", "终点")
        self.upload([after])
        self.assertEqual(self.dashboard()["days"][0]["late"], 1)
        equal = ("d2", "p1", "DELIVERED", DAY + "T10:00:00Z", "", "终点")
        self.upload([equal])
        self.assertEqual(self.dashboard()["days"][0]["on_time"], 1)
        self.assertEqual(self.client.get("/api/parcels/p1").json["fact"]["delivery_id"], "d2")

    def test_bad_file_rolls_back_and_bad_rows_are_quarantined(self):
        for body in (
            as_csv([SHIP]) + '"unterminated',
            ",".join(FIELDS) + "\n",
            "bad,header\n1,2",
            as_csv([SHIP] * 5001),
        ):
            response = self.client.post(
                "/api/imports", json={"filename": "broken.csv", "csv": body}
            )
            self.assertEqual(response.status_code, 400)
        self.assertEqual(self.dashboard()["batches"], [])
        errors = [
            ("x", "abc", "OTHER", DAY + "T00:00:00Z", "", "X"),
            ("x", "abc", "ARRIVED", DAY + "T00:00:00", "", "X"),
            ("x", "abc", "ARRIVED", "2026-02-29T00:00:00Z", "", "X"),
            ("short", "row"),
            ("x", "abc", "SHIPPED", DAY + "T12:00:00Z", DAY + "T11:00:00Z", "X"),
        ]
        b = self.upload(errors).json
        self.assertEqual((b["accepted"], b["rejected"], b["affected_days"]), (0, 5, []))
        self.assertEqual(len(self.dashboard()["quarantine"]), 5)

    def test_multiline_quarantine_preserves_physical_lines(self):
        rejected = (*SHIP[:-1], "第一个站点\n第二行")
        batch = self.upload([rejected, SHIP, DONE]).json
        self.assertEqual((batch["accepted"], batch["rejected"]), (2, 1))
        bad = self.client.get("/api/imports/" + str(batch["id"])).json["quarantine"][0]
        self.assertEqual(bad["row_number"], 2)
        events = self.client.get("/api/parcels/p1").json["events"]
        self.assertEqual([event["row_number"] for event in events], [4, 5])

    def test_fractional_seconds_are_normalized_from_one_to_six_digits(self):
        scans = [
            (f"x{i}", "p2", "ARRIVED", DAY + "T19:00:00." + ("123456"[:i]) + "Z", "", "站点")
            for i in range(1, 7)
        ]
        batch = self.upload(scans).json
        self.assertEqual(batch["accepted"], 6)
        events = self.client.get("/api/parcels/p2").json["events"]
        self.assertEqual(
            [event["occurred_at"].split(".")[1] for event in events],
            [("123456"[:i]).ljust(6, "0") + "Z" for i in range(1, 7)],
        )

    def test_concurrent_identical_imports_commit_one_revision(self):
        def insert(i):
            with self.app.test_client() as c:
                r = c.post(
                    "/api/imports", json={"filename": f"file{i}.csv", "csv": as_csv([SHIP, DONE])}
                )
                return r.status_code, r.json["id"]

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(insert, range(16)))
        self.assertEqual(sum(status == 201 for status, _ in results), 1)
        self.assertEqual(len(set(batch for _, batch in results)), 1)
        self.assertEqual(self.dashboard()["days"][0]["revision"], 1)
        self.assertEqual(self.upload([DONE, SHIP]).json["duplicates"], 2)
        self.assertEqual(self.dashboard()["days"][0]["revision"], 1)
        restarted = create_app(self.db).test_client().get("/api/dashboard").json
        self.assertEqual(len(restarted["batches"]), 2)

    def test_investigation_evidence_replays_after_late_scans(self):
        self.upload([SHIP, DONE])
        first = self.client.post("/api/investigations", json={"day": DAY}).json
        self.assertEqual(first["findings"][0]["code"], "LATE_DELIVERY")
        self.upload([ARRIVE])
        later = self.client.post("/api/investigations", json={"day": DAY}).json
        group = later["findings"][0]
        self.assertEqual(
            (group["code"], group["count"], group["parcel_ids"]), ("LATE_STATION_SCAN", 1, ["p1"])
        )
        self.assertEqual({r["event_id"] for r in group["evidence"]}, {"e1", "e2", "e3"})
        self.assertEqual(later["metrics"]["revision"], 2)
        self.assertEqual(
            [s["tool"] for s in later["trace"]],
            ["read_partition", "classify_exceptions", "read_scan_evidence", "summarize"],
        )
        self.assertEqual(
            create_app(self.db, seed=False)
            .test_client()
            .get("/api/investigations/" + first["id"])
            .json,
            first,
        )
        self.assertEqual(
            self.client.post("/api/investigations", json={"day": "2026-02-29"}).status_code, 400
        )
        self.assertEqual(
            self.client.post("/api/investigations", json={"day": "2030-08-01"}).status_code, 404
        )

    def test_randomized_out_of_order_against_independent_cohort_totals(self):
        records, expected = [], {}
        start = datetime(2026, 1, 1, 15, 0, tzinfo=timezone.utc)
        for i in range(90):
            parcel = f"item-{i}"
            ship = start + timedelta(hours=i * 2)
            promise = ship + timedelta(hours=35)
            day = (ship + timedelta(hours=8)).date().isoformat()
            counts = expected.setdefault(day, [0, 0, 0])
            counts[0] += 1
            records.append(
                (f"s{i}", parcel, "SHIPPED", ship.isoformat(), promise.isoformat(), "源仓")
            )
            if i % 4:
                signtime = promise + timedelta(hours=(i % 3) - 1)
                counts[1] += 1
                counts[2] += int(signtime <= promise)
                records.append((f"d{i}", parcel, "DELIVERED", signtime.isoformat(), "", "目的站"))
        random.Random(29).shuffle(records)
        for k in range(0, len(records), 11):
            self.assertEqual(self.upload(records[k : k + 11]).status_code, 201)
        actual = {
            r["day"]: [r["shipped"], r["delivered"], r["on_time"]]
            for r in self.dashboard()["days"]
        }
        self.assertEqual(actual, expected)
