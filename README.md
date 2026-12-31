# EDXSO DevSecOps Assignment

[![CI & Security Gates](https://github.com/HarshBhushanD/edxso_dev_assign/actions/workflows/ci.yml/badge.svg)](https://github.com/HarshBhushanD/edxso_dev_assign/actions/workflows/ci.yml)

A reproducible DevSecOps reference stack for asynchronous job generation featuring **idempotent credit accounting**, **PostgreSQL Row Level Security (RLS)**, **edge rate limiting**, **synthetic end-to-end browser monitoring**, **blocking security CI gates**, **live k6 load testing**, and **incident response documentation**.

> **Latest verified CI run (5/5 green):** [Run #52989393864](https://github.com/HarshBhushanD/edxso_dev_assign/actions/runs/52989393864) — Gitleaks, Frontend Build & Localhost Gate, Unit/Credit/Authz/RLS Tests, `pip-audit`, and Trivy Image Scan.

---

## Architecture Overview

```mermaid
flowchart LR
    User["Browser / Playwright Probe"] -->|":8080"| Nginx["Nginx Edge Proxy\n(Rate Limits · CSP · JSON Logs)"]
    Nginx --> Static["Web SPA\n(No secrets · No localhost)"]
    Nginx -->|"/api/* (+X-Request-ID)"| API["FastAPI API\n(role: app_user, NOBYPASSRLS)"]
    API --> PG[("PostgreSQL 16\nFORCE RLS")]
    API --> Redis[("Redis 7\nAOF Queue")]
    Worker["RQ Worker\n(role: worker_user)"] --> Redis
    Worker --> PG
    Reconciler["Reconciler\n(role: worker_user)"] --> PG
    Reconciler --> Redis
    Prom["Prometheus"] --> API & Worker & Reconciler & Probe["Playwright Probe"]
    Prom --> AM["Alertmanager"]
    Grafana["Grafana"] --> Prom
```

See [docs/architecture.md](docs/architecture.md) for trust boundaries and the credit reservation state machine.

---

## Stack & Decisions

| Layer | Choice | Key Security / Reliability Controls |
| --- | --- | --- |
| API | FastAPI (Python 3.12) | Scrypt password hashing, HS256 JWT (HttpOnly cookie / Bearer), `X-Request-ID`, `user_id`, `job_id` in structured JSON logs, non-root container |
| Worker & Reconciler | Redis 7 (AOF) + RQ | 30–90s job duration, capture on success, release on final failed retry, reconciler re-queues `pending_enqueue` & releases stale/abandoned reservations |
| Database | PostgreSQL 16 | Non-owner roles (`app_user`, `worker_user` with `NOBYPASSRLS`), `FORCE ROW LEVEL SECURITY` on all 4 tenant tables, `SELECT ... FOR UPDATE` balance locking, unique `(job_id, entry_type)` credit ledger |
| Frontend | Single-page HTML/CSS/JS | Relative `/api/` calls, server-side prompts & pricing, `web/build.js` gate fails build on `localhost`, loopback IPs, internal URLs, prompts, or secret markers |
| Edge | Nginx 1.27 | Per-IP rate limits (`login`: `10r/m burst=5`, `generate`: `15r/m burst=10`, general: `120r/m burst=30`), `/metrics` denied externally, CSP & deduplicated security headers, JSON access logs |
| Observability | Prometheus, Alertmanager, Grafana, Playwright | 6 alert rules (synthetic Generate check 2m, high job failure rate, missing worker heartbeat, queue backlog, repeated 401/403, abnormal request volume) |
| Testing | `pytest`, `k6`, Playwright | Unit, API contract, concurrency, idempotency, and reconciler integration, cross-tenant RLS, synthetic E2E browser probe |
| CI Security | GitHub Actions, Gitleaks, `pip-audit`, Trivy | Blocks on secrets, critical fixable CVEs, `localhost` bundle leakage, and failed authz/RLS/credit tests; warns on lower severities |

---

## Quick Start (Fresh Clone)

```bash
git clone https://github.com/HarshBhushanD/edxso_dev_assign.git
cd edxso_dev_assign
cp .env.example .env
# Edit .env before any non-local deployment (never commit .env).

# 1. Start core stack + Postgres + Redis + Nginx + Prometheus + Grafana + Alertmanager
docker compose --env-file .env -f infra/docker-compose.yml up -d --build

# 2. Include the Playwright synthetic Generate probe (runs every 60s)
docker compose --env-file .env -f infra/docker-compose.yml --profile synthetic up -d --build
```

*(If your environment uses standalone Compose v2, replace `docker compose` with `docker-compose`.)*

### Local Endpoints

| Service | URL | Notes |
| --- | --- | --- |
| Web Console & API (Nginx) | `http://localhost:8080` | Public edge proxy (`/metrics` blocked with `403`) |
| Health Check | `http://localhost:8080/healthz` | Returns `{"status":"ok"}` |
| Prometheus & Alerts | `http://127.0.0.1:9090/alerts` | Bound to loopback only |
| Alertmanager | `http://127.0.0.1:9093` | Bound to loopback only |
| Grafana | `http://127.0.0.1:3000` | Credentials from `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD` in `.env` |

### Synthetic Seeded Accounts

Seeded idempotently on startup by `app/db/seed.py` using `.env` variables:

| Account | Role | Password Env Variable | Credits Env Variable |
| --- | --- | --- | --- |
| `alice@example.com` | `user` | `SEED_ALICE_PASSWORD` | `SEED_ALICE_CREDITS` |
| `bob@example.com` | `user` | `SEED_BOB_PASSWORD` | `SEED_BOB_CREDITS` |
| `admin@example.com` | `admin` | `SEED_ADMIN_PASSWORD` | `SEED_ADMIN_CREDITS` |

Keep `SYNTHETIC_USER_PASSWORD` matched to the seeded `alice@example.com` password so the Playwright probe can sign in.

---

## Verified Highlights & Live Evidence

### 1. Synthetic Incident Alert Drill (`SEC-001`)
When the frontend bundle was deliberately built with `WEB_API_BASE_URL=http://localhost:9999`:
- **`SyntheticGenerateCheckFailing`** fired (`severity: critical`, `activeAt: 2026-12-31T14:47:03Z`, `value: 0`) within ~3 minutes.
- Backend HTTP **5xx error rate stayed flat at `0`**, proving server-side error rates alone miss client-side `localhost` regressions.
- `web/build.js` blocks any production build containing `localhost` (exit code `1`).

![SyntheticGenerateCheckFailing firing in Prometheus](docs/alert-firing.png)

![EDXSO Grafana Overview Dashboard](docs/grafana-dashboard.png)

### 2. Rate-Limit Before / After (`SEC-002`)
`scripts/scrape_demo.py` against rapid login bursts and bulk-read `/api/jobs` scraping:

| Test | Direct API (`http://api:8000`) | Through Nginx (`http://nginx:8080`) |
| --- | --- | --- |
| Login burst (`30` reqs) | `HTTP 401: 30` (`3.98s`) | `HTTP 401: 6`, **`HTTP 429: 24`** (`0.94s`) |
| Bulk `GET /api/jobs` (`60` reqs) | `HTTP 200: 60` (`1.39s`) | `HTTP 200: 32`, **`HTTP 429: 28`** (`0.83s`) |

### 3. Live `FORCE RLS` & Test Suite (`SEC-003`)
- `scripts/verify_rls.sql` on Postgres 16 confirmed `app_user` & `worker_user` have `rolbypassrls = f`, all 4 tenant tables have `rls_enabled = t` and `rls_forced = t`, `app_user` sees **`0` rows** without context, and `UPDATE` on `users` is restricted to credit columns (`credits_balance`, `credits_reserved`, `updated_at`).
- **20/20 `pytest` tests passing** (`4/4` host unit & bundle gate tests + `16/16` live Postgres/Redis integration tests covering idempotency, concurrent `FOR UPDATE`, retry/capture once, failure release, late-worker capture block, admin credit adjustment, reconciler recovery, authz, `FORCE RLS`, and role-update privilege restriction).

### 4. Real Issues Found & Fixed
- **`SEC-004` (Low):** Deduplicated Nginx security headers via `proxy_hide_header`.
- **`SEC-005` (Medium):** Fixed FastAPI `request.state` log correlation (`request_id`, `job_id`, `user_id`).
- **`SEC-006` (Medium):** Made worker Prometheus heartbeat update independently of Redis timeouts.
- **`SEC-009` (Critical):** Trivy caught `PyJWT 2.10.1` (`CVE-2026-102268`); upgraded to `PyJWT==2.14.0`.
- **`SEC-010` (Critical):** Replaced exposed values in `.env.example` with placeholders, removed `^\.env\.example$` from `.gitleaks.toml`, and purged history.
- **`SEC-011` (High):** Blocked late-worker credit capture after reconciler release (`WHERE status = 'running'` + release/refund check).
- **`SEC-012` (Medium):** Fixed admin credit adjustment `jsonb_build_object` parameter casts (`%s::int`, `%s::text`).

### 5. Live `k6` 50-VU Load Test Summary (50 Distinct Users, Empty Queue)
Host: **12 vCPU / 7.59 GiB RAM / Docker Engine 29.3.1**. Full analysis (including honest comparison against the earlier single-account run where `4w` had worse `p95=3.17s`) in [docs/load-test-report.md](docs/load-test-report.md).

| Run | Target | Workers | Accepted | `429` / Failed | Throughput | `p95` Latency | Measured Drain (`1–2s` sleep) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Edge check | `http://nginx:8080` | `1` | `11` | `39` (`429`) | `47.45 req/s` | `403.54 ms` | — |
| Clean baseline | `http://api:8000` | `1` | `50` (`100%`) | `0` | `21.22 req/s` | **`973.63 ms`** | **`83.9 s`** |
| Clean tuned (`4w`) | `http://api:8000` | `4` | `50` (`100%`) | `0` | `21.30 req/s` | **`910.04 ms`** | **`17.9 s` (4.69× faster)** |

---

## CI Security Gates

Workflow: [.github/workflows/ci.yml](.github/workflows/ci.yml)

| Job | Policy | Tool |
| --- | --- | --- |
| Gitleaks Secret Scan | **Blocking** | `zricethezav/gitleaks:latest` (`.gitleaks.toml`, full history) |
| Frontend Build & Localhost Gate | **Blocking** | `node web/build.js` |
| Unit, Credit, Authz & RLS Tests | **Blocking** | `pytest -v` (Postgres 16 + Redis 7 services) |
| Trivy Image Scan (API & Worker) | **Blocking** on `CRITICAL` fixable; warns on lower | `aquasec/trivy:latest` |
| `pip-audit` Dependency Scan | **Warn** + JSON report artifact | `pip-audit` |

---

## Repository Structure

```text
app/                 FastAPI API, Postgres RLS migrations, seed, billing & queue services
worker/              RQ worker, heartbeat exporter, scheduled reconciler
web/                 Single-page frontend + build.js localhost/secret gate
synthetic/           Playwright synthetic browser probe + Prometheus exporter
infra/               Docker Compose, Nginx, Prometheus, Alertmanager, Grafana
tests/               pytest unit, API contract, credit ledger, authz & FORCE RLS tests
load/                k6 50-VU load test script & rate-limit policy
scripts/             RLS check SQL, refund SQL, scrape demo, alert drill, history scan
docs/                Architecture, attack surface, findings, postmortem, refund plan, runbooks
.github/workflows/   GitHub Actions CI & security gates
```

---

## Common Verification Commands

```powershell
# Build frontend & verify localhost security gate
Push-Location web; node build.js; Pop-Location

# Run unit + bundle gate tests (no DB required)
pytest tests/test_security_and_bundle.py -v

# Verify FORCE RLS in running Postgres container
Get-Content scripts/verify_rls.sql -Raw | docker compose --env-file .env -f infra/docker-compose.yml exec -T postgres psql -U postgres -d edxso

# Trigger synthetic alert drill (breaks frontend API to http://localhost:9999)
powershell -ExecutionPolicy Bypass -File scripts/break_frontend_test.ps1
# Restore healthy frontend afterward:
powershell -ExecutionPolicy Bypass -File scripts/break_frontend_test.ps1 -Restore

# Scan full Git history for secrets
docker run --rm -v ${PWD}:/repo zricethezav/gitleaks:latest detect --source=/repo --config=/repo/.gitleaks.toml --verbose --redact
```

---

## Documentation

| Document | Contents |
| --- | --- |
| [docs/architecture.md](docs/architecture.md) | System diagram, trust boundaries, credit state machine |
| [docs/attack-surface.md](docs/attack-surface.md) | Route/role/DB/file matrix & top attack scenarios |
| [docs/findings.md](docs/findings.md) | Security findings register (`SEC-001`–`SEC-009`) with live before/after proof |
| [docs/postmortem.md](docs/postmortem.md) | Blameless postmortem, detection gap, timeline, 7 action items, brief assumption |
| [docs/refund-plan.md](docs/refund-plan.md) | Idempotent refund plan for the `10:20–14:10` window & user comms template |
| [docs/risk-heatmap.md](docs/risk-heatmap.md) | Before/after risk scoring matrix |
| [docs/load-test-report.md](docs/load-test-report.md) | Live `k6` results, rate-limit decision, bottleneck analysis |
| [docs/runbooks.md](docs/runbooks.md) | Setup, deploy, rollback, 6-phase incident response, known limitations |
| [AI_USAGE.md](AI_USAGE.md) | AI assistant usage log and verification policy |

---

## Key Known Limitations

- Local Docker Compose runs HTTP on `:8080` (`COOKIE_SECURE=false`); put TLS termination in front and set `COOKIE_SECURE=true` before internet exposure.
- Single-node Compose setup and local Docker volume for result files; production should use managed Postgres/Redis and object storage with short-lived pre-signed URLs.
- Alertmanager uses a local loopback webhook placeholder so Compose boots without external Slack/PagerDuty secrets.
- Full list and residual risks (`SEC-007`, `SEC-008`) are documented in [docs/runbooks.md](docs/runbooks.md#5-known-limitations).
