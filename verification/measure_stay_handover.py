"""Exercise version-specific lodging handovers across a real service upgrade."""
import argparse
import csv
import hashlib
import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

from measure_stay_bills import BILL, PROJECT, RULES, start
from runtime import HTTP, ROOT, free_port, request, running


BASELINE = "20d822475d421ec7f30651fcaf64afa660de61f3"
PATH = "/api/stays/" + BILL["reference"]
SPECIAL_TITLE = "=黄石临时细则，财务核对"
RULE = "黄石住宿每晚限额为365元。"


def url(version):
    return f"{PATH}/versions/{version}/handover"


def file(base, version):
    with HTTP.open(base + url(version) + ".csv",timeout=10) as response:
        assert response.headers.get_content_type() == "text/csv"
        assert f"stay-TR-017-v{version}.csv" in response.headers["Content-Disposition"]
        return response.read()


def rows(data):
    assert data.startswith(b"\xef\xbb\xbf")
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"),newline="")))


def recheck(base, old, first_cents):
    nights = [{**BILL["nights"][0],"cents":first_cents}, *BILL["nights"][1:]]
    return request(base, PATH + "/rechecks", {**BILL,"expected_revision":old,
                   "reviewer":"住宿复核岗","note":f"第{old}版逐晚核对更正水单与黄石制度。","nights":nights},expected=(201,))


def checked(base, document, handover):
    assert handover["reference"] == document["reference"] and handover["revision"] == document["revision"]
    assert len(handover["nights"]) == len(document["nights"])
    for night, saved in zip(document["nights"],handover["nights"]):
        for field in ("date","city","citations","run_id","excess_cents","cap_cents"):
            assert saved[field] == night[field]
        assert night["cents"] == saved["paid_cents"] == saved["eligible_cents"] + saved["excess_cents"]
        assert min(night["cents"],night["cap_cents"]) == saved["eligible_cents"]
        assert request(base,"/api/runs/"+saved["run_id"])["citations"] == saved["citations"]
    for field in ("paid_cents","eligible_cents","excess_cents"):
        assert handover[field] == sum(n[field] for n in handover["nights"])


def race_with_correction(base):
    alternate = {**BILL, "reference":"TR-RACE"}
    prior = request(base,"/api/stays",alternate,expected=(201,))
    assert not prior["pending_nights"]
    path = "/api/stays/TR-RACE"
    barrier = Barrier(2)
    def send(target, form, codes):
        barrier.wait(timeout=10)
        return request(base,target,form,expected=codes)
    sign = {"reviewer":"并发交接岗"}
    revise = {**alternate,"expected_revision":1,"note":"更正原水单。","reviewer":"并发复核岗",
              "nights":[{**BILL["nights"][0],"cents":44300},*BILL["nights"][1:]]}
    target = path + "/versions/1/handover"
    with ThreadPoolExecutor(max_workers=2) as pool:
        signing = pool.submit(send,target,sign,(201,409))
        correcting = pool.submit(send,path+"/rechecks",revise,(201,))
        signed, changed = signing.result(), correcting.result()
    if "error" in signed:
        request(base,target,expected=(404,))
        request(base,target,sign,expected=(409,))
    else:
        assert signed["created"] <= changed["created"]
        checked(base,prior,signed)
        assert request(base,target,sign,expected=(200,)) == signed


def measure(previous, tmp):
    db = tmp / "upgrade.sqlite"
    port = free_port()
    with running([sys.executable,"app.py","--port",str(port)],previous,port,"/api/config",{"POLICY_ATLAS_DB":str(db)}) as base:
        for title, body, begin, end in RULES:
            request(base,"/api/documents",{"title":title,"body":body,"valid_from":begin,"valid_to":end})
        original = request(base,"/api/stays",BILL,expected=(201,))
        assert original["pending_nights"] == 1
        request(base,url(1),expected=(404,))
    with start(db) as base:
        assert request(base,PATH+"/versions/1") == original
        request(base,url(1),{"reviewer":"早班"},expected=(409,))
        request(base,url(1),expected=(404,))
        request(base,url(1)+".csv",expected=(404,))
        request(base,"/api/documents",{"title":SPECIAL_TITLE,"body":RULE})
        v2 = recheck(base,1,45001)
        request(base,url(2),{"reviewer":"复核","eligible_cents":999},expected=(400,))
        request(base,url(2),{"reviewer":"复核\n财务"},expected=(400,))
        names = ["@交接岗"+str(i) for i in range(6)]
        barrier = Barrier(len(names))
        def submit(name):
            barrier.wait(timeout=10)
            return request(base,url(2),{"reviewer":name},expected=(201,409))
        with ThreadPoolExecutor(max_workers=len(names)) as pool:
            race = list(pool.map(submit,names))
        assert sum("error" in item for item in race) == 5
        first, = [item for item in race if "revision" in item]
        assert first["replaces_revision"] is None and first["delta_eligible_cents"] == first["eligible_cents"] == 129020
        assert (first["paid_cents"],first["excess_cents"]) == (130621,1601)
        checked(base,v2,first)
        raw = file(base,2)
        cells = rows(raw)
        assert len(cells)==4 and cells[-1]["类型"]=="合计"
        assert [r["政策内可报（元）"] for r in cells]==["450.00","475.20","365.00","1290.20"]
        assert cells[-1]["超额（元）"] == "16.01" and cells[-1]["本次可报变动（元）"]=="1290.20"
        assert cells[2]["制度依据"].startswith("'"+SPECIAL_TITLE) and cells[2]["交接人"].startswith("'@")
        assert first["nights"][2]["citations"][0]["title"] == SPECIAL_TITLE
        recheck(base,2,44950)
        v4 = recheck(base,3,44499)
        request(base,url(3),{"reviewer":"复核岗"},expected=(409,))
        request(base,url(3),expected=(404,))
        second = request(base,url(4),{"reviewer":"晚班交接岗"},expected=(201,))
        checked(base,v4,second)
        assert second["replaces_revision"]==2 and second["previous_eligible_cents"]==129020
        assert second["delta_eligible_cents"]==-501 and second["eligible_cents"]==128519
        fixed_csv = file(base,4)
        correction = rows(fixed_csv)[-1]
        assert (correction["替代交接版本"],correction["交接类型"],correction["本次可报变动（元）"])==("2","更正","-5.01")
        assert request(base,url(2),{"reviewer":first["reviewer"]},expected=(200,))==first
        recheck(base,4,44499)
        same = request(base,url(5),{"reviewer":"末班复核"},expected=(201,))
        assert same["replaces_revision"]==4 and same["delta_eligible_cents"]==0
        assert rows(file(base,5))[-1]["本次可报变动（元）"]=="0.00"
        race_with_correction(base)
    with start(db) as base:
        assert request(base,url(2))==first and file(base,2)==raw
        assert request(base,url(4))==second and file(base,4)==fixed_csv
        assert request(base,url(5))==same
        request(base,url(2),{"reviewer":"其他人"},expected=(409,))
    with closing(sqlite3.connect(db)) as conn:
        recorded = conn.execute("SELECT COUNT(*) FROM stay_handovers WHERE reference=?", (BILL["reference"],)).fetchone()[0]
        assert recorded==3 and conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]==21
    return {"fixture":"synthetic CNY lodging claim, actual HTTP, upgraded SQLite",
            "baseline_commit":BASELINE,"legacy_claim_preserved":True,"pending_nights_blocking_handover":1,
            "nights_in_handover":len(first["nights"]),"paid_cents":first["paid_cents"],"eligible_cents":first["eligible_cents"],
            "excess_cents":first["excess_cents"],"concurrent_reviewers":len(race),"successful_first_handovers":1,
            "conflicting_first_handovers":len(race)-1,"rejected_unsigned_revision":3,
            "handover_and_correction_race_serialized":True,
            "handed_over_versions":[2,4,5],"eligible_changes_cents":[first["delta_eligible_cents"],
                second["delta_eligible_cents"],same["delta_eligible_cents"]],
            "immutable_csv_files_byte_compared_after_restart":2,"handover_records":recorded,"csv_formula_cells_escaped":True,
            "source_sha256":{f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(PROJECT.glob("*.py"))
                             if f.name not in ("evaluate.py","measure_quality.py")},
            "evaluator_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "fixture_sha256":hashlib.sha256(Path(__file__).with_name("measure_stay_bills.py").read_bytes()).hexdigest()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-repo",type=Path,default=ROOT)
    parser.add_argument("--output",type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="finance-handover-") as temp:
        directory = Path(temp)
        archive = subprocess.check_output(["git","-C",str(args.baseline_repo),"archive","--format=zip",BASELINE,"policy-atlas"])
        with zipfile.ZipFile(io.BytesIO(archive)) as z:
            z.extractall(directory)
        report = measure(directory/"policy-atlas",directory)
    encoded = json.dumps(report,ensure_ascii=False,indent=2)+"\n"
    if args.output:
        args.output.write_text(encoded,encoding="utf8")
    print(encoded)
