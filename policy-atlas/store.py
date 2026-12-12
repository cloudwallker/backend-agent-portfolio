"""SQLite corpus, inverted index and immutable run snapshots."""
import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from retrieval import terms, normalize

SEED = [
    ("国内差旅报销办法 · 住宿", [
        "北京出差住宿每人每晚报销上限为650元，按实际发生额报销。",
        "上海出差住宿每人每晚报销上限为600元，按实际发生额报销。",
        "杭州出差住宿每人每晚报销上限为480元，按实际发生额报销。",
    ]),
    ("国内差旅报销办法 · 交通", [
        "乘坐高铁出差可报销二等座车票，升舱差额由个人承担。",
        "市内出租车费用应附行程单和电子发票，并注明出行事由。",
        "国内航班仅报销经济舱票价，超标准须事前取得书面批准。",
    ]),
    ("财务共享中心 · 报销流程", [
        "差旅报销申请应在返程后15个自然日内提交。",
        "电子发票应提交原始电子文件，截图不能作为报销凭证。",
        "差旅预付款应在返程后10个工作日内核销。",
    ]),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
 id INTEGER PRIMARY KEY, title TEXT NOT NULL, digest TEXT NOT NULL UNIQUE, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 valid_from TEXT, valid_to TEXT
);
CREATE TABLE IF NOT EXISTS clauses (
 id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id), ordinal INTEGER NOT NULL, text TEXT NOT NULL,
 UNIQUE(document_id,ordinal)
);
CREATE TABLE IF NOT EXISTS postings (
 term TEXT NOT NULL, clause_id INTEGER NOT NULL REFERENCES clauses(id), PRIMARY KEY(term,clause_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS runs (
 id TEXT PRIMARY KEY, created TEXT NOT NULL, mode TEXT NOT NULL, status TEXT NOT NULL, question TEXT NOT NULL, snapshot TEXT NOT NULL,
 travel_date TEXT, applicant_role TEXT
);
CREATE INDEX IF NOT EXISTS runs_created ON runs(created DESC);
CREATE TABLE IF NOT EXISTS reviews (
 run_id TEXT PRIMARY KEY REFERENCES runs(id),
 state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','resolved')),
 opened_at TEXT NOT NULL,
 reviewer TEXT, decision TEXT CHECK(decision IN ('guidance','request_documents')), note TEXT, resolved_at TEXT,
 CHECK((state='pending' AND reviewer IS NULL AND decision IS NULL AND note IS NULL AND resolved_at IS NULL)
    OR (state='resolved' AND reviewer IS NOT NULL AND decision IS NOT NULL AND note IS NOT NULL AND resolved_at IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS review_queue ON reviews(state,opened_at,run_id);
CREATE TABLE IF NOT EXISTS review_supplements (
 parent_id TEXT NOT NULL REFERENCES reviews(run_id), revision INTEGER NOT NULL CHECK(revision>0),
 run_id TEXT NOT NULL UNIQUE REFERENCES runs(id), created TEXT NOT NULL,
 reviewer TEXT NOT NULL, note TEXT NOT NULL, documents TEXT NOT NULL,
 closes_case INTEGER NOT NULL CHECK(closes_case IN (0,1)), PRIMARY KEY(parent_id,revision)
);
CREATE VIEW IF NOT EXISTS review_cases AS
 SELECT v.run_id,v.opened_at,v.reviewer,v.decision,v.note,v.resolved_at,
        COALESCE(s.revision,0) AS revision,
        CASE WHEN v.decision='request_documents' AND COALESCE(s.closes_case,0)=0
             THEN 'awaiting_documents' ELSE v.state END AS state,
        CASE WHEN s.closes_case=1 THEN s.created WHEN v.decision='guidance' THEN v.resolved_at END AS closed_at
 FROM reviews v LEFT JOIN review_supplements s ON s.parent_id=v.run_id AND s.revision=(
   SELECT MAX(latest.revision) FROM review_supplements latest WHERE latest.parent_id=v.run_id);
CREATE TABLE IF NOT EXISTS stay_checks (
 reference TEXT NOT NULL, revision INTEGER NOT NULL, submission TEXT NOT NULL, snapshot TEXT NOT NULL,
 PRIMARY KEY(reference,revision)
);
CREATE TABLE IF NOT EXISTS stay_handovers (
 reference TEXT NOT NULL, revision INTEGER NOT NULL, snapshot TEXT NOT NULL, csv_bytes BLOB NOT NULL,
 PRIMARY KEY(reference,revision), FOREIGN KEY(reference,revision) REFERENCES stay_checks(reference,revision)
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


@contextmanager
def connect(path):
    db = sqlite3.connect(path, timeout=8)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            yield db
    finally:
        db.close()


def init(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as db:
        # Concurrent conversions of a rollback-journal database can return SQLITE_BUSY
        # before SQLite's normal writer timeout. Retry just this pre-transaction step.
        deadline = time.monotonic() + 8
        while True:
            try:
                db.execute("PRAGMA journal_mode=WAL").fetchone()
                break
            except sqlite3.OperationalError as error:
                if str(error) != "database is locked" or time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
        db.executescript(SCHEMA)
        db.execute("BEGIN IMMEDIATE")
        # Hold the writer lock while discovering and upgrading an existing database.
        for table, fields in (("documents", ("valid_from", "valid_to")), ("runs", ("travel_date", "applicant_role"))):
            existing = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
            for field in fields:
                if field not in existing:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {field} TEXT")
        if not db.execute("SELECT 1 FROM settings WHERE key='seed.v1'").fetchone():
            for title, lines in SEED:
                insert_document(db, title, lines)
            db.execute("INSERT INTO settings VALUES ('seed.v1','1')")


def insert_document(db, title, lines, valid_from=None, valid_to=None):
    identity = [title, lines]
    if valid_from or valid_to:
        identity.extend([valid_from, valid_to])
    digest = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
    cur = db.execute("""INSERT INTO documents(title,digest,valid_from,valid_to) VALUES (?,?,?,?)
                        ON CONFLICT(digest) DO NOTHING""", (title, digest, valid_from, valid_to))
    if cur.rowcount == 0:
        return db.execute("SELECT id FROM documents WHERE digest=?", (digest,)).fetchone()[0], False
    doc_id = cur.lastrowid
    for ordinal, line in enumerate(lines, start=1):
        clause_id = db.execute("INSERT INTO clauses(document_id,ordinal,text) VALUES(?,?,?)", (doc_id, ordinal, line)).lastrowid
        db.executemany("INSERT INTO postings VALUES (?,?)", [(term, clause_id) for term in terms(normalize(line))])
    return doc_id, True


def documents(db, effective_on=None):
    sql = """SELECT d.id,d.title,d.created,d.valid_from,d.valid_to,COUNT(c.id) AS clause_count FROM documents d
             JOIN clauses c ON d.id=c.document_id"""
    params = ()
    if effective_on is not None:
        sql += " WHERE (d.valid_from IS NULL OR d.valid_from<=?) AND (d.valid_to IS NULL OR d.valid_to>=?)"
        params = (effective_on, effective_on)
    sql += " GROUP BY d.id ORDER BY d.id DESC"
    return [dict(row) for row in db.execute(sql, params)]


def document(db, doc_id):
    row = db.execute("SELECT id,title,created,valid_from,valid_to FROM documents WHERE id=?", (doc_id,)).fetchone()
    if row is None:
        return None
    clauses = [dict(r) for r in db.execute("SELECT id,ordinal,text FROM clauses WHERE document_id=? ORDER BY ordinal", (doc_id,))]
    return {**dict(row), "clauses": clauses}


def read_clauses(db, ids):
    if not ids:
        return []
    placeholders = ",".join("?" for _ in ids)
    sql = f"""SELECT c.id,c.document_id,d.title,d.valid_from,d.valid_to,c.ordinal,c.text FROM clauses c
              JOIN documents d ON d.id=c.document_id WHERE c.id IN ({placeholders})"""
    found = {row["id"]: dict(row) for row in db.execute(sql, ids)}
    return [found[i] for i in ids if i in found]


def save_run(db, run):
    db.execute("""INSERT INTO runs(id,created,mode,status,question,snapshot,travel_date,applicant_role)
                  VALUES (?,?,?,?,?,?,?,?)""", (run["id"], run["created"], run["mode"], run["status"],
                  run["question"], json.dumps(run, ensure_ascii=False), run["travel_date"], run.get("applicant_role")))

