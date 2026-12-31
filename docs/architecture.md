# Architecture Diagram & Trust Boundaries

## System Architecture with Explicit Trust Boundaries

```mermaid
flowchart LR
    subgraph TB1["Trust Boundary 1: Untrusted Internet / Client"]
        User["User Browser"]
        Probe["Playwright Synthetic Probe\n(user: probe@example.com)"]
    end

    subgraph TB2["Trust Boundary 2: Edge / DMZ"]
        Nginx["Nginx Edge Proxy :8080\n(Rate Limits · CSP · JSON Logs · Deny /metrics)"]
        Static["Web SPA (/dist)\n(No secrets · No localhost)"]
    end

    subgraph TB3["Trust Boundary 3: Application Network (Internal)"]
        API["FastAPI API :8000\n(JWT Auth · Server Pricing · app_user)"]
        Worker["RQ Worker\n(worker_user · :9101)"]
        Reconciler["Scheduled Reconciler\n(worker_user · :9102)"]
    end

    subgraph TB4["Trust Boundary 4: Data & Persistence (Internal)"]
        PG[("PostgreSQL 16\nFORCE RLS · Non-Owner Roles")]
        Redis[("Redis 7\nAOF Queue")]
        Storage[("Shared Volume\n/var/lib/edxso/results")]
    end

    subgraph TB5["Trust Boundary 5: Observability (Loopback Only)"]
        Prom["Prometheus :9090"]
        AM["Alertmanager :9093"]
        AL["Alert Logger :9099\n(Webhook Receiver)"]
        Grafana["Grafana :3000"]
    end

    User -->|"HTTP(S) · Untrusted Input"| Nginx
    Probe -->|"Every 60s · Real UI Click"| Nginx
    Nginx --> Static
    Nginx -->|"/api/* (+X-Request-ID)"| API

    API -->|"SET LOCAL app.current_user_id/role\nUPDATE credit cols only"| PG
    API -->|"RQ Enqueue"| Redis
    API -->|"Owner-checked FileResponse"| Storage

    Worker -->|"Pop Job"| Redis
    Worker -->|"WHERE status='running'\nCapture / Release"| PG
    Worker -->|"Write UUID.json"| Storage

    Reconciler -->|"Re-queue pending_enqueue\nRelease stale jobs"| PG
    Reconciler -->|"Inspect RQ State"| Redis

    Prom -->|"Scrape /metrics"| API
    Prom --> Worker & Reconciler & Probe
    Prom --> AM --> AL
    Grafana --> Prom
```

## Trust Boundary Summary
1. **Untrusted Client → Edge Proxy (TB1 → TB2):** All browser payloads, headers, and IPs are untrusted. Nginx enforces per-IP rate limits (`login`, `generate`, `api_general`), security headers (`CSP`, `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy`), and blocks `/metrics`.
2. **Edge Proxy → Application Layer (TB2 → TB3):** FastAPI authenticates via signed HS256 JWT (HttpOnly SameSite=Lax cookie or Bearer token) and keeps prompt templates and pricing rules strictly server-side (`app/services/catalog.py`).
3. **API → Data Layer (TB3 → TB4, `app_user`):** Non-owner role (`NOSUPERUSER NOBYPASSRLS`) with `FORCE ROW LEVEL SECURITY` on all 4 tenant tables and column-level `GRANT UPDATE (credits_balance, credits_reserved, updated_at) ON users` (cannot modify `role`, `email`, or `password_hash`).
4. **Worker/Reconciler → Data Layer (TB3 → TB4, `worker_user`):** Dedicated non-owner role scoped by RLS policy so `app_user` cannot assume worker privileges.
5. **Observability (TB5):** Prometheus, Alertmanager, and Grafana bind strictly to `127.0.0.1` in Compose. Alertmanager forwards firing/resolved payloads to a real webhook receiver (`alert-logger:9099` locally; Slack/PagerDuty in production).

## Edge Layer Decision: Why Nginx Instead of Cloudflare / Bot Challenge?
Per the assignment's *"Cloudflare only if you already control a domain"* rule, this stack uses **Nginx rate limits** without Cloudflare or a CAPTCHA/Turnstile bot challenge because no custom domain is attached to this local evaluation stack.

**What remains exposed without Cloudflare / a bot challenge:**
- **Distributed multi-IP scraping & credential stuffing:** Per-IP `limit_req_zone` stops single-IP bursts, not botnets rotating across hundreds of IPs.
- **L3/L4 DDoS absorption:** Nginx on a single host cannot absorb volumetric floods upstream.
- **Headless browser automation:** Without JS/Turnstile challenges or device fingerprinting, automated scrapers mimicking normal request pacing can still hit public/authenticated endpoints up to the rate limit.
- **Production upgrade path:** Put Cloudflare (or equivalent WAF/CDN) in front with bot management, per-user + per-IP rate limits, and TLS termination (`COOKIE_SECURE=true`).

## Credit Reservation State Machine

```mermaid
stateDiagram-v2
    [*] --> pending_enqueue: POST /api/generate (FOR UPDATE user row + ledger reserve)
    pending_enqueue --> queued: RQ enqueue succeeds
    pending_enqueue --> queued: Reconciler re-queues after grace window
    queued --> running: Worker picks up job
    running --> queued: Transient failure with retries_left > 0 (credit stays reserved)
    running --> succeeded: WHERE status='running' -> artifact + ledger capture (blocked if released)
    running --> failed: Final retry failed -> ledger release
    queued --> failed: Reconciler detects missing/failed RQ job -> ledger release
    running --> failed: Reconciler detects stale timeout -> ledger release (late worker blocked)
    succeeded --> [*]
    failed --> [*]
```
