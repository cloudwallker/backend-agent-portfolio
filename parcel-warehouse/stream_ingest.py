"""Offset-checked local producer API backed by the existing warehouse transaction."""

import hashlib
import json

from flask import jsonify, request

from sample_data import FIELDS, as_csv
from warehouse import IDENTIFIER, MAX_ROWS, InputError, connect, ingest, now

MAX_OFFSET = (1 << 63) - 1
EXAMPLE = {
    "source": "demo-stream",
    "offset": 0,
    "events": [
        {
            "event_id": "stream-demo-s",
            "parcel_id": "stream-demo-01",
            "kind": "SHIPPED",
            "occurred_at": "2026-11-21T09:00:00+08:00",
            "promised_at": "2026-11-22T12:00:00+08:00",
            "station": "合成发运仓",
        },
        {
            "event_id": "stream-demo-d",
            "parcel_id": "stream-demo-01",
            "kind": "DELIVERED",
            "occurred_at": "2026-11-22T11:00:00+08:00",
            "promised_at": "",
            "station": "合成配送站",
        },
    ],
}
CONTINUATION = {
    "source": EXAMPLE["source"],
    "offset": len(EXAMPLE["events"]),
    "events": [
        {
            "event_id": "stream-demo-next-s",
            "parcel_id": "stream-demo-02",
            "kind": "SHIPPED",
            "occurred_at": "2026-11-21T15:30:00+08:00",
            "promised_at": "2026-11-23T12:00:00+08:00",
            "station": "合成发运仓",
        }
    ],
}

CREATE_SOURCE = """
    CREATE TABLE IF NOT EXISTS stream_source (
        source TEXT PRIMARY KEY,
        next_offset INTEGER NOT NULL CHECK(next_offset >= 0),
        chunk_count INTEGER NOT NULL CHECK(chunk_count > 0),
        last_batch_id INTEGER NOT NULL REFERENCES import_batch(id),
        updated_at TEXT NOT NULL
    )
"""

CREATE_CHUNK = """
    CREATE TABLE IF NOT EXISTS stream_chunk (
        source TEXT NOT NULL REFERENCES stream_source(source),
        start_offset INTEGER NOT NULL,
        digest TEXT NOT NULL,
        batch_id INTEGER NOT NULL REFERENCES import_batch(id),
        result TEXT NOT NULL,
        PRIMARY KEY(source, start_offset)
    )
"""


class OffsetConflict(Exception):
    def __init__(self, code, message, expected, received):
        super().__init__(message)
        self.body = {
            "error": message,
            "code": code,
            "expected_offset": expected,
            "received_offset": received,
        }


def parse_chunk(body):
    if not isinstance(body, dict) or set(body) != {"offset", "events"}:
        raise InputError("分段应包含 offset 与 events。")
    offset, events = body["offset"], body["events"]
    if type(offset) is not int or not 0 <= offset <= MAX_OFFSET:
        raise InputError("offset 需要非负整数。")
    if not isinstance(events, list) or not 1 <= len(events) <= MAX_ROWS:
        raise InputError(f"events 需要 1–{MAX_ROWS} 条事件。")
    if offset + len(events) > MAX_OFFSET:
        raise InputError("分段的结束偏移超出存储范围。")
    rows = []
    for position, event in enumerate(events):
        if not isinstance(event, dict) or set(event) != set(FIELDS):
            raise InputError(f"events[{position}] 应含全部六个事件字段。")
        row = []
        for key in FIELDS:
            value = event[key]
            if value is None and key == "promised_at":
                value = ""
            if not isinstance(value, str) or "\x00" in value:
                raise InputError(f"events[{position}].{key} 应为有效文本。")
            # Quote normalized embedded line breaks as part of one CSV field.
            row.append(value.replace("\r\n", "\n").replace("\r", "\n"))
        rows.append(row)
    csv_text = as_csv(rows)
    try:
        digest = hashlib.sha256(csv_text.encode("utf-8")).hexdigest()
    except UnicodeEncodeError:
        raise InputError("事件字段应为有效 Unicode 文本。") from None
    return offset, len(rows), csv_text, digest


def commit_chunk(path, source, body):
    if not IDENTIFIER.fullmatch(source):
        raise InputError("source 应为 1–80 位标识符，以字母或数字开头。")
    offset, event_count, csv_text, digest = parse_chunk(body)
    with connect(path) as db:
        # Serialize offset comparison and ingestion across workers and processes.
        db.execute("BEGIN IMMEDIATE")
        state = db.execute(
            "SELECT next_offset FROM stream_source WHERE source=?", (source,)
        ).fetchone()
        expected = state["next_offset"] if state else 0
        if offset < expected:
            previous = db.execute(
                "SELECT digest,result FROM stream_chunk WHERE source=? AND start_offset=?",
                (source, offset),
            ).fetchone()
            if previous and previous["digest"] == digest:
                return {**json.loads(previous["result"]), "replayed": True}
            if previous:
                raise OffsetConflict(
                    "offset_conflict", "此偏移已提交了不同内容。", expected, offset
                )
            raise OffsetConflict(
                "offset_overlap", "起始偏移落在已提交分段内部。", expected, offset
            )
        if offset > expected:
            raise OffsetConflict("offset_gap", "来源有尚未接收的偏移。", expected, offset)

        batch = ingest(db, f"stream-{source}-{offset}.csv", csv_text)
        next_offset = offset + event_count
        created_at = now()
        result = {
            "source": source,
            "offset": offset,
            "next_offset": next_offset,
            "event_count": event_count,
            "batch_id": batch["id"],
            "accepted": batch["accepted"],
            "duplicates": batch["duplicates"],
            "rejected": batch["rejected"],
            "affected_days": batch["affected_days"],
            "batch_reused": batch["replayed"],
            "created_at": created_at,
        }
        db.execute(
            """INSERT INTO stream_source(source,next_offset,chunk_count,last_batch_id,updated_at)
               VALUES(?,?,1,?,?)
               ON CONFLICT(source) DO UPDATE SET next_offset=excluded.next_offset,
                 chunk_count=chunk_count+1,last_batch_id=excluded.last_batch_id,updated_at=excluded.updated_at""",
            (source, next_offset, batch["id"], created_at),
        )
        db.execute(
            """INSERT INTO stream_chunk(source,start_offset,digest,batch_id,result)
               VALUES(?,?,?,?,?)""",
            (source, offset, digest, batch["id"], json.dumps(result, ensure_ascii=False)),
        )
        return {**result, "replayed": False}


def register_stream(app, path):
    """Register after the core warehouse has been initialized on this database."""
    with connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(CREATE_SOURCE)
        db.execute(CREATE_CHUNK)
        db.execute("CREATE INDEX IF NOT EXISTS stream_updated ON stream_source(updated_at DESC)")

    @app.get("/api/streams")
    def list_streams():
        with connect(path) as db:
            db.execute("BEGIN")
            sources = db.execute(
                "SELECT * FROM stream_source ORDER BY updated_at DESC,source"
            ).fetchall()
            recent = db.execute("SELECT result FROM stream_chunk ORDER BY rowid DESC LIMIT 50")
            return jsonify(
                sources=[dict(row) for row in sources],
                recent_chunks=[json.loads(row["result"]) for row in recent],
                example=EXAMPLE,
                continuation=CONTINUATION,
            )

    @app.post("/api/streams/<source>/chunks")
    def submit_stream_chunk(source):
        try:
            result = commit_chunk(path, source, request.get_json(silent=True))
        except OffsetConflict as error:
            return jsonify(error.body), 409
        return jsonify(result), 200 if result["replayed"] else 201
