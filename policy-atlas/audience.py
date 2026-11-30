"""Recognize explicit personnel conditions in a single Chinese policy clause."""
import re


# These are role labels, not an organizational hierarchy. Staff may use aliases
# for the same label, but a project lead is not assumed to be a department head.
ALIASES = {
    "实习生": "实习生", "实习人员": "实习生", "实习员工": "实习生",
    "项目负责人": "项目负责人", "部门经理": "部门经理", "部门负责人": "部门负责人",
    "正式员工": "正式员工", "正式职工": "正式员工",
    "普通员工": "普通员工", "一般员工": "普通员工",
    "外包人员": "外包人员", "外包员工": "外包人员",
    "派遣员工": "派遣员工", "劳务派遣人员": "派遣员工",
    "试用期员工": "试用期员工", "兼职员工": "兼职员工",
    "全体员工": "*", "所有员工": "*", "全员": "*",
}
ROLE = "(?:" + "|".join(sorted(ALIASES, key=len, reverse=True)) + ")"
JOIN = r"\s*(?:以及|和|及|与|或|、|/)\s*"
GROUP = ROLE + "(?:" + JOIN + ROLE + ")*"
ROLE_WORD = re.compile(ROLE)

# A marker scopes only the named group inside this punctuation-delimited phrase.
PREFIX = re.compile(
    r"(?P<marker>不适用于|不面向|不包括|不包含|不含|排除|仅适用于|只适用于|适用于|"
    r"适用(?:对象|人群|人员)(?:为|是|[：:])|仅限于?|只限于?|仅面向|仅对)"
    r"\s*(?P<target>[^，,。；;！？!?（）()\n]+)"
)
NEGATIVE_PREFIX = {"不适用于", "不面向", "不包括", "不包含", "不含", "排除"}
TARGET = re.compile("(" + GROUP + r")(?:适用|执行|使用|报销|申领|有效|开放|享受本标准)?\s*$")
SUFFIX = re.compile("(" + GROUP + r")\s*(除外|不适用|不在适用范围内|专用|适用)")
EXCEPT = re.compile(r"除\s*(" + GROUP + r")\s*(?:以外|之外|外)")
ONLY_SUBJECT = re.compile(r"(?:仅|只有|仅有)\s*(" + GROUP + r")\s*(?:可|能|享受|适用)")
SUBJECT = re.compile(r"(?:^|[，,。；;])\s*(" + GROUP + r")(?:的|在.{2,6}?出差)?(?=住宿|出差|每晚|报销限额)")
UNHANDLED_SCOPE = re.compile(r"除外|除[^，,。；;\n]{1,40}?(?:以外|之外|外)|不适用|不在适用范围内|专用|"
                             r"(?:仅|只有)(?=[^，,。；;\n]{1,20}(?:员工|人员|负责人|顾问|专家|经理|实习生)(?:可|能|享受|适用))")
CONTINUED_LIST = re.compile(r"(?:、|以及|或|及|和|与|/)\s*$")
QUESTION_ROLE = re.compile(
    r"(?:我(?:的身份)?是|作为|身为|身份为|身份是)?\s*" + GROUP + r"(?:的身份|身份)?"
)
UNKNOWN_QUESTION = re.compile(
    r"(?:作为|身为|我的身份是|我是|身份为|身份是)([\u3400-\u9fff]{2,14}?)(?=[，,。？?]|出差|住宿|报销|$)"
)
NEGATED_ROLE = re.compile(r"(?:并非|不是|不属于|并非属于|非)\s*" + ROLE)
QUANTITIES = re.compile(r"\d+(?:\.\d+)?\s*(?:元|(?:个)?工作日|(?:个)?自然日|天)")


def labels(text):
    return sorted({ALIASES[match.group()] for match in ROLE_WORD.finditer(text)})


def identity(question, supplied):
    mentioned = labels(question)
    explicit = ALIASES.get(supplied) if supplied else None
    unknown_phrase = UNKNOWN_QUESTION.search(question)
    unknown = bool((supplied and explicit is None) or (
        unknown_phrase and unknown_phrase[1] not in ALIASES
    ))
    named = set(mentioned)
    if explicit:
        named.add(explicit)
    cleaned = QUESTION_ROLE.sub(" ", NEGATED_ROLE.sub(" ", question))
    if unknown_phrase:
        cleaned = cleaned.replace(unknown_phrase[0], " ")
    # Ignore the grammatical connector left between alternative identities.
    cleaned = re.sub(r"\s+(?:还是|或者|和|或|与|及)\s+", " ", cleaned)
    if unknown:
        return None, "unknown", cleaned
    if len(named) > 1 or ("*" in named) or NEGATED_ROLE.search(question):
        return None, "ambiguous", cleaned
    role = next(iter(named), None)
    source = "field" if supplied else ("question" if role else "missing")
    return role, source, cleaned


def clause_scope(text):
    include, exclude = set(), set()
    uncertain = False
    covered = []
    for match in PREFIX.finditer(text):
        target = TARGET.fullmatch(match["target"].strip())
        if target is None:
            # A geographic scope by itself does not introduce an employee role.
            if not re.fullmatch(r"[\u3400-\u9fff]{2,8}(?:地区|城市|分公司)", match["target"]):
                uncertain = True
            continue
        group = exclude if match["marker"] in NEGATIVE_PREFIX else include
        group.update(labels(target[1]))
        covered.append(match.span())
    for match in SUFFIX.finditer(text):
        if CONTINUED_LIST.search(text[:match.start()]):
            # Only the tail of a longer list matched. An earlier role is unknown.
            uncertain = True
        group = include if match[2] in {"专用", "适用"} else exclude
        group.update(labels(match[1]))
        covered.append(match.span())
    for pattern, group in ((EXCEPT, exclude), (ONLY_SUBJECT, include), (SUBJECT, include)):
        for match in pattern.finditer(text):
            group.update(labels(match[1]))
            covered.append(match.span())
    # Check each marker. One known exclusion does not validate a different,
    # unknown exclusion in the same clause.
    for marker in UNHANDLED_SCOPE.finditer(text):
        if not any(start <= marker.start() and marker.end() <= end for start, end in covered):
            uncertain = True
    # Multiple distinct rates in one clause can attach to separate roles.
    # Whole-clause citation cannot safely assign those rates individually.
    if (include or exclude) and len(set(QUANTITIES.findall(text))) > 1:
        uncertain = True
    if "*" in include:
        include.clear()
    return sorted(include), sorted(exclude), uncertain


def assess(rows, role, source):
    check = {"role": role, "source": source, "clauses": []}
    applicable, undecided = [], []
    for row in rows:
        include, exclude, uncertain = clause_scope(row["text"])
        if not (include or exclude or uncertain):
            applicable.append(row)
            continue
        if uncertain:
            outcome = "unresolved"
        elif role is None:
            outcome = "needs_role"
        elif role in exclude or "*" in exclude:
            outcome = "excluded"
        elif include and role not in include:
            outcome = "outside_scope"
        else:
            outcome = "applicable"
        check["clauses"].append({**row, "include": include, "exclude": exclude, "result": outcome})
        if outcome == "applicable":
            applicable.append(row)
        elif outcome in ("unresolved", "needs_role"):
            undecided.append(row)
    return applicable, undecided, check
