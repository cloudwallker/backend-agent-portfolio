import json
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import create_app


class AudienceTests(unittest.TestCase):
    question = "宁波出差住宿限额是多少？"
    restricted = "宁波出差住宿每晚限额为560元，仅适用于项目负责人，实习生除外。"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "atlas.db"
        self.app = create_app(self.path)
        self.client = self.app.test_client()

    def add(self, text, **dates):
        response = self.client.post("/api/documents", json={"title": "差旅细则", "body": text, **dates})
        self.assertEqual(response.status_code, 201)
        return response.json["id"]

    def query(self, role=None, text=None, **fields):
        body = {"question": text or self.question, "applicant_role": role, **fields}
        response = self.client.post("/api/runs", json=body)
        self.assertEqual(response.status_code, 201)
        return response.json

    def test_explicit_and_free_text_roles_separate_evidence_from_exclusion(self):
        doc = self.add(self.restricted)
        accepted = self.query("项目负责人")
        self.assertEqual(accepted["status"], "answered")
        self.assertEqual([(r["document_id"], r["text"]) for r in accepted["citations"]], [(doc, self.restricted)])
        self.assertEqual(accepted["role_check"]["source"], "field")
        for role, action in (("实习生", "excluded"), ("部门经理", "outside_scope")):
            run = self.query(text=role + "的" + self.question)
            with self.subTest(role=role):
                self.assertEqual((run["status"], run["clarification"], run["citations"]), ("insufficient", None, []))
                self.assertNotIn("不得报销", run["answer"])
                self.assertNotIn("560", run["answer"])
                self.assertEqual((run["role_check"]["role"], run["role_check"]["source"]), (role, "question"))
                rule, = run["role_check"]["clauses"]
                self.assertEqual((rule["result"], rule["text"]), (action, self.restricted))
                self.assertEqual((rule["include"], rule["exclude"]), (["项目负责人"], ["实习生"]))

    def test_missing_unrecognized_ambiguous_and_unrelated(self):
        self.add(self.restricted)
        for role, text, source in [
            (None, self.question, "missing"), ("其他身份", self.question, "unknown"),
            (None, "我是受邀顾问，" + self.question, "unknown"),
            (None, "实习生或项目负责人，" + self.question, "ambiguous"),
            (None, "我不是项目负责人，" + self.question, "ambiguous"),
            ("实习生", "项目负责人的" + self.question, "ambiguous"),
        ]:
            with self.subTest(role=role, text=text):
                run = self.query(role, text)
                self.assertEqual((run["status"], run["citations"], run["clarification"]),
                                 ("insufficient", [], "applicant_role"))
                self.assertEqual(run["role_check"]["source"], source)
        unrelated = self.query(text="北京出差住宿每晚能报销多少钱？")
        self.assertEqual((unrelated["status"], unrelated["clarification"]), ("answered", None))
        self.assertEqual(unrelated["role_check"]["clauses"], [])

    def test_general_policy_and_distinct_active_rates(self):
        restricted = self.add(self.restricted)
        general = self.add("宁波出差住宿每晚限额为430元。")
        intern = self.query("实习生")
        self.assertEqual(intern["status"], "answered")
        self.assertEqual([r["document_id"] for r in intern["citations"]], [general])
        self.assertEqual(intern["role_check"]["clauses"][0]["result"], "excluded")
        lead = self.query("项目负责人")
        self.assertEqual(lead["status"], "conflict")
        self.assertEqual({r["document_id"] for r in lead["citations"]}, {restricted, general})
        self.assertEqual(self.query()["clarification"], "applicant_role")

    def test_identical_general_rate_and_opaque_rules(self):
        general = self.add("宁波出差住宿每晚限额为560元。")
        self.add(self.restricted)
        result = self.query()
        self.assertEqual((result["status"], result["clarification"]), ("answered", None))
        self.assertEqual([r["document_id"] for r in result["citations"]], [general])
        self.add("宁波出差住宿限额为560元，仅适用于合作伙伴的家属。")
        opaque = self.query("项目负责人")
        self.assertEqual((opaque["status"], opaque["citations"]), ("insufficient", []))
        self.assertIn("unresolved", [r["result"] for r in opaque["role_check"]["clauses"]])

    def test_role_lists_dates_and_immutable_snapshots(self):
        old = self.add("宁波出差住宿限额为390元，仅适用于实习生和外包人员。", valid_to="2026-04-30")
        self.add("宁波出差住宿限额为610元，实习生和外包人员除外。", valid_from="2026-05-01")
        self.assertIn("补充出差日期", self.query("外包人员")["answer"])
        first = self.query("外包员工", travel_date="2026-04-30")
        self.assertEqual(first["status"], "answered")
        self.assertEqual((first["applicant_role"], first["role_check"]["role"]), ("外包员工", "外包人员"))
        self.assertEqual([r["document_id"] for r in first["role_check"]["clauses"]], [old])
        later = self.query("外包人员", travel_date="2026-05-01")
        self.assertEqual((later["status"], later["citations"], later["clarification"]), ("insufficient", [], None))
        self.assertEqual(self.query("正式员工", travel_date="2026-05-01")["status"], "answered")
        self.add("宁波出差住宿限额为450元，仅限外包人员。", valid_to="2026-04-30")
        self.assertEqual(self.query("外包人员", travel_date="2026-04-30")["status"], "conflict")
        restored = create_app(self.path).test_client()
        self.assertEqual(restored.get("/api/runs/" + first["id"]).json, first)

    def test_model_planner_receives_input_but_server_decides(self):
        self.add(self.restricted)
        self.app.config.update(MODEL_BASE="http://127.0.0.1", MODEL_NAME="test", MODEL_PROTOCOL="tools")
        contexts = []

        def respond(req, timeout):
            message = json.loads(req.data)
            contexts.append(json.loads(message["messages"][-1]["content"]))
            name = message["tools"][0]["function"]["name"]
            args = {"query": "项目负责人宁波住宿"} if name == "search_policy" else {}
            action = {"name": name, "arguments": json.dumps(args)}
            return BytesIO(json.dumps({"choices": [{"message": {"tool_calls": [{"function": action}]}}]}).encode())

        with patch("agent.request.urlopen", side_effect=respond):
            run = self.query("实习生", mode="model")
        self.assertEqual((run["status"], run["citations"]), ("insufficient", []))
        self.assertTrue(all(context["applicant_role"] == "实习生" for context in contexts))
        self.assertEqual(run["role_check"]["clauses"][0]["result"], "excluded")
        self.assertEqual(run["trace"][-2]["tool"], "compare_evidence")

    def test_field_validation_and_service_catalog(self):
        self.assertIn("项目负责人", self.client.get("/api/config").json["applicant_roles"])
        for value in ([], " ", "a" * 41, "实习生\n项目负责人", 3, "项目\x00负责人"):
            with self.subTest(value=value):
                response = self.client.post("/api/runs", json={"question": self.question, "applicant_role": value})
                self.assertEqual(response.status_code, 400)

    def test_every_exclusion_is_checked_in_mixed_scope(self):
        for extra in ("实习生除外，外聘顾问除外", "外聘顾问、实习生除外", "实习生与外聘顾问除外",
                      "除外聘顾问和实习生外", "实习生除外，不适用于外聘顾问"):
            with self.subTest(extra=extra):
                city = "东营"
                doc = self.add(city + "出差住宿限额为570元，" + extra + "。")
                run = self.query("正式员工", text=city + "住宿限额是多少？")
                self.assertEqual((run["status"], run["citations"]), ("insufficient", []))
                checked = {row["document_id"]: row["result"] for row in run["role_check"]["clauses"]}
                self.assertEqual(checked[doc], "unresolved")
        self.add("柳州出差住宿限额为570元，实习生除外，外包人员除外。")
        self.assertEqual(self.query("正式员工", text="柳州住宿限额是多少？")["status"], "answered")
        denied = self.query("外包人员", text="柳州住宿限额是多少？")
        self.assertEqual(denied["role_check"]["clauses"][0]["result"], "excluded")
