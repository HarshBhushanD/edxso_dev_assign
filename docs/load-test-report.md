# Load Test Report & Capacity Analysis

## Scenario
- **Script:** [load/generate.js](../load/generate.js) (`grafana/k6:latest` on `infra_default` Docker network)
- **Workload:** 50 concurrent virtual users (`vus: 50`, `iterations: 1`), each submitting `POST /api/generate` with a unique `Idempotency-Key` and preset `fast` (3 credits each = 150 credits total per run).
- **Host specs:** Docker Desktop (`CPUs: 12`, `Mem: 7.59 GiB / 8144470016 bytes`, Docker Engine `29.3.1`). Note: a co-located `k3d-cloudcart-*` cluster (~3.2 GiB RAM) also ran on the same VM, adding shared disk I/O contention.

## Rate-Limit Treatment Decision
Production edge rate limits are **not disabled** to inflate benchmarks. Two modes were executed:
1. **Edge Mode (`http://nginx:8080`, Nginx active):** Validates single-IP throttling (`generate_limit: 15r/m`, `burst=10`). Observed exactly **`11` accepted and `39` `HTTP 429`**.
2. **Backend Capacity Mode (`http://api:8000` inside `infra_default`):** Measures raw FastAPI + PostgreSQL + Redis queue behavior and worker drain times without single-IP edge throttling masking queue behavior.

## Results — Clean 50 Distinct Accounts (`empty queue` before each run)

To measure full queue drain time live without waiting ~50 minutes, worker sleep was temporarily set to **`1–2s` (`1.5s` avg)** strictly for the drain-time measurement (explicitly noted; production default remains `30–90s`, `60s` avg). Queue was flushed (`DEL rq:queue:generation` → `LLEN=0`) before each run.

| Field | Edge Check (Nginx `8080`) | Run 1 — Baseline (`1` Worker) | Run 2 — Tuned (`4` Workers) |
| --- | --- | --- | --- |
| Accounts | 1 shared (`loadtest@example.com`) | **50 distinct** (`loaduser1..50`) | **50 distinct** (`loaduser1..50`) |
| Starting RQ queue depth | — | **`0`** | **`0`** |
| Worker count | `1` | `1` | `4` *(only changed variable)* |
| Accepted (`200/202`) | `11` | `50` (`100%`) | `50` (`100%`) |
| Rate-limited / Failed | `39` (`HTTP 429`) | `0` (`0.00%`) | `0` (`0.00%`) |
| Throughput (`req/s`) | `47.45 req/s` | `21.22 req/s` (`10.61 jobs/s`) | `21.30 req/s` (`10.65 jobs/s`) |
| API `avg` latency | `83.29 ms` | `445.8 ms` | `407.82 ms` |
| API `p95` latency | `403.54 ms` | **`973.63 ms`** (PASS `< 2000ms`) | **`910.04 ms`** (PASS `< 2000ms`) |
| **Measured full drain time** (`1–2s` sleep) | — | **`83.9 s`** | **`17.9 s`** (**4.69× faster**) |
| Extrapolated drain @ `60s` avg job | — | `~50 min` | `~12.5 min` |

## Earlier Single-Account Runs (Honest Comparison)
In our **first** test round (all 50 VUs sharing one `loadtest@example.com` row, queue **not** emptied before Run 2):

| Run | Workers | `p95` Latency | Throughput | Outcome |
| --- | --- | --- | --- | --- |
| Single-account baseline | `1` | `1.96 s` | `19.43 req/s` | PASS |
| Single-account tuned | `4` | **`3.17 s` (worse!)** | `12.86 req/s` | **CROSSED `p95 < 2000ms`** |

**Why the earlier tuned run had worse `p95`:** All 50 VUs locked the **same user row** via `SELECT ... FOR UPDATE`, serializing all 50 transactions, while 4 active workers simultaneously hit Postgres/Redis on the shared Docker Desktop VM. Switching to **50 distinct user accounts** eliminated the artificial single-row lock bottleneck — cutting `p95` in half (`1.96s → 973.63ms` at 1 worker, **`910.04ms`** at 4 workers) and cutting full 50-job drain time from **`83.9s` → `17.9s`**.

## Post-Load Security Retest
Immediately after the load tests, the full integration test suite (`tests/test_api_contract.py`, `tests/test_credits_and_jobs.py`, `tests/test_authz_and_rls.py`) was re-run against live Postgres 16 + Redis 7 (including the new late-worker capture guard, admin credit adjustment, and `app_user` column-level `UPDATE` tests).
