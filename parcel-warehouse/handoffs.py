"""One operations case per parcel, anchored to immutable diagnostic evidence."""
import json

from flask import abort, jsonify, request

from warehouse import InputError, connect, now


TEAMS = ("运输调度", "网点运营", "客户服务")
CASE_QUERY = """
    SELECT h.*, i.day AS source_day, f.day AS current_day, f.delivered_at, f.promised_at,
           CASE WHEN f.parcel_id IS NULL THEN 'unknown'
                WHEN f.delivered_at IS NULL THEN 'in_transit'
                WHEN f.delivered_at <= f.promised_at THEN 'on_time' ELSE 'late' END AS current_state
    FROM handoff h JOIN investigation i ON h.investigation_id=i.id
    LEFT JOIN parcel_fact f ON f.parcel_id=h.parcel_id
"""


def case_view(db, case_id):
    row = db.execute(CASE_QUERY + " WHERE h.id=?", (case_id,)).fetchone()
    if not row:
        abort(404)
    events = db.execute("SELECT version,action,team,note,recorded_at FROM handoff_event "
                        "WHERE handoff_id=? ORDER BY version", (case_id,))
    return {**dict(row), "history": [dict(e) for e in events]}


def payload():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise InputError("请提交 JSON 对象。")
    return data


def checked_team(team):
    if team not in TEAMS:
        raise InputError("请选择有效的负责班组。")
    return team


def log_event(db, case_id, version, action, team, note, stamp):
    db.execute("INSERT INTO handoff_event VALUES (?,?,?,?,?,?)", (case_id, version, action, team, note, stamp))


def create_case(db, parcel, source, title, team, stamp):
    case_id = db.execute("INSERT INTO handoff(parcel_id,investigation_id,finding,team,status,version,updated_at) "
                         "VALUES (?,?,?,?,'open',1,?)", (parcel, source, title, team, stamp)).lastrowid
    log_event(db, case_id, 1, "create", team, "", stamp)
    return case_view(db, case_id)


def register_handoffs(app, path):
    @app.get("/api/handoffs")
    def handoff_list():
        status = request.args.get("status", "open")
        if status not in ("open", "closed"):
            raise InputError("工单状态须为 open 或 closed。")
        with connect(path) as db:
            rows = db.execute(CASE_QUERY + " WHERE h.status=? ORDER BY h.updated_at DESC,h.id DESC", (status,))
            return jsonify(teams=TEAMS, cases=[dict(r) for r in rows])

    @app.get("/api/handoffs/<int:case_id>")
    def handoff_detail(case_id):
        with connect(path) as db:
            db.execute("BEGIN")
            return jsonify(case_view(db, case_id))

    @app.post("/api/handoffs")
    def start_handoff():
        data = payload()
        parcel, source = data.get("parcel_id"), data.get("investigation_id")
        if not isinstance(parcel, str) or not isinstance(source, str):
            raise InputError("请提供来源诊断与运单编号。")
        team = checked_team(data.get("team"))
        with connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT snapshot FROM investigation WHERE id=?", (source,)).fetchone()
            if not row:
                abort(404)
            finding = next((f for f in json.loads(row[0])["findings"] if parcel in f["parcel_ids"]), None)
            if not finding:
                raise InputError("该运单没有出现在所选诊断的异常证据中。")
            prior = db.execute("SELECT id FROM handoff WHERE parcel_id=?", (parcel,)).fetchone()
            if prior:
                return jsonify(case_view(db, prior[0])), 200
            return jsonify(create_case(db, parcel, source, finding["title"], team, now())), 201

    @app.post("/api/handoffs/<int:case_id>/actions")
    def update_handoff(case_id):
        data = payload()
        action, version, note = data.get("action"), data.get("version"), data.get("note")
        if action not in ("transfer", "close", "reopen") or type(version) is not int or version < 1:
            raise InputError("请指定有效动作与已读取的工单版本。")
        if not isinstance(note, str) or not 1 <= len(note.strip()) <= 300:
            raise InputError("处理意见应为 1–300 字。")
        with connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status,version,team FROM handoff WHERE id=?", (case_id,)).fetchone()
            if not row:
                abort(404)
            if row["version"] != version or (row["status"] == "closed") != (action == "reopen"):
                return jsonify(error="工单已更新，请按最新状态重新处理。"), 409
            team = checked_team(data.get("team")) if action == "transfer" else row["team"]
            if action == "transfer" and team == row["team"]:
                raise InputError("转交时请选择其他班组。")
            status = "closed" if action == "close" else "open"
            stamp = now()
            db.execute("UPDATE handoff SET team=?,status=?,version=?,updated_at=? WHERE id=?",
                       (team, status, version + 1, stamp, case_id))
            log_event(db, case_id, version + 1, action, team, note.strip(), stamp)
            return jsonify(case_view(db, case_id))
