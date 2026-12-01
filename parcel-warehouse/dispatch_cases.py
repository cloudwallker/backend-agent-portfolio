"""Turn a station's saved dispatch discrepancies into attributable shift work."""
import json
import hashlib
import re
from datetime import date, datetime, timedelta, timezone

from flask import abort, jsonify, request

from manifests import check_view, compare, label, metadata, save_check
from handoffs import payload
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
    receipt = db.execute("SELECT check_id,outcome,review_row,reviewer,note,reviewed_at FROM dispatch_resolution "
                         "WHERE case_id=?", (case_id,)).fetchone()
    item["resolution"] = None
    if receipt:
        closing = dict(receipt)
        closing["review_row"] = json.loads(closing["review_row"]) if closing["review_row"] else None
        closing["snapshot"] = check_view(db, closing["check_id"], details=False)
        item["resolution"] = closing
    return item


def review_text(body, key, limit):
    value = body.get(key)
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= limit or
            any(ord(c) < 32 or 0xd800 <= ord(c) <= 0xdfff for c in value)):
        raise InputError("请填写有效的复核署名和单行说明。")
    return value.strip()


def resolution_evidence(db, item, key):
    snapshot = check_view(db, key)
    if (snapshot["station"], snapshot["day"]) != (item["station"], item["day"]):
        abort(409, "复查快照必须属于原工单的同一站点与业务日。")
    if key == item["origin_check"]:
        abort(409, "请选择建单之后、已反映差异变化的快照。")
    require_current(db, snapshot)
    row = next((r for r in snapshot["rows"] if r["parcel_id"] == item["parcel_id"]), None)
    if row is None and item["issue"] == "unexpected":
        # A fresh comparison can reuse an older snapshot with the same rows. The replacement
        # event comes from today's canonical fact in this transaction, not from a missing row.
        original = item["original_row"]["scan"]
        scan = db.execute("""SELECT s.parcel_id,s.event_id,s.occurred_at,s.local_day,s.station,
                                    s.kind,s.batch_id,b.filename,s.row_number
                             FROM parcel_fact f JOIN scan_event s ON s.event_id=f.ship_id
                             JOIN import_batch b ON b.id=s.batch_id
                             WHERE f.parcel_id=? AND s.parcel_id=f.parcel_id
                               AND f.day=s.local_day AND s.kind='SHIPPED'""", (item["parcel_id"],)).fetchone()
        if (scan and original and (scan["local_day"], scan["station"]) != (item["day"], item["station"])
                and (scan["occurred_at"], scan["event_id"]) < (original["occurred_at"], original["event_id"])
                and scan["event_id"] != original["event_id"]):
            proof = {"parcel_id": item["parcel_id"], "scan": dict(scan)}
            return "reassigned_first_shipment", json.dumps(proof, ensure_ascii=False)
        abort(409, "计划外件已离开快照，但尚无可核实的首发变更凭证。")
    if key < item["origin_check"]:
        abort(409, "请选择建单之后、已反映差异变化的快照。")
    if row and row["status"] == "local":
        return "matched_local", json.dumps(row, ensure_ascii=False)
    if (row is None and item["issue"] in ("missing", "other_station")
            and snapshot["version"] > item["origin"]["version"]):
        return "removed_from_plan", None
    abort(409, "该运单仍有差异，请核对发运扫描或上游更正清单后再办结。")


def batch_result(db, check_id):
    return [r[0] for r in db.execute("SELECT case_id FROM dispatch_case_source WHERE check_id=? ORDER BY parcel_id",
                                      (check_id,))]


def register_dispatch_cases(app, path):
    @app.get("/api/dispatch-case-scopes")
    def shift_scopes():
        with connect(path) as db:
            stations = db.execute("SELECT DISTINCT station FROM dispatch_manifest ORDER BY station")
            today = datetime.now(timezone(timedelta(hours=8))).date()
            return jsonify(stations=[row[0] for row in stations], teams=sorted(set(ROUTES.values())),
                           business_day=today.isoformat())

    @app.get("/api/dispatch-case-backlog")
    def team_backlog():
        station = label(request.args.get("station"), 100)
        team = request.args.get("team")
        cutoff = request.args.get("as_of", "")
        minimum = request.args.get("min_days", "0")
        if team not in ROUTES.values() or not re.fullmatch(r"[0-9]{1,7}", minimum):
            raise InputError("请指定受理班组和非负整数天数。")
        try:
            day = date.fromisoformat(cutoff)
            if day.isoformat() != cutoff:
                raise ValueError()
        except ValueError:
            raise InputError("截止业务日应为 YYYY-MM-DD。") from None
        ordinal = day.toordinal() - int(minimum)
        last_day = date.fromordinal(ordinal).isoformat() if ordinal > 0 else ""
        scope = hashlib.sha256(json.dumps([station, team, cutoff, int(minimum)]).encode()).hexdigest()[:16]
        cursor = request.args.get("cursor")
        with connect(path) as db:
            db.execute("BEGIN")
            after_day, after_id = "", 0
            if cursor is None:
                ceiling = db.execute("SELECT COALESCE(MAX(id),0) FROM dispatch_case").fetchone()[0]
            else:
                match = re.fullmatch(r"([a-f0-9]{16}):([0-9]{1,19}):([0-9]{1,19})", cursor)
                if not match or match[1] != scope:
                    raise InputError("翻页游标与当前筛选不符，请重新查询。")
                ceiling, after_id = int(match[2]), int(match[3])
                if not 0 < after_id <= ceiling < 2**63:
                    raise InputError("无效的翻页游标。")
                anchor = db.execute("SELECT day FROM dispatch_case WHERE id=? AND station=? AND team=? AND day<=?",
                                    (after_id, station, team, last_day)).fetchone()
                if not anchor:
                    raise InputError("翻页位置不存在，请重新查询。")
                after_day = anchor[0]
            where = " FROM dispatch_case c WHERE c.station=? AND c.team=? AND c.state='open' AND c.day<=? AND c.id<=?"
            args = (station, team, last_day, ceiling)
            total = db.execute("SELECT COUNT(*)" + where, args).fetchone()[0]
            rows = db.execute("SELECT " + COLUMNS +
                              ",(SELECT manifest_id FROM dispatch_check WHERE id=c.origin_check) AS origin_manifest" +
                              where + " AND (c.day,c.id)>(?,?) ORDER BY c.day,c.id LIMIT 26", (*args, after_day, after_id)).fetchall()
            items = [{**dict(r), "age_days": (day - date.fromisoformat(r["day"])).days} for r in rows[:25]]
            following = f"{scope}:{ceiling}:{items[-1]['id']}" if len(rows) > 25 else None
            return jsonify(cases=items, total=total, next_cursor=following)

    @app.post("/api/dispatch-cases/<int:case_id>/checks")
    def review_current_dispatch(case_id):
        with connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            case = db.execute("SELECT station,day FROM dispatch_case WHERE id=?", (case_id,)).fetchone()
            if not case:
                abort(404)
            latest = db.execute("SELECT id FROM dispatch_manifest WHERE station=? AND day=? ORDER BY version DESC LIMIT 1",
                                (case["station"], case["day"])).fetchone()
            snapshot, status = save_check(db, metadata(db, latest[0]))
            return jsonify(snapshot), status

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
            db.execute("BEGIN")
            return jsonify(detail(db, case_id))

    @app.post("/api/dispatch-cases/<int:case_id>/resolution")
    def resolve_dispatch_case(case_id):
        body = payload()
        key = body.get("check_id")
        if type(key) is not int or not 1 <= key <= 2**63-1:
            raise InputError("请选择有效的复查快照。")
        reviewer = review_text(body, "reviewer", 64)
        note = review_text(body, "note", 500)
        with connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            item = detail(db, case_id)
            prior = item["resolution"]
            if prior:
                if (key, reviewer, note) == (prior["check_id"], prior["reviewer"], prior["note"]):
                    return jsonify(item), 200
                abort(409, "工单已经办结，请查阅已登记的复核记录。")
            outcome, proof = resolution_evidence(db, item, key)
            db.execute("INSERT INTO dispatch_resolution VALUES (?,?,?,?,?,?,?)",
                       (case_id, key, outcome, proof, reviewer, note, now()))
            db.execute("UPDATE dispatch_case SET state='closed' WHERE id=?", (case_id,))
            return jsonify(detail(db, case_id)), 201

