"""Read-only readiness and Prometheus exposition for the fulfillment warehouse."""

import sqlite3
from contextlib import closing
from pathlib import Path

from flask import Response, jsonify


# Referencing required columns verifies that the running code can use the schema.
SCHEMA_PROBES = (
    "SELECT id,accepted,duplicates,rejected FROM import_batch LIMIT 1",
    "SELECT preview_id,input_digest,batch_id FROM import_confirmation LIMIT 1",
    "SELECT event_id,parcel_id,batch_id FROM scan_event LIMIT 1",
    "SELECT batch_id,row_number,reason FROM quarantine LIMIT 1",
    "SELECT parcel_id,day,ship_id,delivery_id FROM parcel_fact LIMIT 1",
    "SELECT day,shipped,delivered,on_time,revision FROM daily_metric LIMIT 1",
    "SELECT batch_id,day,revision FROM partition_change LIMIT 1",
    "SELECT id,day,snapshot FROM investigation LIMIT 1",
    "SELECT key,value FROM settings LIMIT 1",
    "SELECT source,next_offset,chunk_count FROM stream_source LIMIT 1",
    "SELECT source,start_offset,batch_id,result FROM stream_chunk LIMIT 1",
    "SELECT id,parcel_id,status,version FROM handoff LIMIT 1",
    "SELECT handoff_id,version,action FROM handoff_event LIMIT 1",
    "SELECT id,generated_at,reference_at FROM followup_query LIMIT 1",
    "SELECT query_id,position,ship_id,last_id FROM followup_item LIMIT 1",
    "SELECT station,day,version FROM dispatch_manifest LIMIT 1",
    "SELECT manifest_id,parcel_id,row_number FROM dispatch_line LIMIT 1",
    "SELECT manifest_id,digest,counts,rows_json FROM dispatch_check LIMIT 1",
)

# A single SELECT gives one committed snapshot even while new chunks arrive.
METRIC_QUERY = """
    SELECT COUNT(*) AS import_batches_total,
           COALESCE(SUM(accepted),0) AS accepted_events_total,
           COALESCE(SUM(duplicates),0) AS duplicate_events_total,
           COALESCE(SUM(rejected),0) AS rejected_events_total,
           (SELECT COUNT(*) FROM stream_source) AS stream_sources,
           (SELECT COUNT(*) FROM stream_chunk) AS stream_chunks_total
    FROM import_batch
"""
METRICS = (
    ("import_batches_total", "counter", "Unique import batches committed to this warehouse."),
    ("accepted_events_total", "counter", "Events accepted by committed import batches."),
    ("duplicate_events_total", "counter", "Duplicate event rows in committed import batches."),
    ("rejected_events_total", "counter", "Quarantined event rows in committed import batches."),
    ("stream_sources", "gauge", "Producer sources with a committed checkpoint."),
    ("stream_chunks_total", "counter", "Distinct committed stream chunks across all sources."),
)
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


def register_operations(app, path):
    """Register probes without opening, initializing or replacing a database on registration."""
    uri = Path(path).resolve().as_uri() + "?mode=ro"

    @app.get("/readyz")
    def warehouse_readiness():
        try:
            with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
                db.execute("BEGIN")
                for query in SCHEMA_PROBES:
                    db.execute(query).fetchone()
        except sqlite3.Error:
            return jsonify(status="unavailable"), 503
        return jsonify(status="ready")

    @app.get("/metrics")
    def warehouse_metrics():
        try:
            with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
                db.row_factory = sqlite3.Row
                values = db.execute(METRIC_QUERY).fetchone()
        except sqlite3.Error:
            return Response(
                "# Warehouse metrics unavailable.\n", status=503, content_type=CONTENT_TYPE
            )
        lines = []
        for key, metric_type, help_text in METRICS:
            name = "parcel_warehouse_" + key
            lines.extend(
                (
                    f"# HELP {name} {help_text}",
                    f"# TYPE {name} {metric_type}",
                    f"{name} {values[key]}",
                )
            )
        return Response("\n".join(lines) + "\n", content_type=CONTENT_TYPE)
