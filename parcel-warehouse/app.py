"""Parcel fulfillment warehouse service."""

import argparse
import csv
import json
import os
import re
import sqlite3
from datetime import date
from pathlib import Path

from flask import Flask, abort, jsonify, request

from analytics import register_analytics
from followups import register_followups
from handoffs import register_handoffs
from investigator import investigate
from import_preview import PreviewChanged, confirm, preview
from manifests import register_manifests
from dispatch_cases import register_dispatch_cases
from operations import register_operations
from sample_data import samples
from stream_ingest import register_stream
from warehouse import (
    InputError,
    batch_view,
    connect,
    dashboard,
    ingest,
    init,
    metric_view,
    quality_rows,
)

ROOT = Path(__file__).resolve().parent


def trusted_hosts():
    configured = os.environ.get("PARCEL_TRUSTED_HOSTS", "localhost,127.0.0.1")
    hosts = [value.strip().lower() for value in configured.split(",")]
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if any(len(host) > 253 or not re.fullmatch(label + r"(?:\." + label + r")*", host) for host in hosts):
        raise ValueError("PARCEL_TRUSTED_HOSTS 需要逗号分隔的完整主机名或 IPv4 地址。")
    return hosts


def create_app(database=None, seed=None):
    app = Flask(__name__, static_folder=str(ROOT / "static"))
    app.config["TRUSTED_HOSTS"] = trusted_hosts()
    path = str(database or os.environ.get("PARCEL_DB") or ROOT / "var" / "parcels.sqlite")
    if seed is None:
        value = os.environ.get("PARCEL_SEED", "1")
        if value not in ("0", "1"):
            raise ValueError("PARCEL_SEED 只接受 0 或 1。")
        seed = value == "1"
    init(path, seed)
    app.config.update(MAX_CONTENT_LENGTH=4 * 1024 * 1024)
    app.json.ensure_ascii = False
    register_analytics(app, path)
    register_stream(app, path)
    register_operations(app, path)
    register_handoffs(app, path)
    register_followups(app, path)
    register_manifests(app, path)
    register_dispatch_cases(app, path)

    def payload():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise InputError("需要 JSON 对象。")
        return data

    def iso_day(value):
        try:
            if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
                raise ValueError()
        except ValueError:
            raise InputError("day 需要 YYYY-MM-DD 格式的有效日期。") from None
        return value

    @app.get("/")
    def index():
        return app.send_static_file("index.html")

    @app.get("/api/samples")
    def example():
        return jsonify(samples())

    @app.get("/api/dashboard")
    def overview():
        with connect(path) as db:
            return jsonify(dashboard(db))

    def csv_input(data):
        filename, body = data.get("filename"), data.get("csv")
        if (
            not isinstance(filename, str)
            or not 1 <= len(filename.strip()) <= 160
            or any(ord(ch) < 32 for ch in filename)
        ):
            raise InputError("filename 应为 1–160 字的文件名。")
        if not isinstance(body, str) or not body.strip() or "\x00" in body:
            raise InputError("csv 应为非空 UTF-8 文本。")
        return filename, body

    @app.post("/api/import-previews")
    def preview_csv():
        return jsonify(preview(path, *csv_input(payload())))

    @app.errorhandler(PreviewChanged)
    def stale_preview(error):
        return jsonify(error=str(error)), 409

    @app.post("/api/imports")
    def import_csv():
        data = payload()
        filename, body = csv_input(data)
        with connect(path) as db:
            if "preview_id" in data:
                batch = confirm(db, filename, body, data["preview_id"])
            else:
                batch = ingest(db, filename.strip(), body)
        return jsonify(batch), 200 if batch["replayed"] else 201

    @app.get("/api/imports/<int:batch_id>")
    def batch_detail(batch_id):
        with connect(path) as db:
            row = db.execute("SELECT * FROM import_batch WHERE id=?", (batch_id,)).fetchone()
            if not row:
                abort(404)
            return jsonify(**batch_view(row), quarantine=quality_rows(db, batch_id))

    @app.get("/api/partitions/<day>")
    def partition(day):
        with connect(path) as db:
            db.execute("BEGIN")
            row = db.execute("SELECT * FROM daily_metric WHERE day=?", (iso_day(day),)).fetchone()
            if not row:
                abort(404)
            history = db.execute(
                "SELECT * FROM partition_change WHERE day=? ORDER BY revision DESC", (day,)
            )
            return jsonify(metrics=metric_view(row), revisions=[metric_view(r) for r in history])

    @app.get("/api/parcels/<parcel_id>")
    def parcel(parcel_id):
        with connect(path) as db:
            db.execute("BEGIN")
            events = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM scan_event WHERE parcel_id=? ORDER BY occurred_at,event_id",
                    (parcel_id,),
                )
            ]
            if not events:
                abort(404)
            fact = db.execute(
                "SELECT * FROM parcel_fact WHERE parcel_id=?", (parcel_id,)
            ).fetchone()
            return jsonify(fact=dict(fact) if fact else None, events=events)

    @app.route("/api/investigations", methods=["GET", "POST"])
    def investigations():
        with connect(path) as db:
            if request.method == "GET":
                return jsonify(
                    [
                        dict(r)
                        for r in db.execute(
                            "SELECT id,day,created_at,json_extract(snapshot,'$.kind') AS kind "
                            "FROM investigation ORDER BY created_at DESC LIMIT 100"
                        )
                    ]
                )
            result = investigate(db, iso_day(payload().get("day")))
            if not result:
                abort(404)
            return jsonify(result), 201

    @app.get("/api/investigations/<investigation_id>")
    def replay(investigation_id):
        with connect(path) as db:
            row = db.execute(
                "SELECT snapshot FROM investigation WHERE id=?", (investigation_id,)
            ).fetchone()
            if not row:
                abort(404)
            return jsonify(json.loads(row[0]))

    @app.errorhandler(InputError)
    def invalid(error):
        return jsonify(error=str(error)), 400

    @app.errorhandler(csv.Error)
    def bad_csv(error):
        return jsonify(error="CSV 引号结构异常或单个字段超过解析限制，整批已回滚。"), 400

    @app.errorhandler(404)
    def missing(error):
        return jsonify(error="资源不存在。"), 404

    @app.errorhandler(413)
    def too_large(error):
        return jsonify(error="请求超过 4 MiB。"), 413

    @app.errorhandler(sqlite3.OperationalError)
    def unavailable(error):
        app.logger.exception("数据库暂不可用")
        return jsonify(error="数据库暂不可用。"), 503

    @app.before_request
    def same_origin():
        if request.method == "POST" and request.headers.get("Origin") not in (
            None,
            request.host_url.rstrip("/"),
        ):
            raise InputError("来源与当前应用不一致。")

    @app.after_request
    def no_sniff(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8764)
    args = parser.parse_args()
    create_app().run(host="127.0.0.1", port=args.port, debug=False)
