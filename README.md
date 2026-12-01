# Payment reconciliation, travel claims and parcel operations

English · [中文](README_ZH.md) · [Benchmarks and reproduction steps](parcel-warehouse/docs/三个项目量化指标.md)

Three independent full-stack applications follow an exception from the original record to the person handling it. Each has a browser interface, a persistent database, synthetic fixtures and executable checks.

## Recon Desk · Finance shift handover

Two sales total CNY 500, but the bank records a single CNY 490 deposit. A reviewer can import the channel statement, check the original sales, amounts and voucher references for nonzero fees, then compare the net payout against the original bank receipt. A one-cent difference keeps the statement open for review. The desk also handles next-day receipts, attributed investigations and CSV handovers. Built with Spring Boot, JDBC, H2 and MySQL 8.4. [Application and reviewer setup](recon-desk/README.md)

![Two sales, their channel fees and the matched bank payout](verification/previews/recon-settlement.png)

## Policy Atlas · Travel expense review

A Foshan travel policy caps accommodation at CNY 420 per night and CNY 3,000 per trip. When an employee asks for the nightly rate, the agent cites the nightly clause. If the question leaves the basis open and both rates apply, it asks which limit the employee needs. A claims handler can inspect the clauses, check the date and traveller’s role, or request a missing policy on the original case. Built with Flask and SQLite, with an offline planner and optional model-driven tools. [Application and review workflow](policy-atlas/README.md)

![An employee’s nightly hotel limit and the separate per-trip clause](verification/previews/policy-lodging-basis.png)

## Parcel Warehouse · Operations handover

A station expects six parcels to ship. Before handover, the operator compares the upstream manifest with shipment scans for the same station and business day. The report shows shipments at this station, shipments elsewhere, parcels with no qualifying scan, and unplanned shipments. A later upload can change the next report while the original handover retains its evidence. The dispatch desk also tracks overdue deliveries and routes cases to the responsible team. [Application and station workflow](parcel-warehouse/README.md)

![Station dispatch manifest checked against shipment scans](parcel-warehouse/verification/previews/dispatch-manifest.png)

## Benchmark results

| Application | Results on synthetic fixtures |
| --- | --- |
| Lodging limits | The previous agent passed 9 of 15 questions graded on the decision, amount and cited clauses. The updated agent passed 15. On a separate review, a per-trip document kept a nightly-rate request open until the nightly policy arrived. [Cases and review history](verification/results/lodging_basis_metrics.json) |
| Channel settlements | Two sales of CNY 358 and 142, less documented fees of 8 and 2, reconcile to one CNY 490 receipt. A receipt for 489.99 leaves a one-cent shortage. [Settlement checks](verification/results/settlement_metrics.json) |
| Station dispatch | Of six planned parcels, four shipped at the station, one shipped elsewhere and one was missing. One unplanned shipment was reported separately. After the missing scan arrived, the next report showed five of six at the station. [Before and after the late scan](parcel-warehouse/verification/results/manifest_metrics.json) |
| Recon Desk | On MySQL 8.4, 10,000 synthetic groups produced 1,000 review cases. The rules found 250 split payments that a net-amount check missed. [Counts and baseline](verification/results/recon_metrics.json) |
| Policy Atlas | On the same 12 labelled claims, a top-hit lookup passed 4, the prior offline agent passed 11 and the current agent passed 12. Both phrasings of the ferry question now return the two required documents and their sources. [Case-by-case scores](policy-atlas/metrics.json) |
| Parcel Warehouse | With 20,520 scans across 90 shipping days, backfilling 36 signatures revised 3 daily partitions. All 10,800 parcel facts matched a separate rebuild. [Per-run measurements](parcel-warehouse/verification/results/warehouse_metrics.json) |
| Next-day receipts | All 20 eligible pairs were confirmed and 46 negative cases were rejected. Eight competing confirmations produced one link; 154 original reconciliation entries across 10 batches were preserved. [MySQL measurements](verification/results/cross_day_metrics.json) |
| Traveller eligibility | On a separate 12-case role and date fixture, the previous offline agent passed 5 and the current version passed 12. Confident answers on the 8 cases requiring clarification, abstention or conflict reporting fell from 5 to 0. [Version comparison](verification/results/applicant_scope_metrics.json) |

## Start the services

Install JDK 17+, Maven 3.9 and Python 3.9+. Run each application in a separate terminal from the repository root.

**Recon Desk** runs at [127.0.0.1:8311](http://127.0.0.1:8311).

```sh
cd recon-desk
mvn package
java -jar target/recon-desk-1.0.0.jar
```

**Policy Atlas** runs at [127.0.0.1:8762](http://127.0.0.1:8762).

```sh
cd policy-atlas
python -m pip install -r requirements.txt
python app.py --port 8762
```

**Parcel Warehouse** runs at [127.0.0.1:8764](http://127.0.0.1:8764).

```sh
cd parcel-warehouse
python -m pip install -r requirements.txt
python app.py --port 8764
```

All three applications include sample data. On Windows, after installing the prerequisites, use `./Start-Demo.ps1 recon`, `./Start-Demo.ps1 policy` or `./Start-Demo.ps1 parcel` from the repository root.

For a team trial, place the services behind an access-controlled HTTPS gateway. Configure the public-facing host names and persistent data directories per service. The gateway acceptance script exercises the application side of that setup. [Configuration and verification](docs/团队访问.md)

## Verify

**Can the next shift resume from a backup?** A fresh MySQL instance recovered two reconciliation batches, the confirmed channel settlement and two byte-identical handover exports. An online SQLite backup preserved five citations across two policy runs. A restored parcel consumer resumed at offset 3 and advanced to 4, with four distinct scans after two replays. Each drill also checks changes made to the source after the backup. [Recovery commands and recorded results](docs/数据恢复.md)

| Workflow | Reproducible check |
| --- | --- |
| Shift handover | Eight investigators compete for one case. Eight identical valid supplements create one rerun. A delivery backfill removes the eighth parcel from the next overdue worklist and preserves its handover evidence. [HTTP fixtures and assertions](verification/measure_followups.py) · [Recorded results](verification/results/followup_metrics.json) |
| Concurrent imports and approvals | Eight simultaneous reviews of one case produce one decision and one attributed event. Replaying the same decision as the same reviewer succeeds; replay under a different identity yields HTTP 409. |
| Process recovery | Independent HTTP checks start temporary application processes, persist a queued job and restart. MySQL checks exercise the InnoDB profile on a dedicated MySQL instance. |
| Evidence selection | In the 18-question offline fixture, a top-hit baseline answered 9 of the 10 insufficient-evidence cases incorrectly. The conditional verifier answered none of those 10 incorrectly; both methods retrieved the 7 answerable cases. The remaining conflict case retains two citations. |
| Effective dates | Nine additional fixtures cover boundary dates, gaps, overlap and missing dates. Historical runs preserve the clause text used at decision time. |
| Model-driven actions | Qwen3 0.6B served by Ollama captured both an [answered case](verification/results/answered.json) and a [conflict](verification/results/conflict.json). Use [model_smoke.py](verification/model_smoke.py) against the configured model endpoint to repeat the check. |
| Warehouse recovery and reporting | A producer sends a delayed delivery, restarts and replays its last chunk. Check the checkpoint, daily report, monitoring counters and original diagnosis. [End-to-end test](parcel-warehouse/verification/pipeline_acceptance.py) |

From the repository root, after building the JAR and installing the Python dependencies:

```sh
python verification/acceptance.py all
python verification/mysql_acceptance.py --mysql-bin "<MySQL 8.4 bin directory>"
```

For the browser workflows, install Python Playwright and Chromium. Each script launches isolated application processes and writes a screenshot in `verification/previews`.

```sh
python -m pip install playwright
python -m playwright install chromium
python verification/browser_recon.py
python verification/browser_policy.py
```

