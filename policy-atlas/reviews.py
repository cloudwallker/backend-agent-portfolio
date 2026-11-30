"""Manual dispositions are stored separately from the immutable retrieval run."""
from datetime import datetime, timezone
import json

from flask import abort, jsonify, request

import store
from agent import run_agent


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def register_reviews(app, payload, field):
    def find_run(db, run_id):
        row = db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            abort(404, "运行记录不存在。")
        return row["status"]

    def find_review(db, run_id):
        row = db.execute("SELECT * FROM review_cases WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            return None
        history = []
        for supplement in db.execute("""
            SELECT s.revision,s.run_id,s.created,s.reviewer,s.note,s.documents,s.closes_case,r.snapshot
            FROM review_supplements s JOIN runs r ON r.id=s.run_id
            WHERE s.parent_id=? ORDER BY s.revision
        """, (run_id,)):
            entry = dict(supplement)
            snapshot = json.loads(entry.pop("snapshot"))
            entry["documents"] = json.loads(entry["documents"])
            entry["document_ids"] = [doc["id"] for doc in entry["documents"]]
            entry["closes_case"] = bool(entry["closes_case"])
            entry.update({key: snapshot[key] for key in ("status", "answer", "citations")})
            history.append(entry)
        return {**row, "supplements": history}

    @app.route("/api/runs/<run_id>/review", methods=["GET", "POST"])
    def review(run_id):
        with store.connect(app.config["DB"]) as db:
            write = request.method == "POST"
            if write:
                if payload():
                    abort(400, "提交复核时只需空 JSON 对象。")
                db.execute("BEGIN IMMEDIATE")
            else:
                db.execute("BEGIN")
            status = find_run(db, run_id)
            current = find_review(db, run_id)
            if not write or current is not None:
                return jsonify(review=current)
            if db.execute("SELECT 1 FROM review_supplements WHERE run_id=?", (run_id,)).fetchone():
                abort(409, "复查运行已归入原复核单，请从原单继续处理。")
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
            if existing["decision"] is not None:
                if (existing["reviewer"], existing["decision"], existing["note"]) != (reviewer, decision, note):
                    abort(409, "该复核单已有经办意见，不能覆盖。")
                return jsonify(review=existing)
            db.execute("""
                UPDATE reviews SET state='resolved',reviewer=?,decision=?,note=?,resolved_at=?
                WHERE run_id=?
            """, (reviewer, decision, note, utc_now(), run_id))
            return jsonify(review=find_review(db, run_id))

    @app.post("/api/runs/<run_id>/review/supplements")
    def supplement(run_id):
        data = payload()
        if set(data) != {"expected_revision", "reviewer", "note", "document_ids"}:
            abort(400, "需要补件版本号、制度版本、经办署名和补件说明。")
        expected = data["expected_revision"]
        if type(expected) is not int or not 0 <= expected < 2147483647:
            abort(400, "expected_revision 应为非负整数。")
        reviewer = field(data, "reviewer", 64)
        note = field(data, "note", 1500)
        if len(reviewer.splitlines()) != 1:
            abort(400, "经办署名须写在一行。")
        ids = data["document_ids"]
        if not isinstance(ids, list) or not 1 <= len(ids) <= 12 or any(
            type(i) is not int or not 0 < i < 2**63 for i in ids
        ) or len(set(ids)) != len(ids):
            abort(400, "每次补件需要 1 至 12 个不同的制度版本 ID。")
        ids = sorted(ids)
        with store.connect(app.config["DB"]) as db:
            # Offline verification and all writes share a short transaction. A
            # disconnected client can replay its round after the commit.
            db.execute("BEGIN IMMEDIATE")
            find_run(db, run_id)
            case = find_review(db, run_id)
            if not case or case["decision"] != "request_documents":
                abort(409, "该复核单尚未要求补充材料。")
            if expected < case["revision"]:
                previous = case["supplements"][expected]
                if (ids, reviewer, note) == (previous["document_ids"], previous["reviewer"], previous["note"]):
                    return jsonify(review=case, supplement=previous)
                abort(409, "该轮补件已提交，内容不同，请刷新原单。")
            if expected != case["revision"] or case["state"] != "awaiting_documents":
                abort(409, "补件版本已变更或原单已办结，请刷新原单。")
            marks = ",".join("?" for _ in ids)
            docs = [dict(row) for row in db.execute(
                f"SELECT id,title,valid_from,valid_to FROM documents WHERE id IN ({marks}) ORDER BY id", ids
            )]
            if len(docs) != len(ids):
                abort(404, "至少一个制度版本不存在。")
            original = json.loads(db.execute("SELECT snapshot FROM runs WHERE id=?", (run_id,)).fetchone()[0])
            child = run_agent(app.config["DB"], app.config, original["question"], "offline",
                              original.get("travel_date"), original.get("applicant_role"),
                              transaction=db, review_parent_id=run_id)
            closes = child["status"] == "answered" and any(c["document_id"] in ids for c in child["citations"])
            db.execute("""
                INSERT INTO review_supplements(parent_id,revision,run_id,created,reviewer,note,documents,closes_case)
                VALUES (?,?,?,?,?,?,?,?)
            """, (run_id, expected + 1, child["id"], utc_now(), reviewer, note, json.dumps(docs, ensure_ascii=False), closes))
            updated = find_review(db, run_id)
            return jsonify(review=updated, supplement=updated["supplements"][-1]), 201

    @app.get("/api/reviews")
    def review_queue():
        state = request.args.get("state", "pending")
        raw_page = request.args.get("page", "1")
        if state not in ("pending", "awaiting_documents", "resolved") or not raw_page.isascii() or not raw_page.isdecimal():
            abort(400, "队列状态或页码无效。")
        if len(raw_page) > 7 or int(raw_page) < 1:
            abort(400, "页码须为 1 至 9999999 的整数。")
        page = int(raw_page)
        with store.connect(app.config["DB"]) as db:
            db.execute("BEGIN")
            total = db.execute("SELECT COUNT(*) FROM review_cases WHERE state=?", (state,)).fetchone()[0]
            rows = db.execute("""
                SELECT v.*,r.question,r.travel_date,r.status
                FROM review_cases v JOIN runs r ON r.id=v.run_id WHERE v.state=?
                ORDER BY v.opened_at DESC,v.run_id LIMIT 20 OFFSET ?
            """, (state, (page - 1) * 20))
            return jsonify(items=[dict(row) for row in rows], total=total, page=page, page_size=20)
