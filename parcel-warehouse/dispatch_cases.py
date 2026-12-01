"""Turn a station's saved dispatch discrepancies into attributable shift work."""
import json

from flask import abort, jsonify, request

from manifests import check_view, compare, metadata
from warehouse import InputError, connect, now


ROUTES = {"missing": "网点运营", "other_station": "运输调度", "unexpected": "网点运营"}
COLUMNS = "id,station,day,parcel_id,origin_check,issue,team,state,created_at"


def require_current(db, snapshot):
    latest = db.execute("SELECT MAX(version) FROM dispatch_manifest WHERE station=? AND day=?",
                        (snapshot["station"], snapshot["day"])).fetchone()[0]
    if latest != snapshot["version"]:
        abort(409, "清单已更正，请在最新版本重新核对并保存快照。")
    _, rows = compare(db, metadata(db, snapshot["manifest_id"]))
    if rows != snapshot["rows"]:
        abort(409, "发运扫描已变化，请重新核对并保存快照。")


def detail(db, case_id):
    row = db.execute(f"SELECT {COLUMNS},original_row FROM dispatch_case WHERE id=?", (case_id,)).fetchone()
    if not row:
        abort(404)
    item = dict(row)
    item["original_row"] = json.loads(item["original_row"])
    item["origin"] = check_view(db, item["origin_check"], details=False)
    return item


def batch_result(db, check_id):
    return [r[0] for r in db.execute("SELECT case_id FROM dispatch_case_source WHERE check_id=? ORDER BY parcel_id",
                                      (check_id,))]


def register_dispatch_cases(app, path):
    @app.errorhandler(409)
    def dispatch_conflict(error):
        return jsonify(error=error.description), 409

    @app.post("/api/manifest-checks/<int:key>/cases")
    def open_dispatch_cases(key):
        with connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM dispatch_case_batch WHERE check_id=?", (key,)).fetchone():
                return jsonify(case_ids=batch_result(db, key)), 200
            snapshot = check_view(db, key)
            require_current(db, snapshot)
            stamp = now()
            db.execute("INSERT INTO dispatch_case_batch VALUES (?,?)", (key, stamp))
            for row in snapshot["rows"]:
                issue = row["status"]
                if issue == "local":
                    continue
                scope = (snapshot["station"], snapshot["day"], row["parcel_id"])
                existing = db.execute("SELECT id FROM dispatch_case WHERE station=? AND day=? AND parcel_id=? "
                                      "AND state='open'", scope).fetchone()
                if existing:
                    case_id = existing[0]
                else:
                    case_id = db.execute("""INSERT INTO dispatch_case
                        (station,day,parcel_id,origin_check,issue,team,original_row,created_at)
                        VALUES (?,?,?,?,?,?,?,?)""",
                        (*scope, key, issue, ROUTES[issue], json.dumps(row, ensure_ascii=False), stamp)).lastrowid
                db.execute("INSERT INTO dispatch_case_source VALUES (?,?,?)", (key, row["parcel_id"], case_id))
            return jsonify(case_ids=batch_result(db, key)), 201

    @app.get("/api/manifest-checks/<int:key>/cases")
    def dispatch_queue(key):
        state = request.args.get("state", "open")
        page = request.args.get("page", "1")
        if state not in ("open", "closed") or not page.isascii() or not page.isdigit() or not 1 <= len(page) <= 7 or int(page) < 1:
            raise InputError("需要有效的工单状态与页码。")
        with connect(path) as db:
            db.execute("BEGIN")
            snap = check_view(db, key, details=False)
            scope = (snap["station"], snap["day"], state)
            where = " FROM dispatch_case WHERE station=? AND day=? AND state=?"
            total = db.execute("SELECT COUNT(*)" + where, scope).fetchone()[0]
            cases = db.execute("SELECT " + COLUMNS + where + " ORDER BY id LIMIT 25 OFFSET ?",
                               (*scope, (int(page) - 1) * 25))
            return jsonify(total=total, cases=[dict(row) for row in cases])

    @app.get("/api/dispatch-cases/<int:case_id>")
    def dispatch_case(case_id):
        with connect(path) as db:
            return jsonify(detail(db, case_id))

