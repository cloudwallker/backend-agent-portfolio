"""Preview the actual importer on an isolated SQLite snapshot, then compare under the writer lock."""

import hashlib
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from warehouse import InputError, batch_view, connect, ingest, metric_view


class PreviewChanged(ValueError):
    pass


def digest(value):
    encoded = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()


def counts(row):
    if row is None:
        row = {"shipped": 0, "delivered": 0, "on_time": 0, "revision": 0}
    values = metric_view(row)
    return {key: values[key] for key in ("shipped", "delivered", "on_time", "late", "in_transit", "on_time_rate", "revision")}


def project(db, filename, body, input_digest):
    before = {r["day"]: r for r in db.execute("SELECT * FROM daily_metric")}
    rows = []
    batch = ingest(db, filename.strip(), body, row_results=rows)
    replayed = batch["replayed"]
    days = [] if replayed else batch["affected_days"]
    partitions = []
    for day in days:
        after = db.execute("SELECT * FROM daily_metric WHERE day=?", (day,)).fetchone()
        partitions.append({"day": day, "before": counts(before.get(day)), "after": counts(after)})
    impact = {key: 0 if replayed else batch[key] for key in ("accepted", "duplicates", "rejected", "late_events")}
    impact.update(filename=filename.strip(), rows=rows, affected_days=days, partitions=partitions,
                  existing_batch_id=batch["id"] if replayed else None)
    impact["preview_id"] = input_digest[:32] + digest(["scan-preview.v1", input_digest, impact])[:32]
    return batch, impact


def preview(path, filename, body):
    source_uri = Path(path).resolve().as_uri() + "?mode=ro"
    with connect(":memory:") as replica:
        with closing(sqlite3.connect(source_uri, uri=True, timeout=12)) as source:
            source.backup(replica)
        _, impact = project(replica, filename, body, digest([filename, body]))
        return impact


def confirm(db, filename, body, preview_id):
    if not isinstance(preview_id, str) or not re.fullmatch(r"[0-9a-f]{64}", preview_id):
        raise InputError("preview_id 应为接口返回的 64 位预览凭证。")
    changed = "文件或受影响的扫描、分区已变化，请重新预览后提交。"
    input_digest = digest([filename, body])
    if preview_id[:32] != input_digest[:32]:
        raise PreviewChanged(changed)
    db.execute("BEGIN IMMEDIATE")
    receipt = db.execute(
        "SELECT input_digest,b.* FROM import_confirmation c JOIN import_batch b ON c.batch_id=b.id WHERE preview_id=?",
        (preview_id,),
    ).fetchone()
    if receipt:
        if receipt["input_digest"] != input_digest:
            raise PreviewChanged(changed)
        batch = batch_view(receipt)
        batch.pop("input_digest")
        return {**batch, "replayed": True}
    batch, impact = project(db, filename, body, input_digest)
    if impact["preview_id"] != preview_id:
        raise PreviewChanged(changed)
    db.execute("INSERT INTO import_confirmation VALUES(?,?,?)", (preview_id, input_digest, batch["id"]))
    return batch
