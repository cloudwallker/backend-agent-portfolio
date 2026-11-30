import copy
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from flask import Flask

from app import ROOT, create_app
from sample_data import FIELDS, as_csv
from stream_ingest import EXAMPLE, commit_chunk, register_stream
from warehouse import connect, ingest, init


class StreamTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "warehouse.sqlite"
        self.client = create_app(self.db, seed=False).test_client()
        self.events = copy.deepcopy(EXAMPLE["events"])

    def post(self, offset, events=None, source="sorter-1"):
        return self.client.post(
            f"/api/streams/{source}/chunks",
            json={"offset": offset, "events": self.events if events is None else events},
        )

    def state(self):
        return self.client.get("/api/streams").get_json()

    def subprocess(self, code, body):
        return subprocess.run(
            [sys.executable, "-X", "utf8", "-c", code, str(self.db)],
            cwd=ROOT,
            input=json.dumps(body),
            capture_output=True,
            encoding="utf-8",
            timeout=30,
        )

    def test_original_boundary_replay_after_progress_and_conflicts(self):
        first = self.post(0)
        self.assertEqual(first.status_code, 201)
        saved = first.get_json()
        self.assertEqual(
            (saved["event_count"], saved["next_offset"], saved["accepted"]), (2, 2, 2)
        )
        state = self.state()
        for offset, events, reason in (
            (4, self.events, "offset_gap"),
            (1, self.events[1:], "offset_overlap"),
            (0, self.events[::-1], "offset_conflict"),
            (0, self.events[:1], "offset_conflict"),
        ):
            reply = self.post(offset, events)
            self.assertEqual(reply.status_code, 409)
            self.assertEqual((reply.json["code"], reply.json["expected_offset"]), (reason, 2))
        self.assertEqual(self.state(), state)

        second = self.post(2, self.events[::-1]).json
        self.assertEqual((second["next_offset"], second["duplicates"]), (4, 2))
        # Replaying an old committed boundary returns that receipt even after later progress.
        replay = (
            create_app(self.db, seed=False)
            .test_client()
            .post("/api/streams/sorter-1/chunks", json={"offset": 0, "events": self.events})
        )
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json, {**saved, "replayed": True})
        self.assertEqual(self.state()["sources"][0]["next_offset"], 4)
        self.assertEqual(len(self.state()["recent_chunks"]), 2)

    def test_structural_errors_do_not_consume_semantic_quarantine_does(self):
        wrong_fields = {**self.events[0], "typo": "other"}
        for offset, events in (
            (True, self.events),
            (0.0, self.events),
            (-1, self.events),
            (2**63 - 1, self.events),
            (0, []),
            (0, [wrong_fields]),
            (0, [{**self.events[0], "station": 7}]),
            (0, [{**self.events[0], "station": "\x00"}]),
        ):
            self.assertEqual(self.post(offset, events).status_code, 400)
        self.assertEqual(self.post(3).json["expected_offset"], 0)
        self.assertEqual(self.state()["sources"], [])
        bad = {**self.events[1], "station": "坏站\r下一行", "promised_at": None}
        receipt = self.post(0, [self.events[0], bad]).json
        self.assertEqual(
            (receipt["next_offset"], receipt["accepted"], receipt["rejected"]), (2, 1, 1)
        )
        bad_rows = self.client.get(f"/api/imports/{receipt['batch_id']}").json["quarantine"]
        self.assertEqual((len(bad_rows), bad_rows[0]["row_number"]), (1, 3))
        self.assertEqual(self.post(2, self.events[1:]).json["accepted"], 1)
        # Field order, JSON null for the optional timestamp and CR/LF spelling canonicalize identically.
        same = dict(reversed(list({**bad, "promised_at": "", "station": "坏站\n下一行"}.items())))
        self.assertEqual(self.post(0, [self.events[0], same]).status_code, 200)

    def test_cross_source_and_file_batch_reuse(self):
        body = as_csv([tuple(event[key] for key in FIELDS) for event in self.events])
        original = self.client.post(
            "/api/imports", json={"filename": "sample.csv", "csv": body}
        ).json
        first = self.post(0, source="left").json
        second = self.post(0, source="right").json
        for item in (first, second):
            self.assertTrue(item["batch_reused"])
            self.assertFalse(item["replayed"])
            self.assertEqual(item["batch_id"], original["id"])
        self.assertEqual(
            {s["source"]: s["next_offset"] for s in self.state()["sources"]},
            {"left": 2, "right": 2},
        )
        dashboard = self.client.get("/api/dashboard").json
        self.assertEqual(len(dashboard["batches"]), 1)
        self.assertEqual(dashboard["days"][0]["revision"], 1)
        # The reverse direction also hits the original deduplicated file batch.
        reverse = self.post(2, self.events[::-1], source="left").json
        second_csv = as_csv([tuple(event[key] for key in FIELDS) for event in self.events[::-1]])
        csv_replay = self.client.post(
            "/api/imports", json={"filename": "reverse.csv", "csv": second_csv}
        )
        self.assertEqual(csv_replay.status_code, 200)
        self.assertEqual(csv_replay.json["id"], reverse["batch_id"])

    def test_concurrent_producers_in_separate_processes(self):
        body = {"offset": 0, "events": self.events}
        code = (
            "import json,sys; from stream_ingest import commit_chunk; "
            "print(json.dumps(commit_chunk(sys.argv[1],'race',json.load(sys.stdin))))"
        )

        def submit(_):
            child = self.subprocess(code, body)
            self.assertEqual(child.returncode, 0, child.stderr)
            return json.loads(child.stdout)

        with ThreadPoolExecutor(max_workers=4) as pool:
            receipts = list(pool.map(submit, range(8)))
        self.assertEqual(sum(not r["replayed"] for r in receipts), 1)
        self.assertEqual(len({r["batch_id"] for r in receipts}), 1)
        self.assertEqual(self.state()["sources"][0]["chunk_count"], 1)

    def test_process_crash_rolls_back_warehouse_work_and_recovers(self):
        self.post(0, self.events[:1])
        before = self.client.get("/api/dashboard").json
        code = """
import json, os, sys
import stream_ingest
original = stream_ingest.ingest
def crash_after_ingest(*args):
    original(*args)
    os._exit(27)
stream_ingest.ingest = crash_after_ingest
stream_ingest.commit_chunk(sys.argv[1], "sorter-1", json.load(sys.stdin))
"""
        next_chunk = {"offset": 1, "events": self.events[1:]}
        child = self.subprocess(code, next_chunk)
        self.assertEqual(child.returncode, 27, child.stderr)
        self.assertEqual(self.client.get("/api/dashboard").json, before)
        self.assertEqual(self.state()["sources"][0]["next_offset"], 1)
        normal_code = (
            "import json,sys; from stream_ingest import commit_chunk; "
            "print(json.dumps(commit_chunk(sys.argv[1],'sorter-1',json.load(sys.stdin))))"
        )
        recovered = self.subprocess(normal_code, next_chunk)
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        result = json.loads(recovered.stdout)
        self.assertEqual(
            (result["accepted"], result["next_offset"], result["replayed"]), (1, 2, False)
        )
        self.assertEqual(self.client.get("/api/dashboard").json["days"][0]["delivered"], 1)

    def test_storage_error_rolls_back_checkpoint_and_quarantine(self):
        with connect(self.db) as db:
            db.execute("""CREATE TRIGGER reject_chunk BEFORE INSERT ON stream_chunk
                          BEGIN SELECT RAISE(ABORT,'test failure'); END""")
        body = {"offset": 0, "events": [self.events[0], {**self.events[1], "kind": "UNKNOWN"}]}
        with self.assertRaises(sqlite3.IntegrityError):
            commit_chunk(self.db, "sorter-1", body)
        self.assertEqual(self.state()["sources"], [])
        self.assertEqual(
            self.client.get("/api/dashboard").json, {"batches": [], "quarantine": [], "days": []}
        )
        with connect(self.db) as db:
            db.execute("DROP TRIGGER reject_chunk")
        self.assertEqual(commit_chunk(self.db, "sorter-1", body)["next_offset"], 2)

    def test_concurrent_different_contents_at_same_boundary(self):
        barrier = Barrier(2)

        def compete(events):
            with self.client.application.test_client() as worker:
                barrier.wait(timeout=10)
                return worker.post(
                    "/api/streams/conflict/chunks", json={"offset": 0, "events": events}
                )

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(compete, [self.events[:1], self.events[1:]]))
        self.assertEqual(sorted(r.status_code for r in responses), [201, 409])
        loser = next(r for r in responses if r.status_code == 409)
        self.assertEqual(
            (loser.json["code"], loser.json["expected_offset"]), ("offset_conflict", 1)
        )
        self.assertEqual(len(self.client.get("/api/dashboard").json["batches"]), 1)

    def test_existing_warehouse_migrates_and_demo_can_resume(self):
        old_path = Path(self.tmp.name) / "old-warehouse.sqlite"
        init(old_path, seed=False)
        body = as_csv([tuple(event[k] for k in FIELDS) for event in self.events])
        with connect(old_path) as db:
            previous = ingest(db, "existing.csv", body)
            self.assertIsNone(
                db.execute("SELECT 1 FROM sqlite_master WHERE name='stream_source'").fetchone()
            )
        service = Flask("migrated-test")
        register_stream(service, old_path)
        client = service.test_client()
        state = client.get("/api/streams").json

        def send(chunk):
            return client.post(
                f"/api/streams/{chunk['source']}/chunks",
                json={"offset": chunk["offset"], "events": chunk["events"]},
            )

        self.assertEqual(send(state["continuation"]).status_code, 409)
        first = send(state["example"]).json
        self.assertTrue(first["batch_reused"])
        self.assertEqual(first["batch_id"], previous["id"])
        self.assertEqual(send(state["continuation"]).json["next_offset"], 3)
        self.assertEqual(send(state["example"]).status_code, 200)
