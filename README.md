# Backend Agent Portfolio

Two full-stack applications for traceable decisions: reconcile bank receipts with transactional human review, and resolve travel-policy questions against dated source clauses.

English · [中文](README_ZH.md) · [Recon Desk guide](recon-desk/README.md) · [Policy Atlas guide](policy-atlas/README.md)

![Recon Desk reconciliation workbench](verification/previews/recon-desk.png)

## Recon Desk

A Java 17 / Spring Boot application backed by H2 or MySQL 8.4. Import an order ledger and a bank statement, enqueue reconciliation, then inspect matching, missing, orphaned, split and mismatched receipts in the browser. A reviewer can accept or escalate a discrepancy. The committed decision, reviewer identity and trace survive a restart. Individual reviewer tokens are optional for the local demo.

## Policy Atlas

A Python / Flask application backed by SQLite. Import travel policies with effective dates and ask a question for a particular trip date. The agent searches, reads clauses, checks their applicability and returns source snapshots. Conflicting rates and gaps in coverage are visible. It supports an offline planner as well as optional model-driven tools and Ollama structured actions.

![Policy Atlas source verification](verification/previews/policy-atlas.png)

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

Both apps include sample data. Import and process a second settlement batch in Recon Desk or query a dated reimbursement clause in Policy Atlas. The application guides cover MySQL, reviewer credentials, model endpoints and demo inputs. Windows PowerShell users can run either application with `./Start-Demo.ps1 recon` or `./Start-Demo.ps1 policy` after installing prerequisites.

## Verify

| Workflow | Reproducible check |
| --- | --- |
| Concurrent imports and approvals | Eight simultaneous reviews of one case produce one decision and one attributed event. Replaying the same decision as the same reviewer succeeds; replay under a different identity yields HTTP 409. |
| Process recovery | Independent HTTP checks start temporary application processes, persist a queued job and restart. MySQL checks exercise the InnoDB profile on an isolated local server. |
| Evidence selection | In the 18-question offline fixture, a top-hit baseline answered 9 of the 10 insufficient-evidence cases incorrectly. The conditional verifier answered none of those 10 incorrectly; both methods retrieved the 7 answerable cases. The remaining conflict case retains two citations. |
| Effective dates | Nine additional fixtures cover boundary dates, gaps, overlap and missing dates. Historical runs preserve the clause text used at decision time. |
| Model-driven actions | A local Qwen3 0.6B run captured both an [answered case](verification/results/answered.json) and a [conflict](verification/results/conflict.json). Use [model_smoke.py](verification/model_smoke.py) with a configured local model to repeat the check. |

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

