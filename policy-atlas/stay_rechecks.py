"""Append a reviewed version to an existing lodging bill and compare it to its parent."""
import json
from flask import abort, jsonify

from stays import bill, calculate
from store import connect


def evidence(night):
    if night is None:
        return None
    return {key: night[key] for key in ("city","cents","cap_cents","excess_cents","reason","citations")}


def changes(previous, current):
    old = {n["date"]: n for n in previous["nights"]}
    new = {n["date"]: n for n in current["nights"]}
    compared = []
    for day in sorted(old.keys() | new.keys()):
        before, after = evidence(old.get(day)), evidence(new.get(day))
        if before != after:
            compared.append({"date": day, "before": before, "after": after})
    return compared


def register_rechecks(app, payload, field):
    @app.get("/api/stays/<reference>/versions/<int:revision>")
    def read_version(reference, revision):
        with connect(app.config["DB"]) as db:
            row = db.execute("SELECT snapshot FROM stay_checks WHERE reference=? AND revision=?",
                             (reference, revision)).fetchone()
        return jsonify(json.loads(row[0])) if row else abort(404, "未找到这版账单。")

    @app.post("/api/stays/<reference>/rechecks")
    def recheck(reference):
        data = payload()
        expected = data.get("expected_revision")
        if type(expected) is not int or not 1 <= expected < 2**63 - 1:
            abort(400, "请先查阅待复核的账单版本。")
        form = bill(data)
        reviewer, note = field(data, "reviewer", 64), field(data, "note", 600)
        if len(reviewer.splitlines()) != 1:
            abort(400, "经办署名须为单行文本。")
        submission = json.dumps({"bill":form,"reviewer":reviewer,"note":note}, ensure_ascii=False)
        with connect(app.config["DB"]) as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM stay_checks WHERE reference=? AND revision=?",
                             (reference, expected + 1)).fetchone()
            if old:
                if old["submission"] == submission:
                    return jsonify(json.loads(old["snapshot"])), 200
                abort(409, "已有经办人提交了该版的后续复核，请读取最新版本。")
            latest = db.execute("SELECT revision,snapshot FROM stay_checks WHERE reference=? "
                                "ORDER BY revision DESC LIMIT 1", (reference,)).fetchone()
            if not latest:
                abort(404, "未找到待复核的账单。")
            if expected != latest["revision"]:
                abort(409, "版本与已保存的账单不一致，请读取最新版本。")
            previous = json.loads(latest["snapshot"])
            current = calculate(app, db, reference, expected + 1, form)
            current["recheck"] = {"previous_revision": expected, "reviewer": reviewer, "note": note,
                                  "previous_role": previous["role"], "changes": changes(previous, current),
                                  "previous_known_excess_cents": previous["known_excess_cents"],
                                  "previous_pending_nights": previous["pending_nights"]}
            db.execute("INSERT INTO stay_checks VALUES (?,?,?,?)",
                       (reference, expected + 1, submission, json.dumps(current, ensure_ascii=False)))
        return jsonify(current), 201

