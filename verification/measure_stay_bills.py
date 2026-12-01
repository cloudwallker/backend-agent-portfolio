"""Reproduce a nightly bill, the exact excess and unresolved nights over HTTP."""
import argparse
import hashlib
import json
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from runtime import ROOT, free_port, request, running


PROJECT = ROOT / "policy-atlas"
RULES = [
    ("晋中住宿上半年", "晋中出差住宿每人每晚报销上限为450元，仅适用于项目负责人。", None, "2026-06-30"),
    ("晋中住宿下半年", "晋中出差住宿每人每晚报销上限为480元，仅适用于项目负责人。", "2026-07-01", None),
    ("黄石行程标准", "黄石出差住宿每次行程报销上限为2000元。", None, None),
]
BILL = {"reference": "TR-017", "role": "项目负责人", "nights": [
    {"date": "2026-06-30", "city": "晋中", "cents": 45001},
    {"date": "2026-07-01", "city": "晋中", "cents": 47520},
    {"date": "2026-07-02", "city": "黄石", "cents": 38100}]}


def start(path):
    port = free_port()
    return running([sys.executable, "app.py", "--port", str(port)], PROJECT, port, "/api/config",
                   {"POLICY_ATLAS_DB": str(path)})


def check():
    with tempfile.TemporaryDirectory(prefix="stay-bill-") as tmp:
        path = Path(tmp) / "audit.sqlite"
        with start(path) as base:
            for title, body, start_day, end_day in RULES:
                request(base, "/api/documents", {"title":title, "body":body, "valid_from":start_day, "valid_to":end_day})
            with ThreadPoolExecutor(max_workers=6) as pool:
                repeats = list(pool.map(lambda _: request(base, "/api/stays", BILL), range(6)))
            first = repeats[0]
            assert all(run == first for run in repeats)
            assert first["revision"] == 1
            rows = first["nights"]
            assert [r["cap_cents"] for r in rows] == [45000,48000,None]
            assert [r["excess_cents"] for r in rows] == [1,0,None]
            assert [r["citations"][0]["title"] for r in rows[:2]] == [r[0] for r in RULES[:2]]
            assert rows[2]["citations"] == [] and first["pending_nights"] == 1
            assert first["paid_cents"] == sum(n["cents"] for n in BILL["nights"])
            assert first["known_excess_cents"] == 1
            assert len(request(base, "/api/runs")) == 3
            request(base, "/api/stays", {**BILL, "role":"实习生"}, expected=(409,))
            denied = request(base, "/api/stays", {**BILL, "role":"实习生","reference":"TR-018"})
            assert all(n["cap_cents"] is None for n in denied["nights"])
            bad = {**BILL, "reference":"BAD", "nights":[rows[0], rows[0]]}
            request(base, "/api/stays", bad, expected=(400,))
            for amount in (True,-1,3.45,100000001):
                request(base, "/api/stays", {**bad,"nights":[{**rows[0],"cents":amount}]}, expected=(400,))
            for extra in ({"currency":"USD"}, {"shared":True}):
                request(base, "/api/stays", {**BILL,**extra}, expected=(400,))
            request(base, "/api/documents", {"title":"包头按房计", "body":"包头住宿每间每晚限额为350元。"})
            room = request(base, "/api/stays", {**BILL, "reference":"ROOM", "nights":[{**rows[0], "city":"包头"}]})
            assert room["pending_nights"] == 1 and room["nights"][0]["excess_cents"] is None
            request(base, "/api/documents", {"title":"黄石每晚标准","body":"黄石住宿每晚限额为400元。"})
        with start(path) as base:
            assert request(base, "/api/stays/TR-017") == first
            assert request(base, "/api/stays", BILL, expected=(200,)) == first
    hashes = {n:hashlib.sha256((PROJECT/n).read_bytes()).hexdigest() for n in
              ("stays.py","store.py","app.py","agent.py","retrieval.py","audience.py","lodging_basis.py")}
    return {"fixture":"synthetic single traveller, one room, CNY cents", "nights":len(rows),
            "applicable_nightly_caps_cents":[r["cap_cents"] for r in rows],
            "actual_cents":first["paid_cents"], "known_excess_cents":first["known_excess_cents"],
            "pending_nights":first["pending_nights"], "parallel_identical_submissions":len(repeats),
            "persisted_agent_runs_for_first_bill":len(rows), "excluded_role_pending_nights":denied["pending_nights"],
            "restart_replay_preserved":True,"service_sha256":hashes,
            "evaluator_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    encoded = json.dumps(check(), ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(encoded, encoding="utf-8")
    print(encoded)

