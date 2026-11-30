"""Manual dispositions are stored separately from the immutable retrieval run."""
from datetime import datetime, timezone

from flask import abort, jsonify, request

import store


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def register_reviews(app, payload, field):
    def find_run(db, run_id):
        row = db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            abort(404, "运行记录不存在。")
        return row["status"]

    def find_review(db, run_id):
        row = db.execute("SELECT * FROM reviews WHERE run_id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    @app.route("/api/runs/<run_id>/review", methods=["GET", "POST"])
    def review(run_id):
        with store.connect(app.config["DB"]) as db:
            write = request.method == "POST"
            if write:
                if payload():
                    abort(400, "提交复核时只需空 JSON 对象。")
                db.execute("BEGIN IMMEDIATE")
            status = find_run(db, run_id)
            current = find_review(db, run_id)
            if not write or current is not None:
                return jsonify(review=current)
            if status not in {"conflict", "insufficient"}:
                abort(409, "只有条款待核或依据不足的查询可提交复核。")
            db.execute("INSERT INTO reviews(run_id,opened_at) VALUES (?,?)", (run_id, utc_now()))
            return jsonify(review=find_review(db, run_id)), 201

    @app.post("/api/runs/<run_id>/review/resolve")
    def resolve(run_id):
        data = payload()
        reviewer = field(data, "reviewer", 64)
        note = field(data, "note", 1500)
        decision = data.get("decision")
        if len(reviewer.splitlines()) != 1:
            abort(400, "经办署名须写在一行。")
        if decision not in ("guidance", "request_documents"):
            abort(400, "请选择给出执行意见或要求补充材料。")
        with store.connect(app.config["DB"]) as db:
            db.execute("BEGIN IMMEDIATE")
            find_run(db, run_id)
            existing = find_review(db, run_id)
            if existing is None:
                abort(409, "请先提交人工复核。")
            if existing["state"] == "resolved":
                if (existing["reviewer"], existing["decision"], existing["note"]) != (reviewer, decision, note):
                    abort(409, "该复核单已办结，已有意见不能覆盖。")
                return jsonify(review=existing)
            db.execute("""
                UPDATE reviews SET state='resolved',reviewer=?,decision=?,note=?,resolved_at=?
                WHERE run_id=?
            """, (reviewer, decision, note, utc_now(), run_id))
            return jsonify(review=find_review(db, run_id))

    @app.get("/api/reviews")
    def review_queue():
        state = request.args.get("state", "pending")
        raw_page = request.args.get("page", "1")
        if state not in ("pending", "resolved") or not raw_page.isascii() or not raw_page.isdecimal():
            abort(400, "队列状态或页码无效。")
        if len(raw_page) > 7 or int(raw_page) < 1:
            abort(400, "页码须为 1 至 9999999 的整数。")
        page = int(raw_page)
        with store.connect(app.config["DB"]) as db:
            db.execute("BEGIN")
            total = db.execute("SELECT COUNT(*) FROM reviews WHERE state=?", (state,)).fetchone()[0]
            rows = db.execute("""
                SELECT v.*,r.question,r.travel_date,r.status
                FROM reviews v JOIN runs r ON r.id=v.run_id WHERE v.state=?
                ORDER BY v.opened_at DESC,v.run_id LIMIT 20 OFFSET ?
            """, (state, (page - 1) * 20))
            return jsonify(items=[dict(row) for row in rows], total=total, page=page, page_size=20)
