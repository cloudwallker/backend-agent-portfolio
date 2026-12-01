"""Drill: take a consistent logical backup of synthetic finance data and recover a new MySQL server."""

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from acceptance import completed_batch
from mysql_acceptance import private_mysql
from runtime import HTTP, ROOT, free_port, java_binary, request, running


DATABASE = "recon_acceptance"
REVIEWER, HANDLER = "复核岗", "渠道调查岗"
SCOPE = {"merchant": "M-RCV", "channel": "BANK-CNY"}
BATCHES = [
    {**SCOPE, "name": "恢复样本 · 月末日结", "businessDate": "2026-11-30",
     "orders": [{"orderRef": ref, "amountCents": n} for ref, n in
                [("SPLIT", 58000), ("MISSING", 42000), ("LATE", 21900), ("OK", 1500)]],
     "payments": [{"bankRef": bank, "orderRef": ref, "amountCents": n} for bank, ref, n in
                  [("BK-1", "SPLIT", 29000), ("BK-2", "SPLIT", 29000), ("BK-3", "OK", 1500)]]},
    {**SCOPE, "name": "恢复样本 · 次日回单", "businessDate": "2026-12-01",
     "orders": [{"orderRef": "SALE-1", "amountCents": 35800}, {"orderRef": "SALE-2", "amountCents": 14200},
                {"orderRef": "SALE-W", "amountCents": 10000}],
     "payments": [{"bankRef": "BK-4", "orderRef": "LATE", "amountCents": 21900},
                  {"bankRef": "PAYOUT-01", "orderRef": "NET-01", "amountCents": 49000}]},
    {**SCOPE, "name":"恢复样本 · 补到净额回单", "businessDate":"2026-12-02", "orders":[],
     "payments":[{"bankRef":"LATE-NET","orderRef":"NET-W","amountCents":9900}]},
]
DECISION = {"action": "ESCALATE", "note": "需渠道核查结算依据"}
CLOSURE = {"evidenceRef": "CLR-RCV-01", "note": '两笔各 290 元，核对“清算清单”后结案。\n回函原文："已核实" 🧾'}
LATE_CLOSURE = {"evidenceRef": "CLR-RCV-02", "note": "渠道后续补交回函"}
TABLES = ("batches", "order_lines", "payment_lines", "runs", "entries", "issues", "audit", "issue_reviewers",
          "settlement_scopes", "batch_context", "cross_day_links", "investigations",
          "channel_statements", "channel_statement_lines", "channel_confirmations", "channel_order_uses",
          "channel_receipt_watches", "channel_receipt_links", "channel_watch_handoffs")


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def start_jar(jar, cwd, db_env, reviewers, restored=False):
    port = free_port()
    args = [java_binary(), "-jar", str(jar), f"--server.port={port}", "--server.address=127.0.0.1",
            "--spring.main.banner-mode=off", "--logging.level.root=OFF", "--recon.sample=false", "--recon.worker=true",
            "--spring.sql.init.mode=" + ("never" if restored else "always")]
    env = {**db_env, "RECON_REVIEWERS_JSON": json.dumps(reviewers)}
    return running(args, cwd, port, "/api/batches", env)


def mysql_client(bin_dir, program, tmp, db_env, dump):
    # Only the throwaway database issued by private_mysql is accepted. The caller cannot supply a DSN.
    server = urlsplit(db_env["SPRING_DATASOURCE_URL"].removeprefix("jdbc:"))
    check(server.scheme == "mysql" and server.hostname == "127.0.0.1" and server.port
          and server.path == "/" + DATABASE, "unexpected disposable database endpoint")
    binary = (bin_dir / (program + (".exe" if os.name == "nt" else ""))).resolve(strict=True)
    password = db_env["SPRING_DATASOURCE_PASSWORD"]
    check(re.fullmatch(r"[0-9a-fA-F]+", password), "unexpected generated client credential format")
    # Both MySQL processes get fresh accounts. Keep secrets out of argv, the dump and test output.
    with tempfile.NamedTemporaryFile(dir=tmp, prefix="client-", suffix=".cnf", delete=False) as auth:
        auth_path = Path(auth.name)
        auth.write(f"[client]\nuser=desk\npassword={password}\n".encode("ascii"))
    try:
        args = [binary.name, "--defaults-file="+auth_path.name, "--no-login-paths", "--protocol=tcp",
                "--host=127.0.0.1", f"--port={server.port}", "--default-character-set=utf8mb4"]
        if program == "mysqldump":
            args += ["--single-transaction", "--quick", "--no-tablespaces", "--set-gtid-purged=OFF", "--tz-utc",
                     "--hex-blob", "--skip-add-drop-table", "--skip-add-locks", "--skip-comments"]
        elif program == "mysql":
            args += ["--binary-mode", "--local-infile=0"]
        else:
            raise ValueError("unexpected MySQL client")
        env = os.environ.copy()
        env.pop("MYSQL_PWD", None)
        exporting = program == "mysqldump"
        with dump.open("xb" if exporting else "rb") as stream:
            result = subprocess.run([*args, DATABASE], executable=str(binary), cwd=tmp, env=env, timeout=90,
                                    stdin=subprocess.DEVNULL if exporting else stream,
                                    stdout=stream if exporting else subprocess.DEVNULL, stderr=subprocess.PIPE)
        if result.returncode:
            code = re.search(rb"(?i)(?:error|errno)[: ]+(\d{3,5})", result.stderr)
            detail = " (MySQL "+code[1].decode("ascii")+")" if code else ""
            raise RuntimeError(f"{program} failed with exit {result.returncode}"+detail)
    finally:
        auth_path.unlink()


def daily(base, ids):
    return [request(base, "/api/batches/"+batch) for batch in ids]


def csv_bytes(base, batch):
    with HTTP.open(base+"/api/batches/"+batch+"/handoff.csv?view=investigation", timeout=20) as response:
        return response.read()


def create(base, payload, key):
    return request(base, "/api/batches", payload, {"Idempotency-Key": key})["id"]


def seed(base, review, handler):
    ids = []
    for n, payload in enumerate(BATCHES):
        batch = create(base, payload, f"recovery-{n}")
        ids.append(batch)
        path = "/api/batches/"+batch
        request(base, path+"/runs", {})
        completed_batch(base, path)
    refs = {row["orderRef"]: row["issueId"] for row in daily(base, ids)[0]["entries"]}
    paths = ["/api/issues/"+refs[ref] for ref in ("SPLIT", "MISSING")]
    for path in paths:
        request(base, path+"/decision", DECISION, review, expected=(204,))
        request(base, path+"/investigation/claim", {}, handler)
    request(base, paths[0]+"/investigation/close", CLOSURE, handler)
    candidate, = request(base, "/api/batches/"+ids[0]+"/cross-day")["candidates"]
    confirmation = {k: candidate[k] for k in ("orderIssueId", "paymentIssueId")}
    confirmation["note"] = "次日凭证与原订单一致"
    link = request(base, "/api/cross-day/confirm", confirmation, review)
    return ids, paths, confirmation, link


def db_state(sql):
    names = sql("SELECT TABLE_NAME FROM information_schema.tables WHERE table_schema=DATABASE() "
                "AND table_type='BASE TABLE' AND engine='InnoDB'").splitlines()
    check(set(names) == set(TABLES), "unexpected InnoDB schema")
    counts = sql("SELECT "+",".join(f"(SELECT COUNT(*) FROM {name})" for name in TABLES)).split()
    foreign_keys = int(sql("SELECT COUNT(*) FROM information_schema.referential_constraints WHERE constraint_schema=DATABASE()"))
    check(foreign_keys > 0, "expected foreign keys in backup")
    raw_orders = sql("SELECT batch_id,order_ref,cents FROM order_lines ORDER BY batch_id,order_ref")
    raw_receipts = sql("SELECT batch_id,bank_ref,order_ref,cents FROM payment_lines ORDER BY batch_id,bank_ref")
    return dict(zip(TABLES, map(int, counts))), foreign_keys, raw_orders, raw_receipts


def confirm_channel_payout(base, batch_id, review):
    form = {"batchId": batch_id, "statementRef": "RECOVERY-PAYOUT", "bankBatchId": batch_id, "bankRef": "PAYOUT-01",
            "lines": [{"orderRef": "SALE-1", "grossCents": 35800, "feeCents": 800, "feeRef": "FEE-01"},
                      {"orderRef": "SALE-2", "grossCents": 14200, "feeCents": 200, "feeRef": "FEE-02"}]}
    statement = request(base, "/api/settlements", form)
    path = "/api/settlements/" + statement["id"]
    reason = {"note": "两笔渠道费与银行合并净额一致"}
    request(base, path + "/confirm", reason, review)
    saved = request(base, path)
    check(saved["status"] == "CONFIRMED" and saved["deltaCents"] == 0 and saved["netCents"] == 49000
          and saved["confirmedBy"] == REVIEWER and len(saved["lines"]) == 2, "channel evidence missing before backup")
    return form, path, reason, saved


def drill(bin_dir, jar):
    reviewers = {name: secrets.token_urlsafe(32) for name in (REVIEWER, HANDLER)}
    review, handler = ({"Authorization": "Bearer "+reviewers[k]} for k in (REVIEWER, HANDLER))
    with tempfile.TemporaryDirectory(prefix="recon-recovery-") as scratch:
        work = Path(scratch)
        measured = work/"application.jar"
        shutil.copyfile(jar, measured)
        jar_hash = hashlib.sha256(measured.read_bytes()).hexdigest()
        dump = work/"snapshot.sql"
        with private_mysql(bin_dir) as (source_dir, env, source):
            version = source("SELECT VERSION()")
            check(version.startswith("8.4."), "requires MySQL 8.4")
            source_uuid = source("SELECT @@server_uuid")
            with start_jar(measured, source_dir, env, reviewers) as base:
                ids, paths, confirmation, link = seed(base, review, handler)
                statement_form, statement_path, statement_reason, statement = confirm_channel_payout(base, ids[1], review)
                awaiting = request(base, "/api/settlements", {"batchId":ids[1], "bankBatchId":ids[1],
                    "statementRef":"WATCH-DEC", "bankRef":"LATE-NET", "lines":[
                        {"orderRef":"SALE-W", "grossCents":10000, "feeCents":100, "feeRef":"DEC-FEE-W"}]})
                watch_path = "/api/settlements/" + awaiting["id"] + "/receipt-watch"
                watch_input = {"dueDay":"2026-12-03", "reason":"渠道已出结算单，等待银行净入账回单"}
                opened = request(base, watch_path, watch_input, review)
                handoff_path = watch_path + "/handoffs"
                transfer = {"expectedRevision": 0, "toOwner": HANDLER, "reason": "早班继续核对次日银行净额"}
                signed_transfer = request(base, handoff_path, transfer, review)
                custody = request(base, handoff_path)
                check(custody["currentOwner"] == HANDLER and custody["history"] == [signed_transfer]
                      and signed_transfer["fromOwner"] == REVIEWER and signed_transfer["reason"] == transfer["reason"],
                      "handoff did not preserve both reviewers and their reason")
                lookup_path = watch_path + "/candidates"
                unlinked = db_state(source)
                lookup = request(base, lookup_path)
                check(lookup["status"] == "MATCH" and lookup["totalReceipts"] == 1
                      and lookup["expectedNetCents"] == 9900 and lookup["candidates"][0]["batchId"] == ids[2],
                      "successor did not find the bank receipt before attaching it")
                check(request(base, lookup_path) == lookup and db_state(source) == unlinked,
                      "looking up the receipt changed the ledger")
                attachment = {"bankBatchId":ids[2], "note":"渠道清单与晚到的 99 元银行净额一致。"}
                watch = request(base, watch_path + "/receipt", attachment, review)
                check(watch["watch"] == opened["watch"] and watch["link"]["originalBankBatchId"] == ids[1]
                      and watch["link"]["bankBatchId"] == ids[2], "receipt provenance changed")
                due_path = "/api/batches/" + ids[0] + "/receipt-watches?through=2026-12-03"
                due = request(base, due_path)
                check(watch["watch"]["owner"] == REVIEWER and len(due) == 1
                      and due[0]["statementId"] == awaiting["id"] and due[0]["owner"] == HANDLER,
                      "successor cannot find the original watch across batches")
                before = daily(base, ids)
                investigations = [request(base, path+"/investigation") for path in paths]
                check([i["state"] for i in investigations] == ["CLOSED","CLAIMED"] and
                      investigations[0]["note"] == CLOSURE["note"] and before[0]["followupCount"] == 1,
                      "fixture did not reach its expected snapshot boundary")
                csvs = [csv_bytes(base, batch) for batch in ids]
                original = db_state(source)
                mysql_client(bin_dir, "mysqldump", source_dir, env, dump)
                check(dump.stat().st_size > 0, "dump is empty")
                closed_after = request(base, paths[1]+"/investigation/close", LATE_CLOSURE, handler)
                marker = create(base, {"name":"快照后新增批次", "orders":[{"orderRef":"AFTER","amountCents":1}],
                                       "payments":[]}, "after-snapshot")
                check(closed_after["state"] == "CLOSED" and len(request(base,"/api/batches")) == len(ids)+1,
                      "source writes after the dump did not commit")
        check(not source_dir.exists(), "source instance directory still present")
        with private_mysql(bin_dir) as (target_dir, env, target):
            check(target_dir != source_dir and source_uuid != target("SELECT @@server_uuid") and
                  target("SELECT VERSION()") == version, "restore requires an independent MySQL instance")
            check(target("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=DATABASE()") == "0",
                  "refusing to restore into a nonempty schema")
            mysql_client(bin_dir, "mysql", target_dir, env, dump)
            check(db_state(target) == original, "restored tables, foreign keys or raw ledgers differ")
            with start_jar(measured, target_dir, env, reviewers, restored=True) as base:
                check(request(base, watch_path) == watch and request(base, due_path) == due,
                      "restored follow-up differs from the original entry")
                after_restore = request(base, lookup_path)
                check(after_restore["status"] == "ALREADY_LINKED" and not after_restore["candidates"],
                      "restored search suggested an already reserved receipt")
                check(request(base, handoff_path) == custody
                      and request(base, handoff_path, transfer, review) == signed_transfer,
                      "restored follow-up changed its signed handoff on replay")
                check(request(base, watch_path, watch_input, review) == watch, "watch replay changed the owner or deadline")
                check(request(base, watch_path+"/receipt", attachment, review) == watch, "restored bank link changed on replay")
                check(daily(base, ids) == before, "restored batch, investigation or full audit history differs")
                check([csv_bytes(base,b) for b in ids] == csvs, "restored handover CSV bytes differ")
                check([request(base,p+"/investigation") for p in paths] == investigations, "investigation receipt differs")
                request(base, "/api/batches/"+marker, expected=(404,))
                check({r["id"] for r in request(base,"/api/batches")} == set(ids), "unexpected restored batches")
                for batch, expected in zip(ids, ([link], [link], [])):
                    check(request(base,"/api/batches/"+batch+"/cross-day")["confirmed"] == expected,
                          "restored cross-day evidence is missing or associated with the wrong batch")
                check(create(base, BATCHES[0], "recovery-0") == ids[0], "import replay changed batch ID")
                check(request(base,"/api/batches/"+ids[0]+"/runs",{}) == before[0]["run"], "run replay changed job")
                request(base, paths[0]+"/decision", DECISION, review, expected=(204,))
                check(request(base,paths[0]+"/investigation/claim",{},handler) == investigations[0], "claim replay changed")
                check(request(base,paths[0]+"/investigation/close",CLOSURE,handler) == investigations[0], "close replay changed")
                check(request(base,"/api/cross-day/confirm",confirmation,review) == link, "cross-day replay changed")
                check(request(base, statement_path) == statement, "restored channel settlement differs")
                check(request(base, "/api/settlements", statement_form)["id"] == statement["id"], "statement import duplicated")
                request(base, statement_path + "/confirm", statement_reason, review)
                check(request(base, statement_path) == statement, "statement confirmation replay changed")
                check(daily(base,ids) == before and db_state(target) == original, "a replay created side effects")
                request(base,paths[1]+"/investigation/close",LATE_CLOSURE,review,expected=(403,))
                receipt = request(base,paths[1]+"/investigation/close",LATE_CLOSURE,handler)
                after = daily(base,ids)[0]
                check(receipt["state"] == "CLOSED" and after["followupCount"] == 0 and
                      after["trace"][:-1] == before[0]["trace"] and after["trace"][-1]["tool"] == "investigation_close",
                      "restored application could not continue the pending investigation")
                confirmed = request(base, "/api/settlements/"+awaiting["id"]+"/confirm",
                                    {"note":"恢复后按已关联的原始银行回单核销"}, handler)
                check(confirmed["status"] == "CONFIRMED" and confirmed["netCents"] == 9900
                      and confirmed["confirmedBy"] == HANDLER and request(base, due_path) == []
                      and request(base, handoff_path) == custody, "successor could not close the restored receipt")
                after_settlement = request(base, lookup_path)
                check(after_settlement["status"] == "CONFIRMED" and not after_settlement["candidates"],
                      "closed follow-up still suggested a bank receipt")
        return {"drill":"recon-mysql-logical-recovery-v1","mysql":version,"engine":"InnoDB","jar_sha256":jar_hash,
                "script_sha256":hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "independent_server_uuids":True,"source_removed_before_restore":True,"restored_into_empty_schema":True,
                "application_schema_init_on_restore":False,"transactional_dump_bytes":dump.stat().st_size,
                "tables":len(TABLES),"foreign_keys":original[1],"snapshot_rows":original[0],
                "http_batch_snapshots_equal":len(before),"identical_csv_exports":len(csvs),
                "investigation_states_at_snapshot":[i["state"] for i in investigations],
                "post_snapshot_changes_excluded":["later_closure","new_batch"],"idempotent_replays_without_side_effects":11,
                "receipt_watch":{"owner_and_deadline_restored":True,"restored_in_due_queue":len(due),
                                 "restored_bank_link":True, "restored_transfers":len(custody["history"]),
                                 "confirmed_by_successor":confirmed["confirmedBy"] == custody["currentOwner"],
                                 "candidate_statuses":[lookup["status"], after_restore["status"], after_settlement["status"]],
                                 "post_restore_confirmed_cents":confirmed["netCents"]},
                "channel_settlement":{"restored_lines":len(statement["lines"]), "restored_fee_cents":statement["feeCents"],
                                      "restored_net_cents":statement["netCents"], "restored_status":statement["status"]},
                "restored_write":{"unauthorized_http_status":403,"new_closure_audit_events":1,"followup_count":0}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql-bin", required=True, type=Path, help="MySQL 8.4 bin directory")
    parser.add_argument("--output", type=Path, help="New JSON report file; otherwise print to stdout")
    args = parser.parse_args()
    if args.output and (args.output.suffix.lower() != ".json" or args.output.exists() or args.output.is_symlink()
                        or not args.output.parent.is_dir()):
        parser.error("--output must be a new .json file in an existing directory")
    result = drill(args.mysql_bin, ROOT/"recon-desk/target/recon-desk-1.0.0.jar")
    report = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        with args.output.open("x", encoding="utf-8") as destination:
            destination.write(report+"\n")
    print(report)

