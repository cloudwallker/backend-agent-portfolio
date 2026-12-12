# Payment reconciliation, travel claims and parcel operations

English · [中文](README_ZH.md) · [Benchmarks and reproduction steps](parcel-warehouse/docs/三个项目量化指标.md)

Three independent full-stack applications follow an exception from the original record to the person handling it. Each has a browser interface, a persistent database, synthetic fixtures and executable checks.

## Recon Desk · Finance shift handover

When a bank receipt arrives after the channel statement, the incoming reviewer can search later batches from the original follow-up. The search checks the merchant, channel, voucher and expected net amount. Duplicate vouchers remain visible for investigation. The reviewer signs the link and confirms settlement separately. [Receipt lookup and shift handover](recon-desk/README.md)

![Bank receipt search on an outstanding settlement](verification/previews/recon-receipt-candidates.png)

## Policy Atlas · Travel expense review

After a hotel bill has been signed over to finance, a department may supply another policy. The agent can check the same traveller, dates and amounts against the newly available clauses. The reviewer can compare the original evidence with the new result for each night before deciding whether to issue a correction. [Signed claims and policy review](policy-atlas/README.md)

![Three nights compared with the supporting clauses on the original signed claim](verification/previews/stay-policy-preview.png)

## Parcel Warehouse · Operations handover

Station operators can preview a late scan file before importing it. The workbench identifies new, duplicate and rejected rows, and shows the expected changes to each dispatch day. If another import changes the projected result before confirmation, the operator gets a fresh preview. [Scan imports and station operations](parcel-warehouse/README.md)

![Proposed scan import with row outcomes and daily metrics](parcel-warehouse/verification/previews/scan-import-preview.png)

## Benchmark results

Earlier versions can be run independently. The first introduced receipt follow-up, nightly checks and dispatch assignments. The next added receipt matching, claim revisions and evidence-based closure. [First version](https://github.com/cloudwallker/backend-agent-portfolio/tree/7ae58b68e2967e1efdeaa230d55a2c16b02722ac) · [Second version](https://github.com/cloudwallker/backend-agent-portfolio/tree/20d822475d421ec7f30651fcaf64afa660de61f3)

| Application | Results on synthetic fixtures |
| --- | --- |
| Receipt lookup | Three same-number receipts yielded zero selectable candidates even when only one row was displayed. Eight concurrent searches left all 19 MySQL tables unchanged. [Results](verification/results/receipt_candidate_metrics.json) |
| Policy review | Across three nights, one result stayed the same, one gained supporting evidence at the same rate, and one required review because two rates conflicted. The claim total stayed pending. [Per-night comparison](verification/results/stay_preview_metrics.json) |
| Backfill preview | On 90 dispatch days, 36 late scans changed three daily reports as predicted. The other 87 stayed unchanged. [Projected versus actual results](parcel-warehouse/verification/results/import_preview_scale.json) |
| Duty transfer | Four different successor requests competed for one follow-up. One transfer was recorded. The incoming shift retained the original deadline and history. [MySQL handovers](verification/results/watch_handoff_metrics.json) |
| Finance handover | Three nights cost CNY 1,306.21, of which CNY 1,290.20 was eligible. Two later handovers recorded adjustments of −5.01 and 0.00. [Signed versions and CSV](verification/results/stay_handover_metrics.json) |
| Team backlog | Of 31 open cases, 27 came from an operating date at least two calendar days before the cutoff. After an operator closed the final item on page one, all six items on page two remained reachable. [Queue and pagination](parcel-warehouse/verification/results/shift_queue_metrics.json) |
| Late bank receipt | Two orders totalling CNY 500 less CNY 10 in fees matched one CNY 490 receipt in the later batch. A receipt short by one cent was rejected. Six concurrent reviewers recorded one link. [Upgrade and settlement](verification/results/late_receipt_metrics.json) |
| Corrected lodging bill | A corrected receipt and a newly supplied cap reduced pending nights from one to zero. Confirmed excess changed from CNY 0.01 to CNY 16. Three versions survived a restart. [Bill revisions](verification/results/stay_recheck_metrics.json) |
| Dispatch closure | Operators closed three sample discrepancies using a late scan or revised dispatch plans. One of six concurrent closure requests succeeded. Stale snapshots and unresolved discrepancies were rejected. [Closure evidence](parcel-warehouse/verification/results/dispatch_resolution.json) |
| Receipt follow-up | Six reviewers tried to open the same follow-up. One succeeded. Three retries by the owner preserved the original record. [MySQL results](verification/results/receipt_watch_metrics.json) |
| Nightly claims | Two of three nights had an applicable nightly cap. Their confirmed excess totalled CNY 0.01, while the night with only a per-trip cap remained pending. [Per-night results](verification/results/stay_bill_metrics.json) |
| Dispatch work orders | Three discrepancies produced three work orders under six concurrent requests. The next snapshot reused the two still applicable. [Assignments and replays](parcel-warehouse/verification/results/dispatch_intake.json) |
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

**Can the next shift resume from a backup?** A fresh MySQL instance recovered three reconciliation batches, the linked bank receipt and three byte-identical handover exports. An online SQLite backup preserved the five citations from the original policy review and its supplement. Both versions of a corrected lodging bill also survived with their nightly evidence. A restored parcel consumer resumed at offset 3 and advanced to 4, with four distinct scans after two replays. Each drill also checks changes made to the source after the backup. [Recovery commands and recorded results](docs/数据恢复.md)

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

Calculate recall, precision and missed exceptions for the amount-only baseline from a recorded reconciliation benchmark. Compare the resulting workload with the recorded case worklist.

```sh
python verification/review_yield.py verification/results/recon_metrics.json
```

For Parcel Warehouse, add `?delivery=late` to `/api/analytics` or `/api/analytics.csv` to investigate late deliveries. Other options are `on_time` and `in_transit`. Combine one option with the existing station and date filters.

Parcel Warehouse JSON and CSV exports include `mean_late_hours` and `max_late_hours`. Only delivered parcels past their promised time contribute. Groups without late deliveries return null in JSON and blank CSV cells.

Policy Atlas supports `GET /api/documents?effective_on=2026-12-01` to list policies valid on a given travel date, including open-ended policies. Both validity endpoints are inclusive.

## Plan reconciliation review shifts

`python verification/review_yield.py report.json --capacity 25` rounds up flagged groups and opened cases independently to shifts of 25 units. These are planning scenarios. The units may take different amounts of time.
