"""Run with python app.py --port 8762 (loopback by default)."""
import argparse
import json
import os
import re
import sqlite3
from datetime import date
from pathlib import Path

from flask import Flask, abort, jsonify, request

import store
from agent import run_agent
from audience import ALIASES
from reviews import register_reviews
from stays import register_stays
from stay_rechecks import register_rechecks
from stay_handovers import register_handovers

ROOT = Path(__file__).resolve().parent


def bounded_setting(config, key, minimum, maximum):
    value = str(config[key]).strip()
    if not value.isascii() or not value.isdecimal() or len(value) > 5 or not minimum <= int(value) <= maximum:
        raise ValueError(f"POLICY_{key} 必须为 {minimum} 至 {maximum} 的整数。")
    return int(value)


def create_app(database=None, overrides=None):
    app = Flask(__name__, static_folder=str(ROOT / "static"), static_url_path="/assets")
    app.config.update(MAX_CONTENT_LENGTH=256*1024, DB=str(database or os.getenv("POLICY_ATLAS_DB") or ROOT/"var"/"atlas.sqlite3"),
                      MODEL_BASE=os.getenv("POLICY_MODEL_BASE", ""), MODEL_KEY=os.getenv("POLICY_MODEL_KEY", ""),
                      MODEL_NAME=os.getenv("POLICY_MODEL_NAME", ""),
                      MODEL_PROTOCOL=os.getenv("POLICY_MODEL_PROTOCOL", "tools"),
                      MODEL_TIMEOUT=os.getenv("POLICY_MODEL_TIMEOUT", "60"),
                      MODEL_MAX_TOKENS=os.getenv("POLICY_MODEL_MAX_TOKENS", "256"),
                      MODEL_NO_THINK=os.getenv("POLICY_MODEL_NO_THINK", "0"))
    if overrides:
        app.config.update(overrides)
    hosts = app.config.get("TRUSTED_HOSTS")
    if hosts is None:
        hosts = os.getenv("POLICY_TRUSTED_HOSTS", "localhost,127.0.0.1").split(",")
    hosts = [host.strip().lower() for host in hosts]
    if not hosts or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host)
                        or ".." in host for host in hosts):
        raise ValueError("POLICY_TRUSTED_HOSTS 需填写逗号分隔的确切主机名或 IPv4 地址。")
    app.config["TRUSTED_HOSTS"] = hosts
    if app.config["MODEL_PROTOCOL"] not in ("tools", "ollama"):
        raise ValueError("POLICY_MODEL_PROTOCOL 必须为 tools 或 ollama。")
    app.config["MODEL_TIMEOUT"] = bounded_setting(app.config, "MODEL_TIMEOUT", 1, 300)
    app.config["MODEL_MAX_TOKENS"] = bounded_setting(app.config, "MODEL_MAX_TOKENS", 64, 1024)
    no_think = str(app.config["MODEL_NO_THINK"]).lower().strip()
    if no_think not in {"0", "1", "false", "true"}:
        raise ValueError("POLICY_MODEL_NO_THINK 必须为 0 或 1。")
    app.config["MODEL_NO_THINK"] = no_think in {"1", "true"}
    store.init(app.config["DB"])

    def payload():
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            abort(400, "需要 JSON 对象。")
        return data

    def field(data, key, max_len):
        value = data.get(key)
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= max_len or "\x00" in value:
            abort(400, f"{key} 必须为 1 至 {max_len} 字的文本。")
        return value.strip()

    def has_model():
        return bool(app.config["MODEL_BASE"] and app.config["MODEL_NAME"])

    register_reviews(app, payload, field)
    register_stays(app, payload)
    register_rechecks(app, payload, field)
    register_handovers(app, payload, field)

    def optional_date(data, key):
        value = data.get(key)
        if value is None:
            return None
        try:
            if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
                raise ValueError()
        except ValueError:
            abort(400, f"{key} 应为 YYYY-MM-DD 格式的有效日期或 null。")
        return value

    @app.get("/")
    def index():
        return app.send_static_file("index.html")

    @app.get("/api/config")
    def config():
        return jsonify(model_enabled=has_model(), applicant_roles=sorted(set(ALIASES.values()) - {"*"}))

    @app.route("/api/documents", methods=["GET", "POST"])
    def documents():
        with store.connect(app.config["DB"]) as db:
            if request.method == "GET":
                return jsonify(store.documents(db, optional_date(request.args, "effective_on")))
            data = payload()
            title, body = field(data, "title", 100), field(data, "body", 24000)
            valid_from, valid_to = optional_date(data, "valid_from"), optional_date(data, "valid_to")
            if valid_from and valid_to and valid_from > valid_to:
                abort(400, "截止日期不得早于生效日期。")
            lines = [line.strip() for line in body.splitlines() if line.strip()]
            if not lines or len(lines) > 200 or any(len(line) > 1200 for line in lines):
                abort(400, "每份制度应有 1 至 200 个非空条款，每行最多 1200 字。")
            doc_id, fresh = store.insert_document(db, title, lines, valid_from, valid_to)
            return jsonify(id=doc_id, created=fresh, clause_count=len(lines), valid_from=valid_from,
                           valid_to=valid_to), 201 if fresh else 200

    @app.get("/api/documents/<int:doc_id>")
    def document(doc_id):
        with store.connect(app.config["DB"]) as db:
            doc = store.document(db, doc_id)
        return jsonify(doc) if doc else abort(404, "制度不存在。")

    @app.route("/api/runs", methods=["GET", "POST"])
    def runs():
        if request.method == "GET":
            with store.connect(app.config["DB"]) as db:
                rows = db.execute("""
                    SELECT r.id,r.created,r.mode,r.status,r.question,r.travel_date,r.applicant_role,
                           v.state AS review_state,s.parent_id AS review_parent_id
                    FROM runs r LEFT JOIN review_cases v ON v.run_id=r.id
                                LEFT JOIN review_supplements s ON s.run_id=r.id
                    ORDER BY r.created DESC,r.id LIMIT 50
                """)
                return jsonify([dict(row) for row in rows])
        data = payload()
        question = field(data, "question", 240)
        applicant_role = None
        if data.get("applicant_role") is not None:
            applicant_role = field(data, "applicant_role", 40)
            if len(applicant_role.splitlines()) != 1:
                abort(400, "applicant_role 应为单行人员身份。")
        travel_date = optional_date(data, "travel_date")
        mode = data.get("mode", "offline")
        if mode not in ("offline", "model"):
            abort(400, "请选择 offline 或 model 模式。")
        if mode == "model" and not has_model():
            abort(400, "尚未配置模型服务，可使用离线模式。")
        result = run_agent(app.config["DB"], app.config, question, mode, travel_date, applicant_role)
        return jsonify(result), 502 if result["status"] == "failed" else 201

    @app.get("/api/runs/<run_id>")
    def run(run_id):
        with store.connect(app.config["DB"]) as db:
            row = db.execute("SELECT snapshot FROM runs WHERE id=?", (run_id,)).fetchone()
        return jsonify(json.loads(row[0])) if row else abort(404, "运行记录不存在。")

    @app.errorhandler(400)
    @app.errorhandler(404)
    @app.errorhandler(409)
    @app.errorhandler(413)
    def error(exc):
        return jsonify(error="请求体过大。" if exc.code == 413 else exc.description), exc.code

    @app.errorhandler(sqlite3.OperationalError)
    def store_error(exc):
        app.logger.exception("数据库暂不可用")
        return jsonify(error="数据库暂不可用。"), 503

    # Flask validates the Host while routing. Browsers must also write from the same origin.
    @app.before_request
    def restrict():
        if request.method == "POST" and request.headers.get("Origin") not in (None, request.host_url.rstrip("/")):
            abort(400, "请求来源与当前应用不一致。")

    @app.after_request
    def protect(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self'; script-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        return response

    app.json.ensure_ascii = False
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8762)
    args = parser.parse_args()
    create_app().run(host="127.0.0.1", port=args.port, debug=False)

