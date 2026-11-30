# Backend Agent Portfolio

Three full-stack applications for reconciling payments, verifying travel claims against dated policies, and rebuilding parcel delivery reports when late scans arrive. Each includes a browser UI, a persistent backend, synthetic data and reproducible checks.

English · [中文](README_ZH.md) · [Recon Desk](recon-desk/README.md) · [Policy Atlas](policy-atlas/README.md) · [Parcel Warehouse](parcel-warehouse/README.md)

| Application | What the local benchmarks show |
| --- | --- |
| Recon Desk | On MySQL 8.4, 10,000 synthetic groups produced 1,000 review cases. The rules found 250 split payments that a net-amount check missed. [Counts and baseline](verification/results/recon_metrics.json) |
| Policy Atlas | On 12 labelled cases, a top-hit lookup passed 4 and the offline agent passed 10. The report includes a missed two-receipt requirement and an incorrectly applied staff exception. [Case-by-case scores](policy-atlas/metrics.json) |
| Parcel Warehouse | With 20,520 scans across 90 shipping days, backfilling 36 signatures revised 3 daily partitions. All 10,800 parcel facts matched a separate rebuild. [Per-run measurements](parcel-warehouse/verification/results/warehouse_metrics.json) |

![Recon Desk reconciliation workbench](verification/previews/recon-desk.png)

## Recon Desk

A Java 17 / Spring Boot application backed by H2 or MySQL 8.4. Import an order ledger and a bank statement, enqueue reconciliation, then inspect matching, missing, orphaned, split and mismatched receipts in the browser. A reviewer can accept or escalate a discrepancy. The committed decision, reviewer identity and trace survive a restart. Individual reviewer tokens are optional for the local demo.

## Policy Atlas

A Python / Flask application backed by SQLite. Import travel policies with effective dates and ask a question for a particular trip date. The agent searches, reads clauses, checks their applicability and returns source snapshots. Conflicting rates and gaps in coverage are visible. It supports an offline planner as well as optional model-driven tools and Ollama structured actions.

![Policy Atlas source verification](verification/previews/policy-atlas.png)

## Parcel Warehouse

A Python / Flask and SQLite application that accepts CSV files and offset-tracked event batches. Compare stations by on-time rate, median and P95 delivery time, download a filtered CSV, or trace an exception to its source file and line. Replaying a committed batch returns its original receipt.

![Parcel Warehouse station analysis](parcel-warehouse/verification/previews/analytics.png)

## Run locally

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

## Verify

| Workflow | Reproducible check |
| --- | --- |
| Concurrent imports and approvals | Eight simultaneous reviews of one case produce one decision and one attributed event. Replaying the same decision as the same reviewer succeeds; replay under a different identity yields HTTP 409. |
| Process recovery | Independent HTTP checks start temporary application processes, persist a queued job and restart. MySQL checks exercise the InnoDB profile on an isolated local server. |
| Evidence selection | In the 18-question offline fixture, a top-hit baseline answered 9 of the 10 insufficient-evidence cases incorrectly. The conditional verifier answered none of those 10 incorrectly; both methods retrieved the 7 answerable cases. The remaining conflict case retains two citations. |
| Effective dates | Nine additional fixtures cover boundary dates, gaps, overlap and missing dates. Historical runs preserve the clause text used at decision time. |
| Model-driven actions | A local Qwen3 0.6B run captured both an [answered case](verification/results/answered.json) and a [conflict](verification/results/conflict.json). Use [model_smoke.py](verification/model_smoke.py) with a configured local model to repeat the check. |
| Warehouse recovery and reporting | A producer sends a delayed delivery, restarts and replays its last chunk. Check the checkpoint, daily report, monitoring counters and original diagnosis. [End-to-end test](parcel-warehouse/verification/pipeline_acceptance.py) |

From the repository root, after building the JAR and installing the Python dependencies:

```sh
python verification/acceptance.py all
python verification/mysql_acceptance.py --mysql-bin "<MySQL 8.4 bin directory>"
```

For the browser workflows, install Python Playwright and Chromium. Each script launches its own demo services and writes a screenshot in `verification/previews`.

```sh
python -m pip install playwright
python -m playwright install chromium
python verification/browser_recon.py
python verification/browser_policy.py
```

