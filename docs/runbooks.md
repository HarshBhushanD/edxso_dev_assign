# Runbooks & Known Limitations

## 1. Local Setup (Fresh Clone)
```bash
git clone https://github.com/HarshBhushanD/edxso_dev_assign.git
cd edxso_dev_assign
cp .env.example .env
# Replace ALL change_me_* / replace_with_* placeholders with strong random values.
docker compose --env-file .env -f infra/docker-compose.yml up -d --build
# Include synthetic Playwright probe (uses dedicated probe@example.com with 10,000 credits):
docker compose --env-file .env -f infra/docker-compose.yml --profile synthetic up -d --build
```
Verify:
- `curl http://127.0.0.1:8080/healthz` → `{"status":"ok"}`
- `curl http://127.0.0.1:8080/api/presets` → returns 3 presets (no `system_prompt`)
- `curl -i http://127.0.0.1:8080/metrics` → `403 Forbidden` (blocked at edge)
- Prometheus UI: `http://127.0.0.1:9090/alerts`
- Grafana UI: `http://127.0.0.1:3000`
- Alertmanager webhook log sink: `docker compose --env-file .env -f infra/docker-compose.yml logs alert-logger`

## 2. Deploy
1. Confirm GitHub Actions CI passes all blocking checks (Gitleaks, `web/build.js` localhost gate, `pytest` credits/authz/`FORCE RLS`, Trivy `CRITICAL` fixable image scan).
2. Set production secrets in your secret manager / `.env` (`APP_ENV=production`, `COOKIE_SECURE=true`, `TEST_FAILURE_SWITCH_ENABLED=false`, never reuse placeholders or previously committed values).
3. Build & tag local images with a release version (`IMAGE_TAG=v1.0.0`):
   ```bash
   IMAGE_TAG=v1.0.0 docker compose --env-file .env -f infra/docker-compose.yml --profile synthetic build
   IMAGE_TAG=v1.0.0 docker compose --env-file .env -f infra/docker-compose.yml --profile synthetic up -d --no-build
   ```
   *(If deploying via a container registry, first run `docker compose push` after tagging `edxso-api`, `edxso-worker`, `edxso-nginx`, `edxso-synthetic-probe` with your registry prefix, then `docker compose pull` on the target host.)*
4. Verify `/readyz` returns `200`, synthetic probe succeeds (`edxso_synthetic_generate_success == 1`), and worker heartbeat age `< 30s`.

## 3. Rollback
1. Re-deploy the previous known-good `IMAGE_TAG` (or Git commit):
   ```bash
   IMAGE_TAG=<previous-good-tag> docker compose --env-file .env -f infra/docker-compose.yml up -d --no-build
   ```
2. Database migrations are additive; avoid destructive `DROP` migrations during active traffic.
3. Verify `SyntheticGenerateCheckFailing` resolves and `edxso_queue_length` begins draining.

## 4. Incident Response Playbook

### Phase 1: Triage
- Check Prometheus alerts (`http://127.0.0.1:9090/alerts`), `alert-logger` logs, and Grafana overview dashboard (`http://127.0.0.1:3000`).
- Identify alert type:
  - `SyntheticGenerateCheckFailing` → client/API/auth path broken; inspect Playwright logs: `docker compose --env-file .env -f infra/docker-compose.yml logs --tail=50 synthetic-probe`.
  - `WorkerHeartbeatMissing` → worker stopped or crashing; inspect worker logs.
  - `QueueBacklogGrowing` → throughput saturated or worker stalled.
  - `RepeatedAuthFailures401_403` / `AbnormalRequestVolume` → check Nginx JSON logs by `remote_addr` and `request_id`.

### Phase 2: Contain
- Broken frontend release: roll back Nginx immediately with clean relative `/api/` bundle.
- Abuse/scraping: tighten `limit_req_zone` in `infra/nginx/nginx.conf` and reload (`nginx -s reload`), or block offending IPs at edge/WAF.
- Billing bug: pause worker processing (`docker compose --env-file .env -f infra/docker-compose.yml stop worker`) while investigating.

### Phase 3: Preserve Evidence
- Capture timestamped container logs before restarting:
  ```bash
  docker compose --env-file .env -f infra/docker-compose.yml logs --timestamps > incident_logs.txt
  ```
- Export affected jobs and `credit_ledger` rows to a restricted incident folder (never commit to Git).
- Screenshot firing alerts in Prometheus/Grafana and browser DevTools Network tab if frontend-related.

### Phase 4: Remediate
- Apply minimal safe fix (revert bad `WEB_API_BASE_URL`, scale worker replicas, patch CVE).
- If failed jobs were charged (`capture` without `release`/`refund`), dry-run and execute `scripts/refund_plan.sql` in **IST (`+05:30`)** per [docs/refund-plan.md](refund-plan.md).

### Phase 5: Recover
- Restore healthy containers; verify `/readyz` and synthetic probe pass for 3 consecutive cycles.
- Verify reconciler clears any `pending_enqueue` or stale `running` jobs.
- Confirm `SELECT COUNT(*) FROM users WHERE credits_balance < 0 OR credits_reserved < 0;` returns `0`.

### Phase 6: Communicate
- Post status updates at triage, containment, and resolution.
- Send credit refund notice only to verified affected users (template in [docs/refund-plan.md](refund-plan.md)).
- Complete blameless postmortem within 48 hours ([docs/postmortem.md](postmortem.md)).

## 5. Known Limitations
1. **Single-node Docker Compose:** Designed for reproducible evaluation, not multi-AZ high availability.
2. **HTTP & `COOKIE_SECURE=false` in local dev:** Terminate TLS at ingress and set `COOKIE_SECURE=true` before internet exposure.
3. **No Cloudflare / bot challenge:** Per assignment defaults, Nginx rate limits substitute for Cloudflare because no custom domain is configured; distributed multi-IP scraping, L3/L4 DDoS, and slow headless scrapers remain exposed.
4. **Shared volume for result files:** Multi-node deployments should move artifacts to object storage (S3/GCS) with short-lived pre-signed URLs issued only after ownership checks.
5. **`app.current_role` GUC & credit-column residual risk (`SEC-007`):** `app_user` can no longer modify `role`, `email`, or `password_hash` (restricted via column-level `GRANT UPDATE (credits_balance, credits_reserved, updated_at)`), **but** it still holds `UPDATE` on balance columns and sets `app.current_role` from the verified JWT. Moving balance mutations into `SECURITY DEFINER` ledger functions and admin routes onto a separate DB role pool would remove this residual risk.
6. **Captured screenshots & benchmarks:** Live alert screenshot ([alert-firing.png](alert-firing.png)), Grafana dashboard screenshot ([grafana-dashboard.png](grafana-dashboard.png)), and `k6` results ([load-test-report.md](load-test-report.md)) were captured on the local evaluation Docker host.
7. **Alertmanager receiver:** Delivers real HTTP webhooks to the local `alert-logger` container (visible via `docker compose logs alert-logger`); wire Slack/PagerDuty/email before production.
8. **No external AI provider:** Worker simulates 30–90s generation latency locally.
