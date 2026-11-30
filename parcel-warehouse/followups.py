"""Deadline queue over current unsigned facts, with frozen worklists and durable case evidence."""
import json
import re
import uuid
from datetime import datetime, timedelta, timezone

from flask import abort, jsonify, request

from handoffs import case_view, checked_team, create_case, payload
from warehouse import InputError, connect, now, parse_time, timestamp


SNAPSHOT_SQL = """
    INSERT INTO followup_item(query_id,position,parcel_id,day,promised_at,shipped_at,bucket,ship_id,last_id)
    SELECT :id, ROW_NUMBER() OVER (ORDER BY f.promised_at,f.parcel_id)-1, f.parcel_id, f.day,
           f.promised_at,f.shipped_at, CASE WHEN f.promised_at<:reference THEN 'overdue' ELSE 'due_soon' END,
           f.ship_id, (SELECT e.event_id FROM scan_event e WHERE e.parcel_id=f.parcel_id
                       AND e.occurred_at BETWEEN f.shipped_at AND :reference
                       ORDER BY e.occurred_at DESC,e.event_id ASC LIMIT 1)
    FROM parcel_fact f WHERE f.delivered_at IS NULL AND f.shipped_at<=:reference AND f.promised_at<=:horizon
"""
EVENT = "event_id,parcel_id,kind,occurred_at,promised_at,station,batch_id,row_number"
LABELS = {"overdue":"超时未签收", "due_soon":"临期未签收"}


def descriptor(db, query_id):
    row = db.execute("SELECT * FROM followup_query WHERE id=?", (query_id,)).fetchone()
    if not row:
        abort(404)
    counts = {"overdue":0,"due_soon":0}
    counts.update(db.execute("SELECT bucket,COUNT(*) FROM followup_item WHERE query_id=? GROUP BY bucket",
                             (query_id,)).fetchall())
    return {**dict(row), "counts":counts, "total":sum(counts.values())}


def page_number(key, default, lo, hi):
    raw = request.args.get(key,str(default))
    if not re.fullmatch(r"[0-9]{1,10}",raw) or not lo <= int(raw) <= hi:
        raise InputError(f"{key} 需要 {lo} 至 {hi} 的整数。")
    return int(raw)


def saved_evidence(db, item, query, created):
    rows = db.execute(f"SELECT {EVENT} FROM scan_event WHERE event_id IN (?,?) ORDER BY occurred_at,event_id",
                      (item["ship_id"],item["last_id"]))
    evidence = [dict(r) for r in rows]
    title = LABELS[item["bucket"]]
    report = {
        "id":uuid.uuid4().hex,"kind":"followup","day":item["day"],"created_at":created,
        "queue_id":query["id"],"reference_at":query["reference_at"],"generated_at":query["generated_at"],
        "mode":query["mode"],"window_minutes":query["window_minutes"],"bucket":item["bucket"],
        "parcel_id":item["parcel_id"],"promised_at":item["promised_at"],"metrics":None,
        "summary":f"{item['parcel_id']} 在该次队列中属于「{title}」。",
        "findings":[{"code":item["bucket"],"title":title,"count":1,"parcel_ids":[item["parcel_id"]],"evidence":evidence}],
        "trace":[{"tool":"read_followup_item","observation":"读取已固化的队列条目、基准时刻及承诺时间。"},
                 {"tool":"read_scan_evidence","observation":"保存规范发运及截至基准时刻的最后一条已知扫描。"}],
    }
    db.execute("INSERT INTO investigation VALUES (?,?,?,?)",
               (report["id"],report["day"],created,json.dumps(report,ensure_ascii=False)))
    return report["id"]


def register_followups(app, path):
    @app.post("/api/followups")
    def prepare_queue():
        data = payload()
        window = data.get("window_minutes",30)
        if type(window) is not int or not 1 <= window <= 1440:
            raise InputError("临期窗口应为 1 至 1440 分钟。")
        fixed = "reference_at" in data
        if fixed and not isinstance(data["reference_at"],str):
            raise InputError("基准时刻需要提供含时区的 ISO 时间。")
        with connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            created = datetime.now(timezone.utc)
            stamp = timestamp(created)
            ref = parse_time(data["reference_at"],"reference_at")[0] if fixed else stamp
            try:
                horizon = timestamp(datetime.fromisoformat(ref.replace("Z","+00:00")) + timedelta(minutes=window))
            except OverflowError:
                raise InputError("临期窗口超出支持的日期范围。") from None
            query_id = uuid.uuid4().hex
            db.execute("DELETE FROM followup_query WHERE generated_at<?",(timestamp(created-timedelta(days=1)),))
            db.execute("INSERT INTO followup_query VALUES (?,?,?,?,?)",
                       (query_id,stamp,ref,"reference" if fixed else "live",window))
            db.execute(SNAPSHOT_SQL,{"id":query_id,"reference":ref,"horizon":horizon})
            return jsonify(descriptor(db,query_id)),201

    @app.get("/api/followups/<query_id>")
    def queue_page(query_id):
        offset, limit = page_number("offset",0,0,2147483647),page_number("limit",25,1,100)
        with connect(path) as db:
            db.execute("BEGIN")
            meta = descriptor(db,query_id)
            result = db.execute("""
                SELECT f.position,f.parcel_id,f.day,f.promised_at,f.shipped_at,f.bucket,
                       e.event_id,e.kind,e.occurred_at,e.station,e.batch_id,e.row_number
                FROM followup_item f JOIN scan_event e ON f.last_id=e.event_id
                WHERE f.query_id=? AND f.position>=? ORDER BY f.position LIMIT ?
                """,(query_id,offset,limit))
            rows = []
            for row in result:
                item = dict(row)
                scan = {key:item.pop(key) for key in ("event_id","kind","occurred_at","station","batch_id","row_number")}
                rows.append({**item,"last_scan":scan})
            end = offset + len(rows)
            return jsonify(**meta,rows=rows,next_offset=end if end<meta["total"] else None)

    @app.post("/api/followups/<query_id>/handoffs")
    def assign_queue_item(query_id):
        data = payload()
        parcel,team = data.get("parcel_id"),checked_team(data.get("team"))
        if not isinstance(parcel,str):
            raise InputError("需要运单编号。")
        with connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            query = db.execute("SELECT * FROM followup_query WHERE id=?",(query_id,)).fetchone()
            if not query:
                abort(404)
            item = db.execute("SELECT * FROM followup_item WHERE query_id=? AND parcel_id=?",(query_id,parcel)).fetchone()
            if not item:
                raise InputError("该运单不属于本次催办队列。")
            prior = db.execute("SELECT id FROM handoff WHERE parcel_id=?",(parcel,)).fetchone()
            if prior:
                return jsonify(case_view(db,prior[0])),200
            live = db.execute("SELECT ship_id,delivered_at FROM parcel_fact WHERE parcel_id=?",(parcel,)).fetchone()
            if not live or live["delivered_at"] is not None or live["ship_id"] != item["ship_id"]:
                return jsonify(error="签收或发运事实已更新，请刷新催办队列。"),409
            stamp = now()
            source = saved_evidence(db,item,query,stamp)
            return jsonify(create_case(db,parcel,source,LABELS[item["bucket"]],team,stamp)),201
