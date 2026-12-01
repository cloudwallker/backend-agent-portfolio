import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from app import create_app


class LodgingBasisTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "policy.db"
        self.client = create_app(self.path).test_client()

    def add(self, text, **metadata):
        response = self.client.post("/api/documents", json={"title": "住宿办法", "body": text, **metadata})
        self.assertEqual(response.status_code, 201)
        return response.json["id"]

    def ask(self, basis="", **fields):
        response = self.client.post("/api/runs", json={"question": f"临汾住宿{basis}报销上限是多少？", **fields})
        self.assertEqual(response.status_code, 201)
        return response.json

    def test_dimension_filters_citations_and_replays_original_snapshot(self):
        trip = self.add("临汾出差住宿每次行程报销上限为2100元。")
        old = self.ask("每晚")
        self.assertEqual((old["status"], old["citations"]), ("insufficient", []))
        row, = old["basis_check"]["clauses"]
        self.assertEqual((row["document_id"], row["basis"], row["result"]), (trip, "trip", "different"))
        night = self.add("临汾住宿每间夜报销上限为350元。")
        for basis, doc, name in (("每晚", night, "night"), ("一晚", night, "night"), ("每次行程", trip, "trip")):
            with self.subTest(basis=basis):
                run = self.ask(basis)
                self.assertEqual((run["status"], run["basis_check"]["requested"]), ("answered", name))
                self.assertEqual([r["document_id"] for r in run["citations"]], [doc])
        current = self.ask()
        self.assertEqual((current["status"], current["clarification"], current["citations"]),
                         ("insufficient", "amount_basis", []))
        self.assertEqual(create_app(self.path).test_client().get("/api/runs/" + old["id"]).json, old)

    def test_same_number_different_dimension_and_same_dimension_conflict(self):
        night = self.add("临汾住宿每晚限额为600元。")
        trip = self.add("临汾住宿每次出差限额为600元。")
        self.assertEqual(self.ask()["clarification"], "amount_basis")
        second = self.add("临汾住宿每人每晚限额为610元。")
        run = self.ask("每晚")
        self.assertEqual(run["status"], "conflict")
        self.assertEqual({r["document_id"] for r in run["citations"]}, {night, second})
        self.assertEqual([r["document_id"] for r in self.ask("整趟行程")["citations"]], [trip])

    def test_unspecified_and_compound_clauses_cannot_establish_nightly_amount(self):
        self.add("临汾住宿报销上限为2100元。")
        self.assertEqual(self.ask()["status"], "answered")
        run = self.ask("每晚")
        self.assertEqual((run["status"], run["citations"]), ("insufficient", []))
        self.assertEqual(run["basis_check"]["clauses"][0]["result"], "unspecified")
        both = self.add("临汾住宿每晚上限为350元，每次行程报销上限为2100元。")
        for basis in ("每晚", "每次行程", ""):
            run = self.ask(basis)
            self.assertEqual((run["status"], run["citations"]), ("insufficient", []))
            clause = next(r for r in run["basis_check"]["clauses"] if r["document_id"] == both)
            self.assertEqual((clause["basis"], clause["result"]), ("mixed", "ambiguous"))

    def test_eligible_roles_and_dates_control_dimension_choice(self):
        night = self.add("临汾住宿每晚上限为410元。")
        self.add("临汾住宿每次行程上限为410元，仅适用于项目负责人。", valid_from="2026-03-01")
        run = self.ask("每晚")
        self.assertEqual((run["status"], [r["document_id"] for r in run["citations"]]), ("answered", [night]))
        self.assertEqual(self.ask(travel_date="2026-02-28")["status"], "answered")
        self.assertEqual(self.ask(applicant_role="实习生", travel_date="2026-03-01")["status"], "answered")
        self.assertEqual(self.ask(travel_date="2026-03-01")["clarification"], "applicant_role")
        self.assertEqual(self.ask(applicant_role="项目负责人", travel_date="2026-03-01")["clarification"], "amount_basis")
        self.assertEqual(self.ask("每次行程", applicant_role="实习生", travel_date="2026-03-01")["citations"], [])

    def test_other_declarations_and_unsupported_qualifiers(self):
        self.add("临汾住宿每晚上限为350元。")
        for basis in ("每月", "每晚含餐", "每晚或每次行程"):
            self.assertEqual(self.ask(basis)["citations"], [])
        other = self.client.post("/api/runs", json={"question": "高铁出差可以报销什么座？"}).json
        self.assertEqual((other["status"], other["basis_check"]), ("answered", None))

    def test_only_first_night_is_not_a_nightly_rate_and_voucher_units_work(self):
        self.add("临汾住宿第一晚报销上限为350元。")
        self.assertEqual(self.ask("每晚")["citations"], [])
        night = self.add("临汾住宿报销上限为460元/间夜。")
        trip = self.add("临汾住宿报销上限为1800元／次行程。")
        for basis, doc in (("按每晚", night), ("按每次行程", trip)):
            run = self.ask(basis)
            self.assertEqual((run["status"], [r["document_id"] for r in run["citations"]]), ("answered", [doc]))

    def test_stay_duration_and_unrelated_amount_do_not_establish_a_unit(self):
        self.add("临汾住宿须至少住满一晚才报销，上限为1800元。")
        self.add("临汾住宿每晚要留凭证，出租车每次行程上限为80元。")
        self.add("临汾住宿每晚限额为300元至420元。")
        run = self.ask("每晚")
        self.assertEqual((run["status"], run["citations"]), ("insufficient", []))

    def test_non_cap_amount_and_out_of_scope_charge_are_never_used(self):
        for body in ("临汾住宿每晚押金200元，住宿费适用其他文件的限额。",
                     "临汾住宿每晚推荐价420元，无报销上限。",
                     "临汾住宿每晚押金上限为200元，住宿费另行核定。"):
            self.add(body)
            for basis in ("每晚", ""):
                run = self.ask(basis)
                self.assertEqual((run["status"], run["citations"]), ("insufficient", []))

    def test_grouped_amounts_compare_full_values_and_preserve_original_text(self):
        original = "临汾住宿每次行程上限为3,000.50元。"
        first = self.add(original)
        second = self.add("临汾住宿每次行程上限为3000.50元。")
        run = self.ask("每次行程")
        self.assertEqual((run["status"], {r["document_id"] for r in run["citations"]}), ("answered", {first, second}))
        self.assertIn(original, run["answer"])
        self.add("临汾住宿每次行程上限为4，000.50元。")
        self.assertEqual(self.ask("每次行程")["status"], "conflict")

    def test_explicit_person_and_room_denominators_remain_distinct(self):
        person = self.add("临汾出差住宿每人每晚上限为420元。")
        for basis in ("每间每晚", "每间夜"):
            self.assertEqual(self.ask(basis)["citations"], [])
        room = self.add("临汾出差住宿每间每晚上限为420元。")
        for basis, doc in (("每人每晚", person), ("每间每晚", room)):
            run = self.ask(basis)
            self.assertEqual((run["status"], [r["document_id"] for r in run["citations"]]), ("answered", [doc]))
        self.assertEqual(self.ask("每晚")["status"], "insufficient")

    def test_model_rewrite_cannot_replace_original_requested_basis(self):
        night = self.add("临汾出差住宿每晚上限为410元。")
        trip = self.add("临汾出差住宿每次行程上限为1600元。")
        self.client.application.config.update(MODEL_BASE="http://127.0.0.1", MODEL_NAME="stub", MODEL_PROTOCOL="tools")
        rewrite = "临汾住宿每次行程上限是多少？"
        def reply(req, timeout):
            tool = json.loads(req.data)["tools"][0]["function"]["name"]
            arguments = {"query": rewrite} if tool == "search_policy" else {}
            call = {"name": tool, "arguments": json.dumps(arguments, ensure_ascii=False)}
            return BytesIO(json.dumps({"choices": [{"message": {"tool_calls": [{"function": call}]}}]}).encode())

        with patch("agent.request.urlopen", side_effect=reply):
            run = self.ask("每晚", mode="model")
        self.assertEqual(run["trace"][0]["arguments"]["query"], rewrite)
        self.assertEqual((run["status"], run["basis_check"]["requested"]), ("answered", "night"))
        self.assertEqual([r["document_id"] for r in run["citations"]], [night])
        self.assertIn((trip, "different"), [(r["document_id"], r["result"]) for r in run["basis_check"]["clauses"]])
