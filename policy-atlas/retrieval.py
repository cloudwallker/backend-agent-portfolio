"""Chinese lexical retrieval and conservative single-question evidence checks."""
import re
from collections import defaultdict

from audience import assess, identity

# Common question forms are normalized to the same concepts as the policy clauses.
ALIASES = [
    (r"(?:入住|住在|住)?(?:酒店住宿|酒店|宾馆)|住宿费", "住宿"), (r"高铁票|动车|高铁列车", "高铁"),
    (r"出租车费|打车|网约车", "出租车"), (r"飞机|机票", "航班"),
    (r"垫付款|借款|预支款", "预付款"), (r"报账", "报销"),
    (r"多少钱|多少元|多少块|费用标准|最高标准|标准是多少|额度|限额|上限|封顶", "限额"),
    (r"多久|几天|多少天|多少个工作日|多少个自然日|多长时间|截止时间|期限|时限|何时|什么时候", "期限"),
    (r"一晚|每人每晚|每间夜", "每晚"), (r"经济舱位|舱位|舱等", "舱"),
    (r"座位等级|座席|席别|什么座|哪个座|座位|座别", "座"),
    (r"材料|凭据|附件|凭证|哪些票据|发票要求", "凭证"),
]
# Ignore grammatical scaffolding only. Unknown substantive words remain mandatory.
FILLER = re.compile(r"请问|帮我查一下|查一下|我想知道|如果|请告诉我|可不可以|可以|可否|能否|能不能|允许|是否|需要|哪些|什么|多少|是多少|大约|标准|具体|一下|公司|员工|国内|差旅|出差|费用|每晚|报销|办理|申请|应该|应当|怎样|怎么|如何|能|的|吗|呢|了|要|是|为|在|有|可|到|去|及|和|与|每人|我|请|后|内")
TOPICS = ("住宿", "高铁", "出租车", "航班", "电子发票", "预付款", "限额", "期限", "凭证", "核销", "提交", "座", "舱", "返程")
TOKEN_PATTERN = re.compile("(" + "|".join(TOPICS) + ")")
CLAIM = re.compile(r"(\d+(?:\.\d+)?)\s*(元|个工作日|个自然日|工作日|自然日|天)")
FULLWIDTH = str.maketrans("０１２３４５６７８９", "0123456789")


def normalize(text):
    text = text.lower().translate(FULLWIDTH)
    for pattern, replacement in ALIASES:
        text = re.sub(pattern, replacement, text)
    text = re.sub(r"(?<=[\u4e00-\u9fa5])市(?=(?:出差)?住宿)", "", text)
    return text


def terms(text):
    result = set()
    for span in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", text):
        result.add(span if len(span) < 3 or span.isascii() else span[:2])
        result.update(span[i:i+2] for i in range(len(span)-1))
    return result


def search(db, query, limit=24, travel_date=None):
    keys = sorted(terms(normalize(query)))
    if not keys:
        return []
    marks = ",".join("?" for _ in keys)
    # SQL aggregates over indexed postings, including documents added mid-session.
    sql = f"""SELECT p.clause_id, COUNT(*) AS overlap FROM postings p
              JOIN clauses c ON c.id=p.clause_id JOIN documents d ON d.id=c.document_id
              WHERE p.term IN ({marks})
              AND (? IS NULL OR ((d.valid_from IS NULL OR d.valid_from <= ?)
                                 AND (d.valid_to IS NULL OR d.valid_to >= ?)))
              GROUP BY clause_id ORDER BY overlap DESC,clause_id LIMIT ?"""
    return [r[0] for r in db.execute(sql, keys + [travel_date, travel_date, travel_date, limit])]


def supports(question, clause):
    q = normalize(question)
    source = normalize(clause)
    if any(x in q for x in ("为什么", "为何", "是否不", "不允许", "不需要", "不用")):
        return False
    required = []
    # Numeric and Han spans remain separate, preserving unknown city names / qualifications.
    for span in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+", FILLER.sub(" ", q)):
        required.extend(filter(None, TOKEN_PATTERN.split(span)))
    if not required:
        return False
    if not any(topic in q for topic in TOPICS) and not any(word in q for word in ("报销", "差旅", "出差")):
        return False
    anchor = [part for part in required if part not in {"限额", "期限", "凭证", "提交", "返程", "座", "舱"}]
    if not anchor and not ("报销" in q and "期限" in q and ("申请" in q or "提交" in q or "返程" in q)):
        return False
    for part in required:
        if part == "限额":
            if not (re.search(r"\d+(?:\.\d+)?\s*元", source) and any(x in source for x in ("限额", "限", "不超过", "不高于", "最高", "标准"))):
                return False
        elif part == "期限":
            if not re.search(r"\d+\s*(?:个)?(?:工作日|自然日|天)", source):
                return False
        elif part == "凭证":
            if not any(x in source for x in ("凭证", "行程单", "发票", "票据", "文件")):
                return False
        elif part not in source:
            return False
    return True


def same_amount_or_duration(question, applicable, undecided):
    """A universal clause can already settle a simple quantitative question."""
    q = normalize(question)
    if not applicable or not any(term in q for term in ("限额", "期限")):
        return False
    if any(re.search("不得报销|不予报销|禁止报销|不能报销|不可报销", row["text"])
           for row in applicable + undecided):
        return False
    values = [CLAIM.findall(row["text"]) for row in applicable + undecided]
    return all(len(row) == 1 and row == values[0] for row in values)


def verify(question, rows, travel_date=None, applicant_role=None):
    role, source, business_question = identity(question, applicant_role)
    relevant = [row for row in rows if supports(business_question, row["text"])]
    applicable, undecided, check = assess(relevant, role, source)
    clarification = None
    if not travel_date and any(row.get("valid_from") or row.get("valid_to") for row in applicable + undecided):
        verdict = ("insufficient", [], "相关制度设有有效期，请补充出差日期以确定应当采用的版本。")
    elif undecided and (any(row["result"] == "unresolved" for row in check["clauses"])
                        or not same_amount_or_duration(question, applicable, undecided)):
        if any(row["result"] == "unresolved" for row in check["clauses"]):
            verdict = ("insufficient", [], "原文的人员限定无法唯一判定，请核实适用人群或提交人工复核。")
        else:
            clarification = "applicant_role"
            hints = {"missing": "相关条款按人员身份限定。", "ambiguous": "当前信息包含不同身份。",
                     "unknown": "当前身份无法对应到制度中的适用人群。"}
            verdict = ("insufficient", [], hints.get(check["source"], "") + "请补充或确认本次出差人员身份后重新核验。")
    elif check["clauses"] and not applicable:
        verdict = ("insufficient", [], "现有条款未给出适用于该身份的标准。请补充适用制度或提交人工复核。")
    else:
        verdict = compare_evidence(business_question, applicable, travel_date)
    return verdict, check, clarification


def compare(question, rows, travel_date=None):
    return verify(question, rows, travel_date)[0]


def compare_evidence(question, evidence, travel_date):
    if not evidence:
        if travel_date:
            return "insufficient", [], f"{travel_date} 没有找到既在有效期内、又满足问题条件的条款。请核对日期或补充制度。"
        return "insufficient", [], "现有条款无法同时支持问题中的条件。请补充相关制度，或把问题限定到一项费用或流程。"
    # Without a location, a geographic accommodation schedule is ambiguous.
    if "住宿" in normalize(question) and len(evidence) > 1:
        cities = {c for r in evidence for c in re.findall(r"([\u4e00-\u9fa5]{2,4}?)(?=出差住宿|酒店住宿|住宿每)", r["text"])}
        if len(cities) > 1 and not any(c in question for c in cities):
            return "insufficient", [], "不同城市适用不同住宿条款，请在问题中指定城市。"
    values = defaultdict(set)
    for row in evidence:
        for number, unit in CLAIM.findall(row["text"]):
            category = "amount" if unit == "元" else "duration"
            values[category].add((float(number), unit.removeprefix("个")))
    negative = re.compile("不得报销|不予报销|禁止报销|不能报销|不可报销")
    positive = re.compile("允许报销|可以报销|可报销|予以报销")
    opposite = any(negative.search(r["text"]) for r in evidence) and any(
        positive.search(negative.sub("", r["text"])) for r in evidence)
    if len(evidence) > 1 and (any(len(v) > 1 for v in values.values()) or opposite):
        context = f"{travel_date} 有效的条款存在差异。" if travel_date else ""
        return "conflict", evidence, context + "检索到多条相关表述，需核对适用范围或版本。请对照下方原文后由财务确认。"
    lead = f"按 {travel_date} 有效的制度原文：" if travel_date else "按检索到的制度原文："
    return "answered", evidence, lead + "\n".join(r["text"] for r in evidence)

