# Attack Surface Map

## Visual Attack Surface Map

```mermaid
flowchart TB
    Attacker["External Attacker / Scraper / Misbehaving User"]

    subgraph Edge["Public Edge (Nginx :8080)"]
        E1["/ (Static SPA)\nRisk: secrets, localhost, prompts\nControl: web/build.js CI gate"]
        E2["POST /api/auth/login\nRisk: brute force, stuffing\nControl: 10r/m burst=5, scrypt, 401 alert"]
        E3["POST /api/generate\nRisk: double-spend, abuse, failure switch\nControl: 15r/m burst=10, FOR UPDATE, idempotency, switch OFF"]
        E4["GET /api/jobs, /api/jobs/{id}/result\nRisk: IDOR, bulk scraping, path traversal\nControl: 120r/m burst=30, 404 non-owner, FORCE RLS, path resolve"]
        E5["/api/admin/*\nRisk: privilege escalation\nControl: admin JWT + column-level DB grants"]
        E6["/metrics\nRisk: telemetry disclosure\nControl: DENY ALL at Nginx"]
    end

    subgraph Internal["Internal Services & Stores"]
        I1["PostgreSQL 16\n(app_user / worker_user / postgres)"]
        I2["Redis 7 (RQ Queue)"]
        I3["Result Volume (/var/lib/edxso/results)"]
        I4["CI / Git Repo\n(Gitleaks + Trivy + pip-audit + pytest)"]
    end

    Attacker --> E1 & E2 & E3 & E4 & E5
    Attacker -.->|"Blocked 403"| E6
    E2 & E3 & E4 & E5 --> I1
    E3 --> I2
    E4 --> I3
    I4 -.->|"Guards supply chain & secrets"| Edge
```

## 1. Routes & Authorization Matrix

| Method | Path | Auth | Role | Rate Limit | Data Touched | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| `GET` | `/healthz` | None | Public | General | None | Liveness probe |
| `GET` | `/readyz` | None | Public | General | Postgres `SELECT 1`, Redis `PING` | Readiness probe |
| `GET` | `/metrics` | Blocked at Nginx | Internal only | N/A | Prometheus registry | `deny all` in Nginx |
| `POST` | `/api/auth/login` | None | Public | `10r/m`, burst `5` | `auth_lookup_user()` (`SECURITY DEFINER`) | Sets HttpOnly cookie + returns JWT |
| `POST` | `/api/auth/logout` | None | Public | General | Cookie only | Clears session cookie |
| `GET` | `/api/auth/me` | JWT / Cookie | `user`, `admin` | General | `users` (RLS self) | Returns balance & role |
| `GET` | `/api/presets` | None | Public | General | Static catalog | Returns label & price only; **no system prompts** |
| `POST` | `/api/generate` | JWT / Cookie | `user`, `admin` | `15r/m`, burst `10` | `users` (`FOR UPDATE`), `jobs`, `credit_ledger`, Redis | Requires `Idempotency-Key`; server pricing; failure switch disabled by default |
| `GET` | `/api/jobs` | JWT / Cookie | `user`, `admin` | General (`120r/m`, burst `30`) | `jobs` (RLS self) | Scoped to caller |
| `GET` | `/api/jobs/{job_id}` | JWT / Cookie | Owner or `admin` | General | `jobs` (RLS self/admin) | Non-owner returns `404` |
| `GET` | `/api/jobs/{job_id}/result` | JWT / Cookie | Owner or `admin` | General | `jobs` + `RESULT_STORAGE_DIR` | Path traversal guarded via `.name` + `.resolve()` prefix check |
| `GET` | `/api/credits/balance` | JWT / Cookie | `user`, `admin` | General | `users` (RLS self) | Available + reserved |
| `GET` | `/api/credits/ledger` | JWT / Cookie | `user`, `admin` | General | `credit_ledger` (RLS self) | Immutable history |
| `GET` | `/api/admin/overview` | JWT / Cookie | `admin` only | General | `users`, `jobs` | `403` for non-admin |
| `GET` | `/api/admin/jobs` | JWT / Cookie | `admin` only | General | `jobs`, `users` | `403` for non-admin |
| `GET` | `/api/admin/refund-preview` | JWT / Cookie | `admin` only | General | `jobs`, `credit_ledger` | Read-only preview |
| `POST` | `/api/admin/credits/adjust` | JWT / Cookie | `admin` only | General | `users`, `credit_ledger`, `audit_logs` | Audited adjustment (`%s::int`, `%s::text` cast) |

## 2. Roles & Database Identities

| Identity | Layer | Privileges | Can Bypass RLS? |
| --- | --- | --- | --- |
| `user` | App JWT | Own jobs, own result files, own credits/ledger | No |
| `admin` | App JWT | Admin overview, refund preview, audited credit adjustments | No (explicit `app.current_role = 'admin'`) |
| `app_user` | Postgres | `SELECT` on `users`; column-level `UPDATE (credits_balance, credits_reserved, updated_at)` on `users`; `jobs`, `credit_ledger`, `audit_logs` | **No** (`NOSUPERUSER NOBYPASSRLS`, cannot change `role`/`email`/`password_hash`) |
| `worker_user` | Postgres | Worker/reconciler updates on jobs, balance settlement, ledger inserts | **No** (`NOSUPERUSER NOBYPASSRLS`, scoped via role policy) |
| `postgres` | Postgres | Schema owner; used strictly by `migrate` init container | Yes (never passed to API/worker) |

## 3. Data Stores, Files & External Services

| Asset | Exposure | Key Risk | Primary Controls |
| --- | --- | --- | --- |
| PostgreSQL 16 (`pgdata`) | Internal Docker network | Cross-tenant read/write, double-spend, privilege escalation | Non-owner roles, `FORCE RLS`, column-level `UPDATE`, `CHECK >= 0`, `FOR UPDATE`, unique `(job_id, entry_type)` |
| Redis 7 (`redisdata`) | Internal Docker network | Queue loss, unauthenticated internal access | Internal network only, AOF persistence, reconciler recovers orphaned DB jobs |
| Result storage volume | Mounted in API & Worker | IDOR, path traversal | Owner check in DB before `FileResponse`, UUID filename normalization |
| Web bundle (`web/dist/`) | Public via Nginx | Leaked secrets, `localhost` URLs, hidden prompts | `web/build.js` failing CI gate, server-side catalog |
| Monitoring UIs (9090/9093/3000) | Bound to `127.0.0.1` | Info disclosure | Loopback binding, Grafana signup disabled |
| Third-party services | None in base stack | N/A | No Cloudflare/domain yet — see Nginx vs Cloudflare residual exposure in [architecture.md](architecture.md#edge-layer-decision-why-nginx-instead-of-cloudflare--bot-challenge) |
