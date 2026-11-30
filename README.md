# Payment reconciliation, travel claims and parcel operations

English · [中文](README_ZH.md) · [Benchmarks and reproduction steps](parcel-warehouse/docs/三个项目量化指标.md)

Three independent full-stack applications follow an exception from the original record to the person handling it. Each has a browser interface, a persistent database, synthetic fixtures and executable checks.

## Recon Desk · Finance shift handover

A store closes Monday with a CNY 580 order outstanding. The matching bank receipt arrives on Tuesday. A reviewer can open either batch, inspect both records and confirm the link under an individual reviewer identity. Each day's reconciliation remains available. Same-day split payments still follow the discrepancy review and shift handover process. Built with Spring Boot, JDBC, H2 and MySQL 8.4. [Application and reviewer setup](recon-desk/README.md)

![Cross-day receipt and confirmed reconciliation](verification/previews/recon-cross-day.png)

## Policy Atlas · Travel expense review

A Guilin travel policy sets a CNY 580 hotel limit for project leads and explicitly excludes interns. The agent checks the trip date and the traveller's role before giving a rate, asks for a role when it could change the answer, and records the clauses used in its decision. A claims handler can refer a conflict or missing policy to human review and replay the original evidence later. Built with Flask and SQLite, with an offline planner and optional model-driven tools. [Application and review workflow](policy-atlas/README.md)

![Traveller role clarification and clause applicability](verification/previews/policy-audience.png)

## Parcel Warehouse · Operations handover

A station submits yesterday's delivery scans after its daily report was published. Operations can trace the revised partition to the parcel and source row, then route an exception to dispatch, station operations or customer service. The case displays its original diagnosis alongside the current delivery status, and retains notes when the case is closed or reopened. Built with Flask, SQLite, SQL reporting and offset-tracked event ingestion. [Application and parcel workflow](parcel-warehouse/README.md)

![Parcel exception handover and evidence](parcel-warehouse/verification/previews/handoff.png)

## Benchmark results

| Application | Results on synthetic fixtures |
| --- | --- |
| Recon Desk | On MySQL 8.4, 10,000 synthetic groups produced 1,000 review cases. The rules found 250 split payments that a net-amount check missed. [Counts and baseline](verification/results/recon_metrics.json) |
| Policy Atlas | On the 12 labelled claims cases, a top-hit lookup passed 4 and the current offline agent passed 11. One paraphrased request for two ferry receipts still went unanswered. [Case-by-case scores](policy-atlas/metrics.json) |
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

