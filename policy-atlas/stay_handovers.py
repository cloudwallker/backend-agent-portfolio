"""Immutable, version-specific finance handovers for fully checked lodging bills."""
import csv
import io
import json
import re
import unicodedata
from datetime import datetime, timezone

from flask import Response, abort, jsonify

from stays import REFERENCE
from stay_preview import compare_handover
from store import connect


PATH = "/api/stays/<reference>/versions/<int:revision>/handover"


def cell(value):
    # Spreadsheet applications may execute formula-like text even in quoted CSV.
    original = str(value)
    prefix = re.match(r"^[\s\ufeff\u200b]*", original).group()
    value = " ".join(original.splitlines()).replace("\t", " ")
    formula = original[len(prefix):].startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠"))
    return "'" + value if formula or any(c in prefix for c in "\r\n\t") else value


def yuan(cents):
    whole, fraction = divmod(abs(cents), 100)
    return ("-" if cents < 0 else "") + f"{whole}.{fraction:02d}"


def render_csv(handover):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["类型","账单号","版本","替代交接版本","交接人","交接时间（UTC）","出差人员身份",
                     "入住日期","城市","实付（元）","每晚上限（元）","政策内可报（元）","超额（元）","核证运行","制度依据",
                     "交接类型","上次交接可报（元）","本次可报变动（元）"])
    common = [handover["reference"],handover["revision"],handover["replaces_revision"] or "",
              handover["reviewer"],handover["created"],handover["role"]]
    for night in handover["nights"]:
        citations = " | ".join(f"{c['title']} §{c['ordinal']}（制度 #{c['document_id']}） {c['text']}"
                               for c in night["citations"])
        fields = ["逐晚",*common,night["date"],night["city"],yuan(night["paid_cents"]),yuan(night["cap_cents"]),
                  yuan(night["eligible_cents"]),yuan(night["excess_cents"]),night["run_id"],citations]
        writer.writerow([cell(v) for v in fields] + ["","",""])
    writer.writerow([cell(v) for v in ["合计",*common,"","",yuan(handover["paid_cents"]),"",
                                       yuan(handover["eligible_cents"]),yuan(handover["excess_cents"]),"",""]] +
                    ["首次" if handover["replaces_revision"] is None else "更正",
                     "" if handover["previous_eligible_cents"] is None else yuan(handover["previous_eligible_cents"]),
                     yuan(handover["delta_eligible_cents"])])
    return output.getvalue().encode("utf-8-sig")


def finance_summary(bill, reviewer, previous):
    nights = []
    for n in bill["nights"]:
        if n["cap_cents"] is None or n["excess_cents"] is None or not n["citations"]:
            abort(409, "此版仍有入住夜待核实，请补齐依据并保存复核新版。")
        nights.append({"date": n["date"], "city": n["city"], "paid_cents": n["cents"], "cap_cents": n["cap_cents"],
                       "eligible_cents": n["cents"] - n["excess_cents"], "excess_cents": n["excess_cents"],
                       "run_id": n["run_id"], "citations": n["citations"]})
    totals = {k:sum(n[k] for n in nights) for k in ("paid_cents","eligible_cents","excess_cents")}
    return {"reference": bill["reference"], "revision": bill["revision"], "role": bill["role"], "reviewer": reviewer,
            "created": datetime.now(timezone.utc).isoformat(timespec="microseconds"), "currency":"CNY",
            "handover_kind": "replacement" if previous else "initial",
            "replaces_revision": previous["revision"] if previous else None,
            "previous_eligible_cents": previous["eligible_cents"] if previous else None,
            "delta_eligible_cents": totals["eligible_cents"] - (previous["eligible_cents"] if previous else 0),
            "nights": nights, **totals}


def register_handovers(app, payload, field):
    def key(reference, revision):
        if not REFERENCE.fullmatch(reference) or not 1 <= revision <= 2**63 - 1:
            abort(404, "未找到指定账单版本。")
        return reference, revision

    @app.post(PATH)
    def hand_over(reference, revision):
        params = key(reference, revision)
        data = payload()
        if set(data) != {"reviewer"}:
            abort(400, "交接仅需填写交接人，金额由指定版本逐晚核算。")
        reviewer = field(data, "reviewer", 64)
        if any(unicodedata.category(c) in {"Cc","Cs","Zl","Zp"} for c in reviewer):
            abort(400, "交接人须为单行文本。")
        with connect(app.config["DB"]) as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT snapshot FROM stay_handovers WHERE reference=? AND revision=?",params).fetchone()
            if previous:
                saved = json.loads(previous[0])
                if saved["reviewer"] != reviewer:
                    abort(409, "该版本已交接，请查阅原交接记录。")
                return jsonify(saved), 200
            record = db.execute("SELECT snapshot FROM stay_checks WHERE reference=? AND revision=?",params).fetchone()
            if not record:
                abort(404, "未找到指定账单版本。")
            latest = db.execute("SELECT MAX(revision) FROM stay_checks WHERE reference=?", (reference,)).fetchone()[0]
            if revision != latest:
                abort(409, "账单已有新版，请核对最新版后交接。")
            prior = db.execute("SELECT snapshot FROM stay_handovers WHERE reference=? ORDER BY revision DESC LIMIT 1",
                               (reference,)).fetchone()
            summary = finance_summary(json.loads(record[0]), reviewer, json.loads(prior[0]) if prior else None)
            db.execute("INSERT INTO stay_handovers(reference,revision,snapshot,csv_bytes) VALUES (?,?,?,?)",
                       (*params,json.dumps(summary,ensure_ascii=False),render_csv(summary)))
        return jsonify(summary), 201

    @app.get(PATH)
    def handover_detail(reference, revision):
        params = key(reference, revision)
        with connect(app.config["DB"]) as db:
            row = db.execute("SELECT snapshot FROM stay_handovers WHERE reference=? AND revision=?",params).fetchone()
        return jsonify(json.loads(row[0])) if row else abort(404, "此版本尚无交接记录。")

    @app.get(PATH + ".csv")
    def handover_csv(reference, revision):
        params = key(reference, revision)
        with connect(app.config["DB"]) as db:
            row = db.execute("SELECT csv_bytes FROM stay_handovers WHERE reference=? AND revision=?",params).fetchone()
        if not row:
            abort(404, "此版本尚无交接记录。")
        return Response(row[0],mimetype="text/csv",
                        headers={"Content-Disposition":f'attachment; filename="stay-{reference}-v{revision}.csv"'})

    @app.get(PATH + "/preview")
    def preview_handover(reference, revision):
        params = key(reference, revision)
        with connect(app.config["DB"]) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            row = db.execute("SELECT snapshot FROM stay_handovers WHERE reference=? AND revision=?", params).fetchone()
            if not row:
                abort(404, "此版本尚无财务交接记录可试算。")
            result = compare_handover(app, db, json.loads(row[0]))
        response = jsonify(result)
        response.cache_control.no_store = True
        return response
