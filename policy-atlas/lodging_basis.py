"""Evidence checks for nightly and whole-trip lodging limits."""
import re


NIGHT = (r"(?:每人每晚|每间房?每晚|每间夜|每晚|每夜|单晚|每房晚|每房夜|(?<![第前后仅只满])一晚"
         r"|[/／]\s*(?:(?:人|间)[/／])?(?:晚|间夜|房晚))")
TRIP = (r"(?:(?:每次|每趟|单次|单趟|整次|整趟|整段|整个|全(?:部)?)(?:行程|出差|差旅)"
        r"|按行程|全程|[/／]\s*(?:次行程|趟行程|次出差))")
MARKER = re.compile(r"(?P<night>" + NIGHT + r")|(?P<trip>" + TRIP + r")")
GROUPED = re.compile(r"(?<![\d.,，])\d{1,3}(?:[,，]\d{3})+(?![\d,，])")
MONEY = re.compile(r"\d+(?:\.\d+)?\s*元")
CAP = re.compile(r"(?:上限|限额|封顶|最高(?:报销)?(?:金额|标准)?|不(?:得)?超过|不高于|最多报销|报销标准|住宿标准|限)"
                 r"\s*(?:为|是|按|至|：|:)?\s*(?:人民币|CNY\s*|[¥￥])?\s*" + MONEY.pattern, re.I)
OTHER_CHARGE = re.compile(r"押金|保证金|订金|定金|早餐费|餐补|餐费|停车费|交通费|出租车费|洗衣费|推荐价|参考价|挂牌价")
OTHER_BASIS = re.compile(r"每(?:月|周|年|季度|日历年|工作日|自然日)|按(?:月|周|年|季度)")
UNSAFE = re.compile(r"不(?:按|以)|并非|不是|不适用.{0,4}(?:每晚|每次|每趟)|作为示例|例如|举例"
                    r"|(?:没有|无|不设|取消|废止)(?:住宿费?|报销)?(?:上限|限额)")
LABEL = {"night": "每晚", "trip": "每次行程"}


def ungroup_numbers(text):
    return GROUPED.sub(lambda m: m[0].replace(",", "").replace("，", ""), text)


def denominator(text):
    person = re.search(r"每人每晚|[/／]人[/／]晚", text)
    room = re.search(r"每间房?每晚|每间夜|每房[晚夜]|[/／](?:间夜|房晚|间[/／]晚)", text)
    if person and room:
        return "mixed"
    return "person" if person else ("room" if room else None)


def question_scope(normalized, original):
    if "住宿" not in normalized or "限额" not in normalized:
        return None
    markers = {match.lastgroup for match in MARKER.finditer(normalized)}
    # Keep substantive conditions such as the city and meal allowance in the lexical check.
    topic = re.sub(r"按?(?:" + MARKER.pattern + ")", " ", normalized)
    if "trip" in markers:
        topic = re.sub(r"(?:累计|合计|总计|总)(?=\s*(?:报销)?限额)", " ", topic)
    return {"requested": next(iter(markers)) if len(markers) == 1 else None,
            "denominator": denominator(original), "compound": len(markers) > 1, "topic": topic}


def clause_basis(text):
    text = ungroup_numbers(text)
    kinds = {match.lastgroup for match in MARKER.finditer(text)}
    if (len(kinds) > 1 or len(MONEY.findall(text)) != 1 or re.search(r"\d[,，]\d", text) or UNSAFE.search(text)
            or denominator(text) == "mixed" or (kinds and OTHER_BASIS.search(text))):
        return "mixed"
    # A separate condition, a deposit or a suggested room price cannot establish a reimbursement cap.
    for part in re.split(r"[，,。；;！？!?\n]", text):
        if CAP.search(part) and not OTHER_CHARGE.search(part):
            if not kinds:
                return "unknown"
            if MARKER.search(part):
                return next(iter(kinds))
    return "mixed"


def check_basis(scope, rows):
    requested = scope["requested"]
    clauses = []
    for row in rows:
        basis = clause_basis(row["text"])
        unit = denominator(row["text"]) if basis == "night" else None
        if basis == "mixed" or scope["compound"] or scope["denominator"] == "mixed":
            result = "ambiguous"
        elif basis == "unknown":
            result = "unspecified"
        elif requested and requested != basis:
            result = "different"
        elif scope["denominator"] and not unit:
            result = "unspecified"
        elif scope["denominator"] and unit != scope["denominator"]:
            result = "different"
        else:
            result = "matched"
        clauses.append({**row, "basis": basis, "result": result})
    return {"requested": requested, "clauses": clauses}


def disposition(scope, check, applicable):
    """Return a refusal or clarification before the existing same-scope conflict check."""
    ids = {row["id"] for row in applicable}
    rows = [row for row in check["clauses"] if row["id"] in ids]
    kinds = {row["basis"] for row in rows}
    if scope["compound"] or ({"night", "trip"} <= kinds and not scope["requested"]):
        return "amount_basis", "请说明要核验每晚住宿上限，还是每次行程的住宿总上限。"
    if "mixed" in kinds:
        return None, "条款中的金额与计费口径无法逐项对应，请补充单独列明上限与口径的制度或提交人工复核。"
    if scope["denominator"] == "mixed" or {"person", "room"} <= {denominator(r["text"]) for r in rows}:
        return None, "每人每晚和每间房每晚的金额不能直接比较，请明确是按人还是按房间核验。"
    if not scope["requested"] and "unknown" in kinds and len(kinds) > 1:
        return None, "部分住宿条款没有明确计费口径，无法直接比较，请核对制度或指定要查的口径。"
    if scope["requested"] and not kinds and check["clauses"]:
        return None, f"有效条款无法确认{LABEL[scope['requested']]}的住宿上限，请补充明确此口径的制度。"
    return None, None
