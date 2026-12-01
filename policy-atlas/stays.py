"""Stored, per-night reviews of a single traveller's CNY lodging bill."""
import json
import re
from datetime import date, datetime, timezone
from decimal import Decimal

from flask import abort, jsonify
from agent import evaluate_agent, run_agent
from audience import ROLE, JOIN
from lodging_basis import ungroup_numbers
from store import connect


REFERENCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
CITY = re.compile(r"[\u3400-\u9fff]{2,16}")
MAX_NIGHTS = 31


def bill(data):
    if data.get("currency", "CNY") != "CNY" or data.get("shared", False) is not False:
        abort(400, "外币和多人分摊账单须人工核定。")
    role = data.get("role", "")
    if not isinstance(role, str) or len(role) > 40 or any(ord(ch) < 32 for ch in role):
        abort(400, "人员身份须为 40 字以内的单行文本。")
    rows = data.get("nights")
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_NIGHTS:
        abort(400, "每张账单须含 1 至 31 个入住夜。")
    nights = []
    dates = set()
    for row in rows:
        if not isinstance(row, dict):
            abort(400, "逐晚记录格式有误。")
        day, city, cents = (row.get(k) for k in ("date", "city", "cents"))
        if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            abort(400, "请填写有效入住日期。")
        try:
            date.fromisoformat(day)
        except ValueError:
            abort(400, "入住日期无效。")
        if day in dates:
            abort(400, "同一人的同一入住夜只能申报一次。")
        dates.add(day)
        if not isinstance(city, str) or not CITY.fullmatch(city.strip()):
            abort(400, "城市须为 2 至 16 个汉字。")
        if type(cents) is not int or not 0 <= cents <= 100000000:
            abort(400, "每晚实付金额须为 0 至 100 万元间的整数分。")
        nights.append({"date": day, "city": city.strip(), "cents": cents})
    return {"role": role.strip(), "nights": sorted(nights, key=lambda n: n["date"])}


def simple_cap(text, city):
    """Only compute money from a direct nightly cap; conditional prose is reviewed."""
    text = ungroup_numbers(text)
    city_name = city[:-1] if len(city) > 2 and city.endswith("市") else city
    grammar = (re.escape(city_name) + r"(?:市)?(?:出差)?(?:酒店住宿|住宿费?|酒店)"
               r"(?:每人每晚|每晚|每夜)(?:可)?(?:报销)?"
               r"(?:上限|限额|最高标准|不超过|不高于)(?:为|是)?(?:人民币)?"
               r"([0-9]{1,8}(?:\.[0-9]{1,2})?)\s*元")
    parts = [p.strip() for p in re.split(r"[，,。；;]", text) if p.strip()]
    match = re.fullmatch(grammar, parts[0]) if parts else None
    # The agent has assessed recognised personnel restrictions before this point.
    # Do not turn a seasonal, event or approval-dependent clause into money.
    group = ROLE + "(?:" + JOIN + ROLE + ")*"
    qualifiers = re.compile(r"(?:按实际发生额报销|按实际金额报销|据实报销|(?:仅适用于|只适用于|适用于|不适用于)" +
                            group + "|" + group + r"除外)")
    if not match or not all(qualifiers.fullmatch(part) for part in parts[1:]):
        return None
    return int(Decimal(match[1]) * 100)


def check_night(app, db, city, day, paid, role, *, record):
    planner = run_agent if record else evaluate_agent
    run = planner(app.config["DB"], app.config, city + "出差住宿每晚限额是多少？",
                  "offline", day, role or None, transaction=db)
    caps = {simple_cap(c["text"], city) for c in run["citations"]} if run["status"] == "answered" else set()
    cap = next(iter(caps)) if len(caps) == 1 and None not in caps else None
    reason = (run["answer"] if run["status"] != "answered" else
              "条款需要人工核定适用条件或计费方式。") if cap is None else ""
    result = {"cap_cents":cap, "excess_cents":max(0, paid-cap) if cap is not None else None,
              "reason":reason, "citations":run["citations"]}
    if record:
        result["run_id"] = run["id"]
    else:
        result["status"] = "insufficient" if run["status"] == "answered" and cap is None else run["status"]
        result["eligible_cents"] = min(paid,cap) if cap is not None else None
    return result


def calculate(app, db, reference, revision, form):
    rows = []
    for night in form["nights"]:
        rows.append({**night, **check_night(app, db, night["city"], night["date"], night["cents"], form["role"], record=True)})
    return {"reference": reference, "revision": revision, "role": form["role"], "nights": rows,
            "created": datetime.now(timezone.utc).isoformat(),
            "paid_cents": sum(n["cents"] for n in rows),
            "known_excess_cents": sum(n["excess_cents"] for n in rows if n["excess_cents"] is not None),
            "pending_nights": sum(n["cap_cents"] is None for n in rows)}


def register_stays(app, payload):
    @app.get("/stays")
    def stays_page():
        return app.send_static_file("stays.html")

    @app.post("/api/stays")
    def create_stay():
        data = payload()
        reference = data.get("reference")
        if not isinstance(reference, str) or not REFERENCE.fullmatch(reference):
            abort(400, "账单号须为 1 至 64 位字母、数字、短横线或下划线。")
        form = bill(data)
        submission = json.dumps(form, ensure_ascii=False)
        with connect(app.config["DB"]) as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM stay_checks WHERE reference=? AND revision=1", (reference,)).fetchone()
            if old:
                if old["submission"] != submission:
                    abort(409, "同一账单号已提交不同明细。")
                return jsonify(json.loads(old["snapshot"])), 200
            result = calculate(app, db, reference, 1, form)
            db.execute("INSERT INTO stay_checks VALUES (?,?,?,?)",
                       (reference, 1, submission, json.dumps(result, ensure_ascii=False)))
        return jsonify(result), 201

    @app.get("/api/stays/<reference>")
    def read_stay(reference):
        with connect(app.config["DB"]) as db:
            row = db.execute("SELECT snapshot FROM stay_checks WHERE reference=? ORDER BY revision DESC LIMIT 1",
                             (reference,)).fetchone()
        return jsonify(json.loads(row["snapshot"])) if row else abort(404, "未找到这张住宿账单。")

