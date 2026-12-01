import json
from io import BytesIO
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import urlopen
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app import create_app
from evaluate import evaluate


class AppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name)/"test.sqlite"
        self.app = create_app(self.db, {"MODEL_NAME":"","MODEL_BASE":"","MODEL_KEY":"","MODEL_PROTOCOL":"tools"})
        self.client = self.app.test_client()

    def doc(self, title, body):
        return self.client.post("/api/documents", json=dict(title=title,body=body))

    def ask(self, question, mode="offline"):
        return self.client.post("/api/runs", json=dict(question=question,mode=mode))

    def test_policy_catalog_filters_inclusive_effective_dates(self):
        periods = [('永远有效', None, None), ('十二月', '2026-12-01', '2026-12-31'),
                   ('旧制度', None, '2026-11-30'), ('新制度', '2027-01-01', None)]
        ids = []
        for title, start, end in periods:
            response = self.client.post('/api/documents', json=dict(title=title, body='合成住宿规则',
                                        valid_from=start, valid_to=end))
            self.assertEqual(response.status_code, 201)
            ids.append(response.get_json()['id'])
        for day in ('2026-12-01', '2026-12-31'):
            response = self.client.get('/api/documents', query_string={'effective_on': day})
            found = {doc['id'] for doc in response.get_json()}
            self.assertTrue(set(ids[:2]) <= found)
            self.assertFalse(set(ids[2:]) & found)
        all_ids = {doc['id'] for doc in self.client.get('/api/documents').get_json()}
        self.assertTrue(set(ids) <= all_ids)
        self.assertEqual(self.client.get('/api/documents?effective_on=2026-02-30').status_code, 400)

    def test_eval(self):
        report = evaluate()
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["date_cases"]["errors"], [])

    def test_document_identity_and_race(self):
        data = dict(title="苏州分部",body="苏州出差住宿限额450元。\n出租车费凭行程单报销。")
        def insert(_):
            with self.app.test_client() as c:
                r = c.post("/api/documents", json=data)
                return r.status_code, r.get_json()["id"]
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(insert, range(10)))
        self.assertEqual(sum(code == 201 for code, _ in results), 1)
        self.assertEqual(len(set(i for _, i in results)), 1)
        detail = self.client.get(f"/api/documents/{results[0][1]}").get_json()
        self.assertEqual([r["ordinal"] for r in detail["clauses"]], [1,2])

    def test_conflict_and_snapshot_after_restart(self):
        self.doc("华中差旅细则", "武汉酒店住宿每晚限额为450元。")
        q = "在武汉住酒店，每晚限额是多少？"
        first = self.ask(q).get_json()
        self.assertEqual(first["status"], "answered")
        self.doc("分部补充规定", "武汉出差住宿每晚限额为520元。")
        second = self.ask(q).get_json()
        self.assertEqual(second["status"], "conflict")
        self.assertEqual(len(second["citations"]), 2)
        self.assertEqual(second["trace"][-1]["tool"], "finish")
        reloaded = create_app(self.db).test_client()
        self.assertEqual(reloaded.get("/api/runs/"+first["id"]).get_json(),first)

    def test_incompatible_permission_clauses(self):
        self.doc("餐费甲", "出差早餐可以报销。")
        self.doc("餐费乙", "出差早餐不得报销。")
        self.assertEqual(self.ask("出差早餐可以报销吗？").get_json()["status"],"conflict")

    def test_overflow_abstains(self):
        self.doc("批量条款", "\n".join(f"苏州住宿每晚限额为{i}元。" for i in range(100,200)))
        res = self.ask("苏州住宿每晚限额是多少？").get_json()
        self.assertEqual((res["status"],res["citations"]),("insufficient",[]))
        self.assertIn("上限",res["answer"])

    def test_validation_and_local_origin(self):
        for key, value in (("MODEL_TIMEOUT", 0), ("MODEL_TIMEOUT", 301), ("MODEL_TIMEOUT", "1.5"),
                           ("MODEL_MAX_TOKENS", 1025), ("MODEL_NO_THINK", "maybe"), ("MODEL_PROTOCOL", "other")):
            with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, "POLICY_"+key):
                create_app(self.db, {key:value})
        for body in ([], {"question":42}, {"question":" "}, {"question":"q","mode":[]}, {"question":"x"*241}):
            self.assertEqual(self.client.post("/api/runs",json=body).status_code,400)
        self.assertEqual(self.doc("A","x"*1201).status_code,400)
        self.assertEqual(self.ask("住宿限额", "model").status_code,400)
        self.assertEqual(self.client.post("/api/documents",json=dict(title="a",body="b"),headers={"Origin":"https://elsewhere.invalid"}).status_code,400)
        self.assertEqual(self.client.get("/api/documents/9999").status_code,404)

    def test_model_tool_protocol_and_invalid_tool(self):
        seen = []
        batches = []
        generation_options = []
        invalid = []
        ferry_clause = "长途轮渡可凭票报销。" + "水运" * 65 + "不应发出的末尾文字"
        self.doc("水运制度", ferry_clause)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                names = [spec["function"]["name"] for spec in data["tools"]]
                context = json.loads(data["messages"][-1]["content"])
                batches.append(context["latest_excerpts"])
                generation_options.append((data["max_tokens"], data["messages"][0]["content"].endswith("/no_think")))
                name = names[0]
                if "search_policy" in names and any("650元" in e["text"] for e in context["latest_excerpts"]):
                    name = "search_policy"
                if invalid:
                    name = "unsupported"
                seen.append((self.path,name))
                query = "长途轮渡" if context["latest_excerpts"] else context["question"]
                args = {"query":query} if name == "search_policy" else {}
                fn = {"name":name,"arguments":json.dumps(args)}
                reply = {"choices":[{"message":{"tool_calls":[{"type":"function","function":fn}]}}]}
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(reply).encode())
        server = ThreadingHTTPServer(("127.0.0.1",0),Handler)
        t = threading.Thread(target=server.serve_forever,daemon=True)
        t.start()
        try:
            self.app.config.update(MODEL_BASE=f"http://127.0.0.1:{server.server_port}/v1",MODEL_NAME="stub",
                                   MODEL_NO_THINK=True, MODEL_MAX_TOKENS=128, MODEL_TIMEOUT=31)
            with patch("agent.request.urlopen", wraps=urlopen) as calls:
                result = self.ask("北京住宿限额是多少？","model")
                self.assertTrue(all(c.kwargs["timeout"] == 31 for c in calls.call_args_list))
            self.assertEqual(result.status_code,201)
            self.assertEqual(set(generation_options), {(128, True)})
            self.assertEqual(result.get_json()["status"],"answered")
            self.assertEqual([name for _,name in seen], ["search_policy","read_sources","search_policy","read_sources","compare_evidence","finish"])
            self.assertEqual(batches[3], [])  # No stale excerpts while a fresh read is pending.
            self.assertIn(ferry_clause[:120], [excerpt["text"] for excerpt in batches[4]])
            self.assertTrue(all(len(batch) <= 3 for batch in batches))
            self.assertTrue(all(len(e["text"]) <= 120 for batch in batches for e in batch))
            self.assertTrue(all(path == "/v1/chat/completions" for path,_ in seen))
            invalid.append(True)
            result = self.ask("北京住宿限额是多少？","model")
            self.assertEqual(result.status_code,502)
            run = result.get_json()
            self.assertEqual(run["trace"][-1]["tool"],"model_error")
            self.assertEqual(run["status"],"failed")
            self.assertEqual(self.client.get("/api/runs/"+run["id"]).get_json(),run)
        finally:
            server.shutdown()
            server.server_close()
            t.join()

    def test_native_ollama_structured_response(self):
        self.app.config.update(MODEL_PROTOCOL="ollama", MODEL_BASE="http://127.0.0.1:11434",
                               MODEL_NAME="test-model", MODEL_NO_THINK=True, MODEL_MAX_TOKENS=96)
        actions = []
        def respond(req, timeout):
            self.assertEqual(req.full_url, "http://127.0.0.1:11434/api/chat")
            data = json.loads(req.data)
            self.assertIs(data["stream"], False)
            self.assertIs(data["think"], False)
            self.assertEqual(data["options"], {"temperature":0,"num_predict":96})
            variants = data["format"].get("oneOf", [data["format"]])
            for variant in variants:
                name = variant["properties"]["action"]["enum"][0]
                query = variant["properties"]["query"]
                if name == "search_policy":
                    self.assertEqual((query["minLength"],query["maxLength"]), (1,240))
                else:
                    self.assertEqual(query["enum"], [""])
            name = variants[0]["properties"]["action"]["enum"][0]
            actions.append(name)
            content = {"action":name,"query":"上海酒店" if name == "search_policy" else ""}
            return BytesIO(json.dumps({"message":{"content":json.dumps(content)}}).encode())
        with patch("agent.request.urlopen", side_effect=respond):
            r = self.ask("在上海住酒店限额是多少？", "model")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.get_json()["status"], "answered")
        self.assertEqual(actions, ["search_policy","read_sources","compare_evidence","finish"])
        invalid = {"message":{"content":json.dumps({"action":"finish","query":""})}}
        with patch("agent.request.urlopen", return_value=BytesIO(json.dumps(invalid).encode())):
            failure = self.ask("上海住宿限额", "model")
        self.assertEqual(failure.status_code,502)
        run = failure.get_json()
        self.assertEqual(run["trace"][-1]["tool"], "model_error")
        self.assertEqual(self.client.get("/api/runs/"+run["id"]).get_json(),run)


if __name__ == "__main__":
    unittest.main()

