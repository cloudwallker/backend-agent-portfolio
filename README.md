# Payment reconciliation, travel claims and parcel operations

English · [中文](README_ZH.md) · [Benchmarks and reproduction steps](parcel-warehouse/docs/三个项目量化指标.md)

Three independent full-stack applications follow an exception from the original record to the person handling it. Each has a browser interface, a persistent database, synthetic fixtures and executable checks.

## Recon Desk · Finance shift handover

A store closes Monday with a CNY 580 order outstanding. When Tuesday’s bank receipt arrives, a reviewer can link the two records from either batch. If a discrepancy needs investigation, the next shift can see who claimed it and which voucher supports closure. The original referral and the investigator’s conclusion appear separately in the detailed handover CSV. Built with Spring Boot, JDBC, H2 and MySQL 8.4. [Application and reviewer setup](recon-desk/README.md)

![Investigation owner, closure voucher and original referral](verification/previews/recon-investigation.png)

## Policy Atlas · Travel expense review

A Guilin policy sets a CNY 580 hotel limit for project leads and excludes interns. The agent checks the trip date and the traveller’s role before quoting a rate. If a policy is missing, a claims handler can request it, attach the version received and rerun the original question on the same case. Each round records its own conclusion and citations alongside the original answer. Built with Flask and SQLite, with an offline planner and optional model-driven tools. [Application and review workflow](policy-atlas/README.md)

![A claim reviewed again with a newly supplied policy](verification/previews/policy-supplement.png)

## Parcel Warehouse · Operations handover

A dispatcher needs every unsigned parcel that is overdue or approaching its promised delivery time. The worklist sorts them by deadline and lets the dispatcher assign a parcel from any page. If a station later uploads a timely delivery scan, a refreshed worklist drops the parcel while its case keeps the evidence that prompted the call. Built with Flask, SQLite, SQL reporting and offset-tracked event ingestion. [Application and parcel workflow](parcel-warehouse/README.md)

![Deadline worklist and parcel handover](parcel-warehouse/verification/previews/followups.png)

## Benchmark results

| Application | Results on synthetic fixtures |
| --- | --- |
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

**Can the next shift resume from a backup?** A fresh MySQL instance recovered two reconciliation batches, all 17 audit events and two byte-identical handover exports. An online SQLite backup preserved five citations across two policy runs. A restored parcel consumer resumed at offset 3 and advanced to 4, with four distinct scans after two replays. Each drill also checks changes made to the source after the backup. [Recovery commands and recorded results](docs/数据恢复.md)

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

