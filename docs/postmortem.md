# Blameless Postmortem: Frontend API Misconfiguration & Failed Generation Charges

**Incident Day / Window:** Friday, **10:20 – 14:10 IST (`+05:30`)** *(note: 2026-12-29 is a Tuesday; fill in the exact Friday date from the original brief before sending)*  
**Severity:** SEV-1 (User-facing generation outage + billing integrity impact)  
**Reported Failed Generations:** **312**  
**Status:** Remediated in reference architecture; monitoring & CI gates added  

---

## 1. Executive Summary
On Friday morning, a new frontend version was **deployed manually at 10:05 IST** calling `http://localhost:8000/api` instead of the production API path. Between **10:20 and 14:10 IST**, sign-ups continued while every Generate Video click failed and credits were still deducted across **312 failed generations**. Because browsers resolve `localhost` to each user's own machine, those client requests never reached the production backend — leaving server-side HTTP 5xx rates flat and causing a **2 h 20 min detection gap (10:20 to 12:40 IST)** until the first customer complaint arrived on WhatsApp.

## 2. Explicit Assumption About the Brief
> **Key Assumption:** A browser request sent to `http://localhost:8000/api` cannot itself reach our production server or deduct credits from the production database. Therefore, credit deductions observed across the **312 failed generations** in the **10:20–14:10 IST** window must have occurred through a **separate path** (for example: cached/older frontend clients still hitting the real API, mobile/API callers, a split-deploy where only one route broke, or downstream worker failures after a job was validly accepted). Our refund plan ([refund-plan.md](refund-plan.md) and [scripts/refund_plan.sql](../scripts/refund_plan.sql)) queries **actual ledger deductions (`capture` entries without `release`/`refund`) in IST (`+05:30`)** rather than blindly refunding every failed request attempt.

## 3. Impact
- **Users:** Sign-ups continued, while every Generate Video click failed client-side.
- **Failed generations:** **312** failed generations between 10:20 and 14:10 IST; credits were not yet refunded at rollback.
- **Detection time:** **2 h 20 min** (10:20 to 12:40 IST), relying on a customer WhatsApp complaint instead of automated alerting.
- **Total outage window:** **3 h 50 min** (10:20 to 14:10 IST).
- **Billing:** Any job that reached the backend via another path, failed after execution, and retained a captured deduction without a release/refund risked overcharging users until reconciled.
- **Observability:** Server-side error rate alerts did not fire because `localhost`-bound requests never hit Nginx or FastAPI.

## 4. Root Cause & Contributing Factors
1. **Unvalidated frontend build configuration:** No CI or build-time gate blocked `localhost` (or loopback/internal URLs) from shipping inside `web/dist/`.
2. **Manual Friday frontend deploy (contributing cause):** Deploying manually on a Friday morning bypassed automated build/release checks, rollback discipline, and post-deploy smoke testing.
3. **Absence of client-side synthetic monitoring:** Availability alerts relied exclusively on server-side metrics rather than executing the real user journey in a browser, creating the **2 h 20 min** detection gap.
4. **Late-worker / reconciler race condition (subsequently reproduced & fixed):** If the reconciler marked a timed-out job `failed` and released its credit, a late-finishing worker could still capture credits and consume another job's reservation (`capture_credits_for_job` and `worker/tasks.py` now block this).

## 5. Detection Gap
Detection took **2 h 20 min (10:20 to 12:40 IST)** and only happened when a customer complained on WhatsApp. Server-side golden signals (request rate, latency, 5xx ratio) only measure traffic that **arrives at the server**. When a frontend misconfiguration sends requests to `http://localhost:8000/api`:
- Traffic reaching Nginx stays flat or drops.
- API HTTP 5xx error rate remains near **`0%`** (confirmed live during our drill in [findings.md](findings.md#sec-001-live-incident-alert-drill-syntheticgeneratecheckfailing)).
- Health checks hitting `/healthz` or calling `/api/generate` directly continue to pass.

The reliable automated detector is a **headless browser probe** loading the deployed page, signing in as a dedicated well-funded account (`probe@example.com`), clicking **Generate**, and verifying a job ID is returned (`synthetic/probe.py` + `SyntheticGenerateCheckFailing` after 2 minutes).

## 6. Timeline (IST, `+05:30`)

| Time (IST) | Event |
| --- | --- |
| **10:05** | A new frontend version is deployed manually on a Friday morning. |
| **10:20** | Sign-ups continue, but every Generate Video click fails. Credits are still deducted. |
| **12:40** | The first customer complaint arrives by WhatsApp. |
| **13:30** | A developer finds the production frontend calling `http://localhost:8000/api`. |
| **14:10** | The old version is restored manually. 312 generations failed; credits not yet refunded. |

## 7. What Went Well / What Didn't
- **Went well (after remediation):** Atomic `SELECT ... FOR UPDATE` row locking prevents double-spend; unique `(job_id, entry_type)` prevents duplicate reserve/capture/release/refund; late-worker capture after release is now blocked; structured JSON logs carry `request_id`, `job_id`, and `user_id` end to end.
- **Did not go well:** No frontend bundle static gate existed; no Playwright synthetic browser check existed; reliance on server-side error rates masked a client-side outage; original `refund_plan.sql` defaulted to UTC (`+00`) instead of IST (`+05:30`).

## 8. Action Items

| # | Action | Owner | Priority | Verification / Deliverable |
| --- | --- | --- | --- | --- |
| 1 | Enforce build-time gate rejecting `localhost`, `127.0.0.1`, internal URLs, prompts, and secret markers in `web/dist/`. | Frontend / CI | **P0** | `web/build.js` + `.github/workflows/ci.yml` (`web-bundle-gate`) |
| 2 | Run Playwright synthetic probe every 60s using a **dedicated well-funded account** (`probe@example.com`, 10,000 credits) and alert after 2m failure. | SRE / Platform | **P0** | `synthetic/probe.py` + `alerts.yml` + [alert-firing.png](alert-firing.png) |
| 3 | Execute idempotent IST (`+05:30`) refund script for `10:20–14:10 IST` failed jobs (within the 312 reported failures) with matched deductions, verify totals, and notify users. | Billing / Ops | **P0** | `scripts/refund_plan.sql` + `docs/refund-plan.md` |
| 4 | Block late-worker capture after reconciler release and guard worker status transition with `WHERE status = 'running'`. | Backend | **P0** | `app/services/billing.py`, `worker/tasks.py`, `test_late_worker_capture_blocked_after_reconciler_release` |
| 5 | Restrict `app_user` `UPDATE` privileges on `users` to credit columns only (`credits_balance`, `credits_reserved`, `updated_at`) and remove `.env.example` from Gitleaks allowlist. | DevSecOps / DBA | **P0** | `001_init.sql`, `.gitleaks.toml`, `test_app_user_cannot_update_user_role` |
| 6 | Add edge rate limiting (login, generate, bulk job reads) and security alerts for repeated `401/403` and abnormal request volume. | DevSecOps | **P1** | `infra/nginx/nginx.conf`, `infra/prometheus/alerts.yml`, `scripts/scrape_demo.py` |
| 7 | Require blocking CI gates for secrets (Gitleaks), critical fixable CVEs (Trivy), and authz/RLS/credit tests (`pytest`). | DevSecOps | **P1** | `.github/workflows/ci.yml` |
| 8 | Run quarterly game-day drill with `scripts/break_frontend_test.ps1` and verify Alertmanager delivers to a real listener (`alert-logger` in dev; Slack/PagerDuty in prod). | SRE | **P2** | `docs/runbooks.md`, `infra/alertmanager/alertmanager.yml` |

## 9. Blameless Takeaway
This incident was a **systemic detection and guardrail gap**, not an individual mistake. Shipping relative API paths by default, failing builds automatically on `localhost`, monitoring from a real browser with a dedicated funded probe account, guarding late-worker credit transitions, and reconciling refunds in the correct timezone (`IST +05:30`) prevent this class of failure from recurring.
