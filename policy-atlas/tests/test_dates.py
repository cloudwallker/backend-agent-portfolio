import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from io import BytesIO

from app import ROOT, create_app
from retrieval import terms, normalize


class DateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "dates.db"
        self.app = create_app(self.db, {"MODEL_PROTOCOL":"tools"})
        self.client = self.app.test_client()
        self.question = "武汉住宿每晚限额是多少？"

    def add(self, start=None, end=None, amount=520):
        return self.client.post("/api/documents", json={"title":"武汉差旅标准", "body":f"武汉酒店住宿每晚限额为{amount}元。",
                                "valid_from":start, "valid_to":end})

    def ask(self, travel_date=None, mode="offline"):
        return self.client.post("/api/runs", json={"question":self.question, "travel_date":travel_date, "mode":mode}).get_json()

    def test_closed_open_and_missing_dates(self):
        self.add(None, "2024-02-29", 380)
        self.add("2024-03-03", "2024-03-05", 520)
        self.add("2024-03-05", None, 640)
        for when, prices in [("2020-01-01",[380]), ("2024-02-29",[380]), ("2024-03-01",[]),
                             ("2024-03-03",[520]), ("2024-03-05",[520,640]), ("2099-01-01",[640])]:
            with self.subTest(when=when):
                result = self.ask(when)
                status = "conflict" if len(prices) > 1 else ("answered" if prices else "insufficient")
                self.assertEqual(result["status"],status)
                self.assertEqual(len(result["citations"]),len(prices))
                texts = [c["text"] for c in result["citations"]]
                self.assertTrue(all(any(str(p) in text for text in texts) for p in prices))
                self.assertEqual(result["travel_date"],when)
                self.assertIn(when,result["answer"])
                self.assertIn(when,result["trace"][0]["observation"])
        missing = self.ask()
        self.assertEqual((missing["status"],missing["citations"]),("insufficient",[]))
        self.assertIn("请补充出差日期",missing["answer"])
        # Unrelated bounded documents do not interfere with the legacy undated path.
        original = self.client.post("/api/runs",json={"question":"北京住宿每晚限额是多少？"}).get_json()
        self.assertEqual(original["status"],"answered")
        self.assertIn("650元",original["answer"])

    def test_invalid_dates_version_identity_and_replay(self):
        for bad in ("2025-02-29", "20240101", False, "2024-01-01T16:00:00", ""):
            self.assertEqual(self.client.post("/api/runs",json={"question":self.question,"travel_date":bad}).status_code,400)
            self.assertEqual(self.add(bad).status_code,400)
            self.assertEqual(self.add(None,bad).status_code,400)
        self.assertEqual(self.add("2025-02-01","2025-01-31").status_code,400)
        first = self.add("2026-02-01","2026-02-01")
        repeat = self.add("2026-02-01","2026-02-01")
        other = self.add("2026-04-01","2026-04-01")
        self.assertEqual([r.status_code for r in (first,repeat,other)], [201,200,201])
        self.assertEqual(first.json["id"], repeat.json["id"])
        self.assertNotEqual(first.json["id"], other.json["id"])
        run = self.ask("2026-02-01")
        self.add("2026-02-01",None,790)
        self.assertEqual(self.ask("2026-02-01")["status"],"conflict")
        c = create_app(self.db).test_client()
        self.assertEqual(c.get("/api/runs/"+run["id"]).json,run)
        self.assertEqual(c.get("/api/runs").json[0]["travel_date"],"2026-02-01")
        self.assertEqual(run["citations"][0]["valid_from"],run["citations"][0]["valid_to"])

    def test_date_filter_precedes_limit_and_model_excerpts(self):
        expired = "\n".join(f"武汉酒店住宿每晚限额为{i}元，历史内部批次。" for i in range(700,801))
        self.client.post("/api/documents",json={"title":"历史批次","body":expired,"valid_to":"2020-12-31"})
        self.add("2026-01-01",None)
        self.app.config.update(MODEL_BASE="http://127.0.0.1:9999/v1", MODEL_NAME="stub", MODEL_KEY="")
        contexts = []
        def respond(req, timeout):
            body = json.loads(req.data)
            ctx = json.loads(body["messages"][-1]["content"])
            contexts.append(ctx)
            name = body["tools"][0]["function"]["name"]
            args = {"query":self.question} if name == "search_policy" else {}
            fn = {"name":name, "arguments":json.dumps(args)}
            return BytesIO(json.dumps({"choices":[{"message":{"tool_calls":[{"function":fn}]}}]}).encode())
        with patch("agent.request.urlopen", side_effect=respond):
            result = self.ask("2026-03-01","model")
        self.assertEqual(result["status"],"answered")
        self.assertEqual(len(result["citations"]),1)
        self.assertEqual(result["citations"][0]["valid_from"],"2026-01-01")
        self.assertTrue(all(ctx["travel_date"]=="2026-03-01" for ctx in contexts))
        self.assertNotIn("历史内部批次",json.dumps(contexts,ensure_ascii=False))
        self.assertTrue(any(e["valid_from"] == "2026-01-01" and "520元" in e["text"]
                            for ctx in contexts for e in ctx["latest_excerpts"]))

    def test_legacy_upgrade_by_concurrent_processes(self):
        legacy = Path(self.tmp.name)/"old.sqlite"
        title, line = "旧文件", "武汉住宿每晚限额为520元。"
        digest = hashlib.sha256(json.dumps([title,[line]],ensure_ascii=False).encode()).hexdigest()
        snapshot = {"id":"old","question":self.question,"status":"answered","answer":line,
                    "citations":[{"id":43,"document_id":42,"title":title,"ordinal":1,"text":line}],
                    "mode":"offline","created":"2025-02-01","trace":[],"elapsed_ms":0}
        db = sqlite3.connect(legacy)
        try:
            db.executescript("""
                CREATE TABLE documents(id INTEGER PRIMARY KEY,title TEXT NOT NULL,digest TEXT NOT NULL UNIQUE,created TEXT DEFAULT CURRENT_TIMESTAMP);
                CREATE TABLE clauses(id INTEGER PRIMARY KEY,document_id INTEGER NOT NULL,ordinal INTEGER NOT NULL,text TEXT NOT NULL,UNIQUE(document_id,ordinal));
                CREATE TABLE postings(term TEXT,clause_id INTEGER,PRIMARY KEY(term,clause_id)) WITHOUT ROWID;
                CREATE TABLE runs(id TEXT PRIMARY KEY,created TEXT,mode TEXT,status TEXT,question TEXT,snapshot TEXT);
                CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT);
                INSERT INTO settings VALUES('seed.v1','1');
            """)
            db.execute("INSERT INTO documents(id,title,digest) VALUES (42,?,?)",(title,digest))
            db.execute("INSERT INTO clauses VALUES(43,42,1,?)",(line,))
            db.executemany("INSERT INTO postings VALUES(?,43)",[(t,) for t in terms(normalize(line))])
            db.execute("INSERT INTO runs VALUES ('old','2025-02-01','offline','answered',?,?)",(self.question,json.dumps(snapshot)))
            db.commit()
        finally:
            db.close()
        def launch(_):
            process = subprocess.run([sys.executable,"-X","utf8","-c","import sys,store;store.init(sys.argv[1])", str(legacy)],
                                     cwd=ROOT,capture_output=True,encoding="utf-8",timeout=30)
            self.assertEqual(process.returncode,0,process.stderr)
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(launch,range(4)))
        c = create_app(legacy).test_client()
        self.assertEqual(c.get("/api/runs/old").json,snapshot)
        self.assertIsNone(c.get("/api/runs").json[0]["travel_date"])
        self.assertEqual(c.post("/api/documents",json={"title":title,"body":line}).json["id"],42)
        run = c.post("/api/runs",json={"question":self.question,"travel_date":"2026-03-01"}).json
        self.assertEqual(run["status"],"answered")
        self.assertEqual(run["citations"][0]["id"],43)
        self.assertIsNone(run["citations"][0]["valid_to"])

