import csv
import io
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import Flask, jsonify
from analytics import MEASURES, register_analytics
from sample_data import as_csv
from warehouse import InputError, connect, ingest, init


T0 = datetime(2024, 2, 28, 16, tzinfo=timezone.utc)


def parcel(identifier, station, hours=None, allowed=4, start=T0):
    def stamp(instant):
        return instant.isoformat(timespec="microseconds")

    rows = [(identifier + "-S", identifier, "SHIPPED", stamp(start),
             stamp(start + timedelta(hours=allowed)), station)]
    if hours is not None:
        rows.append((identifier + "-D", identifier, "DELIVERED",
                     stamp(start + timedelta(hours=hours)), "", "收件地址"))
    return rows


def client_for(path):
    app = Flask(__name__)
    app.testing = True
    register_analytics(app, path)

    @app.errorhandler(InputError)
    def invalid(error):
        return jsonify(error=str(error)), 400

    return app.test_client()


class AnalyticsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "metrics.sqlite"
        init(self.path, False)
        self.client = client_for(self.path)

    def import_rows(self, rows):
        with connect(self.path) as db:
            result = ingest(db, "fixtures.csv", as_csv(rows))
        self.assertEqual(result["rejected"], 0)
        return result

    def query(self, **filters):
        result = self.client.get("/api/analytics", query_string=filters)
        self.assertEqual(result.status_code, 200)
        return result.json

    def test_empty_sample_and_empty_denominator(self):
        empty = self.query()
        self.assertEqual((empty["by_station"], empty["by_day"]), ([], []))
        self.assertEqual(empty["total"]["shipped"], 0)
        self.import_rows(parcel("idle", "杭州"))
        for group in (self.query()["total"], self.query()["by_station"][0], self.query()["by_day"][0]):
            self.assertEqual(group["in_transit"], 1)
            self.assertIsNone(group["on_time_rate"])
            self.assertIsNone(group["median_hours"])
            self.assertIsNone(group["p95_hours"])

    def test_weighted_rate_and_ship_station_and_business_day_filters(self):
        # First site has three on-time deliveries, second has one late delivery.
        rows = []
        for i in range(3):
            rows.extend(parcel("A"+str(i), "甲站", hours=i + 1, allowed=3))
        rows.extend(parcel("B1", "乙站", hours=7, allowed=2, start=T0 + timedelta(days=1)))
        rows.extend(parcel("B2", "乙站", start=T0 + timedelta(days=1)))
        self.import_rows(rows)
        view = self.query()
        self.assertEqual(view["total"], {
            "shipped": 5, "delivered": 4, "in_transit": 1, "on_time": 3, "late": 1,
            "mean_late_hours": 5.0, "max_late_hours": 5.0,
            "on_time_rate": 75.0, "median_hours": 2.5, "p95_hours": 7.0,
        })
        self.assertEqual([d["day"] for d in view["by_day"]], ["2024-02-29", "2024-03-01"])
        self.assertEqual({s["station"]:s["on_time_rate"] for s in view["by_station"]}, {"甲站":100, "乙站":0})
        selection = self.query(start="2024-03-01", end="2024-03-01", station="乙站")
        self.assertEqual((selection["total"]["shipped"], selection["total"]["delivered"]), (2, 1))
        self.assertEqual(self.query(station="收件地址")["total"]["shipped"], 0)
        self.assertEqual(self.query(start="2024-03-01")["total"]["shipped"], 2)
        self.assertEqual(self.query(end="2024-02-29")["total"]["shipped"], 3)

    def test_nearest_rank_boundary_twenty_and_twenty_one_deliveries(self):
        self.import_rows([row for i in range(1, 21) for row in parcel("P"+str(i), "始发站", hours=i)])
        data = self.query()["total"]
        self.assertEqual((data["median_hours"], data["p95_hours"]), (10.5, 19))
        self.import_rows(parcel("P21", "始发站", hours=21))
        data = self.query()["total"]
        self.assertEqual((data["median_hours"], data["p95_hours"]), (11, 20))

    def test_promise_exact_and_one_microsecond_late(self):
        rows = parcel("now", "发运站", 0, allowed=0)
        rows += parcel("edge", "发运站", allowed=0)
        rows.append(("edge-D", "edge", "DELIVERED", (T0 + timedelta(microseconds=1)).isoformat(), "", "到站"))
        self.import_rows(rows)
        view = self.query()["total"]
        self.assertEqual((view["on_time"], view["late"], view["on_time_rate"]), (1, 1, 50))

    def test_late_delivery_and_earlier_ship_reassign_cohort(self):
        original = parcel("moving", "旧发运仓", hours=2)
        self.import_rows(original[:1])
        self.assertEqual(self.query()["total"]["in_transit"], 1)
        self.import_rows(original[1:])
        self.assertEqual(self.query()["total"]["median_hours"], 2)
        new_day = parcel("earlier", "新仓", start=T0 - timedelta(days=1))[0]
        self.import_rows([(new_day[0], "moving", *new_day[2:])])
        self.assertEqual(self.query(station="旧发运仓")["total"]["shipped"], 0)
        result = self.query(station="新仓")
        self.assertEqual([row["day"] for row in result["by_day"]], ["2024-02-28"])
        self.assertEqual((result["total"]["median_hours"], result["total"]["late"]), (26, 1))

    def test_csv_parity_filter_nulls_and_safe_names(self):
        names = ["=1+2", "+SUM()", "-1", "@abc", "＝中文", "'plain", '甲站,"1"']
        for i, name in enumerate(names):
            self.import_rows(parcel("Q"+str(i), name, None if i == 0 else i))
        args = {"start":"2024-02-29", "end":"2024-02-29"}
        result = self.query(**args)
        response = self.client.get("/api/analytics.csv", query_string=args)
        self.assertIn("attachment", response.headers["Content-Disposition"])
        self.assertTrue(response.data.startswith(b"\xef\xbb\xbf"))
        reader = csv.DictReader(io.StringIO(response.data.decode("utf-8-sig")))
        expected = [("total", "", result["total"])]
        for dim in ("station", "day"):
            for group in result["by_"+dim]:
                expected.append((dim, group[dim], group))
        csv_rows = list(reader)
        self.assertEqual(len(csv_rows), len(expected))
        for row, (dim, key, measures) in zip(csv_rows, expected):
            self.assertEqual(row["dimension"], dim)
            escaped = "'" + key if key in names[:-1] else key
            self.assertEqual(row["key"], escaped)
            for field in MEASURES:
                self.assertEqual(float(row[field]) if row[field] else None, measures[field])

    def test_delivery_filter_matches_json_and_csv_and_respects_station(self):
        self.import_rows(parcel("A", "甲站", hours=4) + parcel("B", "乙站", hours=5)
                         + parcel("C", "甲站"))
        for status in ("on_time", "late", "in_transit"):
            with self.subTest(status=status):
                data = self.query(delivery=status)
                self.assertEqual(data["filters"]["delivery"], status)
                self.assertEqual(data["total"]["shipped"], 1)
                self.assertEqual(data["total"][status], 1)
                response = self.client.get("/api/analytics.csv", query_string={"delivery": status})
                rows = csv.DictReader(io.StringIO(response.data.decode("utf-8-sig")))
                self.assertEqual(next(rows)[status], "1")
        self.assertEqual(self.query(station="甲站", delivery="late")["total"]["shipped"], 0)
        for query in ("?delivery=unknown", "?delivery=late&delivery=on_time"):
            self.assertEqual(self.client.get("/api/analytics" + query).status_code, 400)

    def test_late_hours_only_count_overdue_deliveries(self):
        self.import_rows(parcel("A", "甲站", hours=5.5) + parcel("B", "乙站", hours=28)
                         + parcel("C", "甲站", hours=4) + parcel("D", "甲站"))
        total = self.query()["total"]
        self.assertEqual((total["mean_late_hours"], total["max_late_hours"]), (12.75, 24))
        self.assertEqual(self.query(station="甲站")["total"]["mean_late_hours"], 1.5)
        self.assertIsNone(self.query(delivery="on_time")["total"]["mean_late_hours"])
        rows = csv.DictReader(io.StringIO(self.client.get("/api/analytics.csv").data.decode("utf-8-sig")))
        self.assertEqual(next(rows)["mean_late_hours"], "12.75")

    def test_invalid_filters(self):
        for suffix in ("?start=2024-02-30", "?end=2024-2-1", "?start=2024-03-01&end=2024-02-29",
                       "?station=", "?station=A&station=B", "?wrong=x"):
            for endpoint in ("/api/analytics", "/api/analytics.csv"):
                self.assertEqual(self.client.get(endpoint+suffix).status_code, 400)
        self.assertEqual(self.query(station="x' OR 1=1 --")["total"]["shipped"], 0)

    def test_previous_schema_can_be_read_without_upgrading_or_reingesting(self):
        legacy = self.path.with_name("warehouse-v1.sqlite")
        # The old tables hold the canonical ship_id and UTC timestamps but no BI-derived columns.
        db = sqlite3.connect(legacy)
        try:
            db.executescript("""
                CREATE TABLE parcel_fact(parcel_id TEXT PRIMARY KEY,day TEXT NOT NULL,ship_id TEXT NOT NULL,
                    delivery_id TEXT,shipped_at TEXT NOT NULL,promised_at TEXT NOT NULL,delivered_at TEXT);
                CREATE TABLE scan_event(event_id TEXT PRIMARY KEY,parcel_id TEXT,kind TEXT,occurred_at TEXT,
                    promised_at TEXT,local_day TEXT,station TEXT,batch_id INTEGER,row_number INTEGER);
                INSERT INTO scan_event VALUES('s','p','SHIPPED','2024-02-28T16:00:00.000000Z',
                    '2024-02-29T16:00:00.000000Z','2024-02-29','旧仓',1,2);
                INSERT INTO parcel_fact VALUES('p','2024-02-29','s',NULL,'2024-02-28T16:00:00.000000Z',
                    '2024-02-29T16:00:00.000000Z',NULL);
            """)
        finally:
            db.close()
        result = client_for(legacy).get("/api/analytics")
        self.assertEqual(result.status_code, 200)
        self.assertEqual((result.json["by_station"][0]["station"], result.json["total"]["in_transit"]), ("旧仓", 1))
