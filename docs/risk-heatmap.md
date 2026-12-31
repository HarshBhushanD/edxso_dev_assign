# Risk Heatmap

Likelihood × Impact scoring across the system's key failure and security modes (1 = Low, 5 = Critical).

## Matrix (Before → After Controls)

| Likelihood \ Impact | Low (1–2) | Moderate (3) | High (4) | Critical (5) |
| --- | --- | --- | --- | --- |
| **Likely (4–5)** | — | Queue backlog under 50× burst *(After: visible via alert & scales with worker replicas)* | Scraping / brute-force login *(Before)* | Hardcoded `localhost` shipping to prod *(Before)* |
| **Possible (3)** | Lower-severity CVE warnings *(CI warns)* | Worker crash leaving stuck reservation *(Before)* | Double-spend race on credits *(Before)* | Cross-tenant IDOR / missing RLS *(Before)* |
| **Unlikely (1–2)** | Admin GUC SQLi residual (`SEC-007`) *(After)* | Scraping blocked (`429`) *(After)* | Double-spend / stuck credits *(After: `FOR UPDATE` + reconciler + late-capture guard)* | Hardcoded `localhost` / cross-tenant leak *(After: CI gate + Playwright probe + `FORCE RLS`)* |

## Ranked Risk Register

| Risk | Before Score | Primary Controls | After Score | Residual Notes |
| --- | --- | --- | --- | --- |
| Silent frontend `localhost` outage | 5 × 5 = **25** | `web/build.js` failing gate + Playwright synthetic check + `SyntheticGenerateCheckFailing` | 1 × 4 = **4** | Depends on keeping `synthetic-probe` running |
| Cross-tenant job/file/credit leak | 3 × 5 = **15** | Non-owner `app_user`, `FORCE RLS`, column-level `UPDATE`, owner check returning `404` | 1 × 5 = **5** | Documented `app.current_role` GUC & credit-column residual (`SEC-007`) |
| Duplicate charge / double-spend race | 3 × 4 = **12** | `SELECT ... FOR UPDATE`, unique `(user_id, idempotency_key)`, unique `(job_id, entry_type)` | 1 × 4 = **4** | Verified by concurrent `pytest` integration tests |
| Stuck reservation after worker kill | 3 × 3 = **9** | Scheduled reconciler marks stale jobs failed & releases credit idempotently | 1 × 3 = **3** | Bounded by `JOB_STALE_TIMEOUT_SECONDS` (180s) |
| Brute force & API scraping | 4 × 3 = **12** | Nginx `limit_req` (`429`) + scrypt + 401/403 & volume alerts | 2 × 2 = **4** | Distributed multi-IP botnet requires WAF/Cloudflare |
| Secret committed to Git | 3 × 5 = **15** | `.gitignore`, `.gitleaks.toml`, blocking CI Gitleaks job | 1 × 5 = **5** | Run `scripts/scan_history.ps1` before submission |
| Critical fixable container CVE | 3 × 4 = **12** | Trivy blocking CI pass (`CRITICAL`, `ignore-unfixed: true`) | 1 × 4 = **4** | Pin base digests & patch regularly |
