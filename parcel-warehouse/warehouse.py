"""Transactional scan ingestion, parcel facts and partition materialization."""

import csv
import hashlib
import io
import json
import re
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from sample_data import FIELDS, samples

BUSINESS_TZ = timezone(timedelta(hours=8))
TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
MAX_ROWS = 5000
SCHEMA = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")


def timestamp(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def now():
    return timestamp(datetime.now(timezone.utc))


@contextmanager
def connect(path):
    db = sqlite3.connect(path, timeout=12)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        with db:
            yield db
    finally:
        db.close()


def init(path, seed=True):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as db:
        deadline = time.monotonic() + 12
        while True:
            try:
                db.execute("PRAGMA journal_mode=WAL").fetchone()
                break
            except sqlite3.OperationalError as error:
                if str(error) != "database is locked" or time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        db.executescript(SCHEMA)
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM settings WHERE key='seed.v1'").fetchone():
            if seed:
                ingest(db, "demo-initial.csv", samples()["initial_csv"])
            db.execute(
                "INSERT INTO settings VALUES('seed.v1',?)", ("loaded" if seed else "disabled",)
            )


class InputError(ValueError):
    pass


def parse_time(value, field):
    try:
        if not TIMESTAMP.fullmatch(value):
            raise ValueError()
        padded = re.sub(r"\.(\d{1,6})(?=Z|[+-])", lambda m: "." + m[1].ljust(6, "0"), value)
        dt = datetime.fromisoformat(padded.replace("Z", "+00:00"))
        return timestamp(dt), dt.astimezone(BUSINESS_TZ).date().isoformat()
    except (OverflowError, ValueError):
        raise InputError(f"{field} 需要含时区的有效 ISO 时间（精确到秒）。") from None


def parse_event(raw):
    item = {k: v.strip() for k, v in raw.items()}
    for key in ("event_id", "parcel_id"):
        if not IDENTIFIER.fullmatch(item[key]):
            raise InputError(f"{key} 仅支持 1–80 位字母、数字、点、横线和下划线。")
    if item["kind"] not in ("SHIPPED", "ARRIVED", "DELIVERED"):
        raise InputError("未知事件类型。")
    if not 1 <= len(item["station"]) <= 100 or any(ord(c) < 32 for c in item["station"]):
        raise InputError("站点应为 1–100 字的单行文字。")
    item["occurred_at"], item["local_day"] = parse_time(item["occurred_at"], "occurred_at")
    if item["kind"] == "SHIPPED":
        item["promised_at"], _ = parse_time(item["promised_at"], "promised_at")
        if item["promised_at"] < item["occurred_at"]:
            raise InputError("承诺送达时间早于发运时间。")
    elif item["promised_at"]:
        raise InputError("仅发运事件可提供承诺送达时间。")
    else:
        item["promised_at"] = None
    return item


def batch_view(row):
    item = dict(row)
    item.pop("digest", None)
    item["affected_days"] = json.loads(item["affected_days"])
    return item


def on_time_percent(on_time, delivered):
    if not delivered:
        return None
    percent = Decimal(100 * on_time) / delivered
    return float(percent.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def metric_view(row):
    item = dict(row)
    eligible = item["delivered"]
    item.update(
        eligible=eligible,
        late=eligible - item["on_time"],
        in_transit=item["shipped"] - eligible,
        on_time_rate=on_time_percent(item["on_time"], eligible),
    )
    return item


# One canonical shipment (earliest scan, event ID breaks a timestamp tie) per parcel.
# A delivery arriving in the warehouse before its matching shipment can later qualify.
REBUILD_FACTS = """
WITH shipments AS (
    SELECT e.*, ROW_NUMBER() OVER(PARTITION BY e.parcel_id ORDER BY e.occurred_at,e.event_id) AS seq
    FROM touched t JOIN scan_event e ON e.parcel_id=t.parcel_id AND e.kind='SHIPPED'
), chosen AS (
    SELECT s.*, (SELECT e.event_id FROM scan_event e
                 WHERE e.parcel_id=s.parcel_id AND e.kind='DELIVERED' AND e.occurred_at>=s.occurred_at
                 ORDER BY e.occurred_at,e.event_id LIMIT 1) AS delivery_id
    FROM shipments s WHERE s.seq=1
)
INSERT INTO parcel_fact(parcel_id,day,ship_id,delivery_id,shipped_at,promised_at,delivered_at)
SELECT s.parcel_id,s.local_day,s.event_id,s.delivery_id,s.occurred_at,s.promised_at,d.occurred_at
FROM chosen s LEFT JOIN scan_event d ON d.event_id=s.delivery_id
"""


def rebuild(db, batch_id):
    partitions = (
        "SELECT DISTINCT f.day FROM touched t JOIN parcel_fact f ON f.parcel_id=t.parcel_id"
    )
    days = {r[0] for r in db.execute(partitions)}
    db.execute("DELETE FROM parcel_fact WHERE parcel_id IN (SELECT parcel_id FROM touched)")
    db.execute(REBUILD_FACTS)
    days.update(r[0] for r in db.execute(partitions))
    for day in sorted(days):
        counts = tuple(
            db.execute(
                """SELECT COUNT(*),COUNT(delivered_at),COALESCE(SUM(delivered_at<=promised_at),0)
                                     FROM parcel_fact WHERE day=?""",
                (day,),
            ).fetchone()
        )
        db.execute(
            """INSERT INTO daily_metric(day,shipped,delivered,on_time,revision,last_batch_id) VALUES(?,?,?,?,1,?)
                      ON CONFLICT(day) DO UPDATE SET shipped=excluded.shipped,delivered=excluded.delivered,
                      on_time=excluded.on_time,revision=revision+1,last_batch_id=excluded.last_batch_id""",
            (day, *counts, batch_id),
        )
        db.execute(
            """INSERT INTO partition_change SELECT last_batch_id,day,revision,shipped,delivered,on_time
                      FROM daily_metric WHERE day=?""",
            (day,),
        )
    return sorted(days)


def ingest(db, filename, body, *, row_results=None):
    # Header and malformed-CSV errors abort the whole transaction. Semantic row errors are quarantined.
    normalized = body.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    try:
        digest = hashlib.sha256(normalized.encode()).hexdigest()
        filename.encode("utf-8")
    except UnicodeEncodeError:
        raise InputError("文件名和 CSV 必须是有效的 Unicode 文本。") from None
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    existing = db.execute("SELECT * FROM import_batch WHERE digest=?", (digest,)).fetchone()
    if existing:
        return {**batch_view(existing), "replayed": True}
    reader = csv.reader(io.StringIO(normalized, newline=""), strict=True)
    if next(reader, None) != list(FIELDS):
        raise InputError("CSV 表头应为 " + ",".join(FIELDS))
    batch_id = db.execute(
        "INSERT INTO import_batch(filename,digest,created_at) VALUES (?,?,?)",
        (filename, digest, now()),
    ).lastrowid
    watermark = db.execute("SELECT MAX(occurred_at) FROM scan_event").fetchone()[0]
    db.execute("CREATE TEMP TABLE IF NOT EXISTS touched(parcel_id TEXT PRIMARY KEY) WITHOUT ROWID")
    db.execute("DELETE FROM touched")
    accepted = duplicates = rejected = late_events = 0
    next_line = reader.line_num + 1
    for record_count, fields in enumerate(reader, start=1):
        row_number = next_line
        next_line = reader.line_num + 1
        if record_count > MAX_ROWS:
            raise InputError(f"单批次最多 {MAX_ROWS} 条记录。")
        raw = dict(zip(FIELDS, fields)) if len(fields) == len(FIELDS) else {"fields": fields}
        try:
            if len(fields) != len(FIELDS):
                raise InputError("列数与表头不符。")
            event = parse_event(raw)
            old = db.execute(
                "SELECT * FROM scan_event WHERE event_id=?", (event["event_id"],)
            ).fetchone()
            if old:
                if any(old[k] != event[k] for k in FIELDS):
                    raise InputError("同一 event_id 已有不同内容。")
                duplicates += 1
                if row_results is not None:
                    row_results.append({"row_number": row_number, "event_id": event["event_id"], "status": "duplicate"})
                continue
            event.update(batch_id=batch_id, row_number=row_number)
            db.execute(
                """INSERT INTO scan_event(event_id,parcel_id,kind,occurred_at,promised_at,local_day,station,batch_id,row_number)
                          VALUES(:event_id,:parcel_id,:kind,:occurred_at,:promised_at,:local_day,:station,:batch_id,:row_number)""",
                event,
            )
            db.execute("INSERT OR IGNORE INTO touched VALUES(?)", (event["parcel_id"],))
            accepted += 1
            is_late = watermark is not None and event["occurred_at"] < watermark
            late_events += int(is_late)
            if row_results is not None:
                row_results.append({"row_number": row_number, "event_id": event["event_id"], "status": "accepted", "late": is_late})
        except InputError as error:
            db.execute(
                "INSERT INTO quarantine(batch_id,row_number,reason,raw) VALUES (?,?,?,?)",
                (batch_id, row_number, str(error), json.dumps(raw, ensure_ascii=False)),
            )
            rejected += 1
            if row_results is not None:
                row_results.append({"row_number": row_number, "event_id": raw.get("event_id"), "status": "rejected", "reason": str(error)})
    if accepted + duplicates + rejected == 0:
        raise InputError("CSV 至少需要一条记录。")
    days = rebuild(db, batch_id) if accepted else []
    db.execute(
        "UPDATE import_batch SET accepted=?,duplicates=?,rejected=?,late_events=?,affected_days=? WHERE id=?",
        (accepted, duplicates, rejected, late_events, json.dumps(days), batch_id),
    )
    return {
        **batch_view(db.execute("SELECT * FROM import_batch WHERE id=?", (batch_id,)).fetchone()),
        "replayed": False,
    }


def quality_rows(db, batch_id=None):
    if batch_id is None:
        rows = db.execute("SELECT * FROM quarantine ORDER BY id DESC LIMIT 100")
    else:
        rows = db.execute(
            "SELECT * FROM quarantine WHERE batch_id=? ORDER BY row_number", (batch_id,)
        )
    return [{**dict(r), "raw": json.loads(r["raw"])} for r in rows]


def dashboard(db):
    db.execute("BEGIN")
    batches = [
        batch_view(r) for r in db.execute("SELECT * FROM import_batch ORDER BY id DESC LIMIT 100")
    ]
    return {
        "days": [
            metric_view(r) for r in db.execute("SELECT * FROM daily_metric ORDER BY day DESC")
        ],
        "batches": batches,
        "quarantine": quality_rows(db),
    }
