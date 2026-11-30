import sqlite3
import tempfile
import unittest
from pathlib import Path

from flask import Flask

from app import create_app
from operations import register_operations
from sample_data import FIELDS, as_csv
from stream_ingest import EXAMPLE

METRIC_KEYS = {
    "import_batches_total",
    "accepted_events_total",
    "duplicate_events_total",
    "rejected_events_total",
    "stream_sources",
    "stream_chunks_total",
}


def probe_client(path):
    app = Flask("test-warehouse-probes")
    register_operations(app, path)
    return app.test_client()


class OperationsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        # Exercise SQLite URI escaping for punctuation and non-ASCII file names.
        self.path = Path(self.tmp.name) / "仓库 #1%.sqlite"
        self.probes = probe_client(self.path)

    def metrics(self):
        response = self.probes.get("/metrics")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content_type, "text/plain; version=0.0.4; charset=utf-8")
        text = response.get_data(as_text=True)
        self.assertTrue(text.endswith("\n"))
        samples = {}
        for line in text.splitlines():
            if line.startswith("#"):
                continue
            name, value = line.split()
            self.assertTrue(name.startswith("parcel_warehouse_"))
            self.assertNotIn("{", name)
            key = name.removeprefix("parcel_warehouse_")
            self.assertNotIn(key, samples)
            samples[key] = int(value)
            expected_type = "gauge" if key == "stream_sources" else "counter"
            self.assertIn(f"# TYPE {name} {expected_type}\n", text)
        self.assertEqual(set(samples), METRIC_KEYS)
        return samples

    def test_missing_database_and_parent_are_never_created(self):
        nested = Path(self.tmp.name) / "does-not-exist" / "missing.sqlite"
        for path in (self.path, nested):
            client = probe_client(path)
            self.assertFalse(path.exists())
            for _ in range(2):
                self.assertEqual(client.get("/readyz").status_code, 503)
                self.assertEqual(client.get("/metrics").status_code, 503)
            self.assertFalse(path.exists())
        self.assertFalse(nested.parent.exists())

    def test_corruption_and_partial_schema_fail_closed(self):
        self.path.write_bytes(b"synthetic non-database bytes " * 10)
        self.assertEqual(self.probes.get("/readyz").json, {"status": "unavailable"})
        self.assertEqual(self.probes.get("/metrics").status_code, 503)
        self.assertTrue(self.path.read_bytes().startswith(b"synthetic"))
        partial = Path(self.tmp.name) / "partial.sqlite"
        with sqlite3.connect(partial) as db:
            db.execute("CREATE TABLE import_batch(id INTEGER)")
        try:
            client = probe_client(partial)
            self.assertEqual(client.get("/readyz").status_code, 503)
            self.assertEqual(client.get("/metrics").status_code, 503)
            names = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            self.assertEqual(names, ["import_batch"])
        finally:
            db.close()

    def test_fixed_persisted_metrics_exclude_replays_and_are_read_only(self):
        service = create_app(self.path, seed=False).test_client()
        ready = self.probes.get("/readyz")
        self.assertEqual((ready.status_code, ready.json), (200, {"status": "ready"}))
        self.assertEqual(self.metrics(), {key: 0 for key in METRIC_KEYS})
        payload = {"offset": 0, "events": EXAMPLE["events"]}
        first = service.post("/api/streams/sensitive-source/chunks", json=payload)
        self.assertEqual(first.status_code, 201)
        filed = service.post("/api/streams/other/chunks", json=payload)
        self.assertTrue(filed.json["batch_reused"])
        self.assertEqual(service.post("/api/streams/other/chunks", json=payload).status_code, 200)
        rows = [tuple(event[k] for k in FIELDS) for event in payload["events"]]
        rows = [
            rows[0],
            ("new", "p", "ARRIVED", "2026-11-21T19:00:00Z", "", "站"),
            ("x", "q", "BAD", "", "", "站"),
        ]
        file = {"filename": "test-private-name.csv", "csv": as_csv(rows)}
        self.assertEqual(service.post("/api/imports", json=file).status_code, 201)
        self.assertEqual(service.post("/api/imports", json=file).status_code, 200)
        expected = {
            "import_batches_total": 2,
            "accepted_events_total": 3,
            "duplicate_events_total": 1,
            "rejected_events_total": 1,
            "stream_sources": 2,
            "stream_chunks_total": 2,
        }
        self.assertEqual(self.metrics(), expected)
        self.assertEqual(self.metrics(), expected)
        exposition = self.probes.get("/metrics").get_data(as_text=True)
        self.assertNotIn("sensitive-source", exposition)
        self.assertNotIn("private-name", exposition)
        # A newly registered observer sees the same totals from durable storage.
        self.probes = probe_client(self.path)
        self.assertEqual(self.metrics(), expected)

    def test_uncommitted_batch_is_invisible_and_readiness_checks_other_tables(self):
        create_app(self.path, seed=False)
        db = sqlite3.connect(self.path)
        try:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "INSERT INTO import_batch(digest,filename,created_at) VALUES('test','local','now')"
            )
            self.assertEqual(self.metrics()["import_batches_total"], 0)
            self.assertEqual(self.probes.get("/readyz").status_code, 200)
            db.rollback()
            self.assertEqual(self.metrics()["import_batches_total"], 0)
            db.execute("DROP TABLE partition_change")
            db.commit()
            self.assertEqual(self.probes.get("/readyz").status_code, 503)
        finally:
            db.close()
