# Payment reconciliation, travel claims and parcel operations

English · [中文](README_ZH.md) · [Benchmarks and reproduction steps](parcel-warehouse/docs/三个项目量化指标.md)

Three independent full-stack applications follow an exception from the original record to the person handling it. Each has a browser interface, a persistent database, synthetic fixtures and executable checks.

## Recon Desk · Finance shift handover

Order SO-704 is due CNY 580. The bank statement shows two receipts of CNY 290 each. A reviewer can inspect both receipts, confirm the discrepancy or refer it for investigation. At shift change, export a batch's exceptions with their current status, decision time and notes. Individual reviewer tokens attribute decisions when configured. Built with Java, Spring Boot and JDBC, with H2 and MySQL 8.4 profiles. [Application and reviewer setup](recon-desk/README.md)

![Recon Desk payment review and batch handover](verification/previews/recon-desk.png)

## Policy Atlas · Travel expense review

A traveller submits a hotel claim while the Suzhou rate changes from CNY 480 to CNY 530. A claims handler enters the travel date and checks which clause was in force. If rules conflict or the evidence is insufficient, the handler can open a review from that answer. The case records the human response separately from the agent's original citations and tool trace. Built with Flask and SQLite, with an offline planner and optional model-driven tools. [Application and review workflow](policy-atlas/README.md)

![Policy Atlas evidence and human review](verification/previews/policy-atlas.png)

## Parcel Warehouse · Operations handover

A station submits yesterday's delivery scans after its daily report was published. Operations can trace the revised partition to the parcel and source row, then route an exception to dispatch, station operations or customer service. The case displays its original diagnosis alongside the current delivery status, and retains notes when the case is closed or reopened. Built with Flask, SQLite, SQL reporting and offset-tracked event ingestion. [Application and parcel workflow](parcel-warehouse/README.md)

![Parcel exception handover and evidence](parcel-warehouse/verification/previews/handoff.png)

## Benchmark results

| Application | Results on synthetic fixtures |
| --- | --- |
| Recon Desk | On MySQL 8.4, 10,000 synthetic groups produced 1,000 review cases. The rules found 250 split payments that a net-amount check missed. [Counts and baseline](verification/results/recon_metrics.json) |
| Policy Atlas | On 12 labelled cases, a top-hit lookup passed 4 and the offline agent passed 10. The report includes a missed two-receipt requirement and an incorrectly applied staff exception. [Case-by-case scores](policy-atlas/metrics.json) |
| Parcel Warehouse | With 20,520 scans across 90 shipping days, backfilling 36 signatures revised 3 daily partitions. All 10,800 parcel facts matched a separate rebuild. [Per-run measurements](parcel-warehouse/verification/results/warehouse_metrics.json) |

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

| Workflow | Reproducible check |
| --- | --- |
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

