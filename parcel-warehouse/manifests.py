"""Versioned whole-station dispatch plans and immutable comparisons to canonical shipment scans."""
import csv
import hashlib
import io
import json
from datetime import date

from flask import abort, jsonify

from handoffs import payload
from warehouse import IDENTIFIER, MAX_ROWS, InputError, connect, now


META = "id,station,day,version,filename,created_at"
ACTUAL = """
    SELECT s.parcel_id,s.event_id,s.kind,s.station,s.batch_id,s.row_number,s.occurred_at,b.filename
    FROM parcel_fact f JOIN scan_event s ON s.event_id=f.ship_id
    JOIN import_batch b ON b.id=s.batch_id
    WHERE f.day=? AND (s.station=? OR EXISTS (
        SELECT 1 FROM dispatch_line l WHERE l.manifest_id=? AND l.parcel_id=s.parcel_id))
"""


def label(value, size):
    if (not isinstance(value, str) or not 1 <= len(value.strip()) <= size
            or any(ord(c) < 32 or 0xd800 <= ord(c) <= 0xdfff for c in value)):
        raise InputError("站点和来源文件名需要有效的单行文本。")
    return value.strip()


def plan_input(body):
    station, filename = label(body.get("station"), 100), label(body.get("filename"), 160)
    day, expected = body.get("day"), body.get("expected_version")
    try:
        if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
            raise ValueError()
    except ValueError:
        raise InputError("发运日应为 YYYY-MM-DD 格式。") from None
    if type(expected) is not int or not 0 <= expected <= 2147483647:
        raise InputError("需要提供非负整数 expected_version。")
    text = body.get("csv")
    if not isinstance(text, str) or "\x00" in text:
        raise InputError("需要提供含 parcel_id 表头的清单 CSV。")
    normalized = text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    reader = csv.reader(io.StringIO(normalized, newline=""), strict=True)
    if next(reader, None) != ["parcel_id"]:
        raise InputError("清单表头应为 parcel_id。")
    lines = {}
    while True:
        number = reader.line_num + 1
        row = next(reader, None)
        if row is None:
            break
        parcel = row[0].strip() if len(row) == 1 else ""
        if not IDENTIFIER.fullmatch(parcel) or parcel in lines:
            raise InputError(f"清单第 {number} 行运单编号无效或重复。")
        if len(lines) >= MAX_ROWS:
            raise InputError(f"一份清单最多 {MAX_ROWS} 条运单。")
        lines[parcel] = number
    return station, day, filename, expected, hashlib.sha256(normalized.encode()).hexdigest(), lines


def metadata(db, key):
    row = db.execute(f"SELECT {META} FROM dispatch_manifest WHERE id=?", (key,)).fetchone()
    if row is None:
        abort(404)
    return dict(row)


def compare(db, plan):
    lines = dict(db.execute("SELECT parcel_id,row_number FROM dispatch_line WHERE manifest_id=?", (plan["id"],)))
    scans = {r["parcel_id"]: dict(r) for r in db.execute(ACTUAL, (plan["day"], plan["station"], plan["id"]))}
    counts = {"planned": len(lines), "local": 0, "other_station": 0, "missing": 0, "unexpected": 0}
    rows = []
    for parcel in sorted(lines.keys() | scans.keys()):
        scan = scans.get(parcel)
        if parcel not in lines:
            status = "unexpected"
        elif scan is None:
            status = "missing"
        elif scan["station"] == plan["station"]:
            status = "local"
        else:
            status = "other_station"
        counts[status] += 1
        rows.append({"parcel_id": parcel, "status": status, "plan_row": lines.get(parcel), "scan": scan})
    return counts, rows


def check_view(db, key, details=True):
    selected = "c.rows_json," if details else ""
    row = db.execute(f"""SELECT c.id,c.created_at,c.manifest_id,c.counts,{selected}
                       m.version,m.station,m.day,m.filename FROM dispatch_check c
                       JOIN dispatch_manifest m ON m.id=c.manifest_id WHERE c.id=?""", (key,)).fetchone()
    if row is None:
        abort(404)
    result = dict(row)
    result["counts"] = json.loads(result["counts"])
    if details:
        result["rows"] = json.loads(result.pop("rows_json"))
    return result


def save_check(db, plan):
    """The caller holds the write transaction and has selected the current plan."""
    key = plan["id"]
    counts, rows = compare(db, plan)
    data = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(data.encode()).hexdigest()
    original = db.execute("SELECT id FROM dispatch_check WHERE manifest_id=? AND digest=?", (key, digest)).fetchone()
    if original:
        return check_view(db, original[0]), 200
    new_id = db.execute("INSERT INTO dispatch_check(manifest_id,digest,created_at,counts,rows_json) VALUES (?,?,?,?,?)",
                        (key, digest, now(), json.dumps(counts), data)).lastrowid
    return check_view(db, new_id), 201


def register_manifests(app, path):
    @app.get("/api/manifests")
    def manifest_index():
        with connect(path) as db:
            plans = db.execute(f"SELECT {META} FROM dispatch_manifest ORDER BY id DESC")
            return jsonify(manifests=[dict(p) for p in plans])

    @app.post("/api/manifests")
    def import_manifest():
        station, day, filename, expected, digest, lines = plan_input(payload())
        with connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            revisions = "FROM dispatch_manifest WHERE station=? AND day=?"
            latest = db.execute("SELECT version,digest,id " + revisions + " ORDER BY version DESC LIMIT 1",
                                (station, day)).fetchone()
            version = latest["version"] if latest else 0
            if expected != version:
                original = db.execute("SELECT id " + revisions + " AND version IN (?,?) AND digest=? ORDER BY version DESC LIMIT 1",
                                      (station, day, expected, expected + 1, digest)).fetchone()
                if original and expected < version:
                    return jsonify(metadata(db, original["id"])), 200
                return jsonify(error="清单版本已变化，请先查看当前版本。", current_version=version), 409
            if latest and latest["digest"] == digest:
                return jsonify(metadata(db, latest["id"])), 200
            key = db.execute("""INSERT INTO dispatch_manifest(station,day,version,filename,digest,created_at)
                                VALUES (?,?,?,?,?,?)""", (station, day, version + 1, filename, digest, now())).lastrowid
            db.executemany("INSERT INTO dispatch_line VALUES (?,?,?)", ((key, p, n) for p, n in lines.items()))
            return jsonify(metadata(db, key)), 201

    @app.get("/api/manifests/<int:key>")
    def read_manifest(key):
        with connect(path) as db:
            plan = metadata(db, key)
            lines = db.execute("SELECT parcel_id,row_number FROM dispatch_line WHERE manifest_id=? ORDER BY row_number", (key,))
            return jsonify(**plan, lines=[dict(r) for r in lines])

    @app.post("/api/manifests/<int:key>/checks")
    def freeze_check(key):
        with connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            plan = metadata(db, key)
            latest = db.execute("SELECT MAX(version) FROM dispatch_manifest WHERE station=? AND day=?",
                                (plan["station"], plan["day"])).fetchone()[0]
            if latest != plan["version"]:
                return jsonify(error="请用最新清单版本核对；旧交接记录可从历史回看。", current_version=latest), 409
            snapshot, status = save_check(db, plan)
            return jsonify(snapshot), status

    @app.get("/api/manifests/<int:key>/checks")
    def check_history(key):
        with connect(path) as db:
            metadata(db, key)
            ids = db.execute("SELECT id FROM dispatch_check WHERE manifest_id=? ORDER BY id DESC", (key,))
            return jsonify(checks=[check_view(db, r[0], details=False) for r in ids])

    @app.get("/api/manifest-checks/<int:key>")
    def read_dispatch_check(key):
        with connect(path) as db:
            return jsonify(check_view(db, key))
