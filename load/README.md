# Load Testing (k6)

Run 50 concurrent users submitting generation jobs:

```powershell
# Against Nginx (with edge rate limits active — expect 429s from single IP)
k6 run -e TARGET_URL=http://127.0.0.1:8080 --summary-export load/results/run_edge.json load/generate.js

# Against API directly inside an isolated test network to measure worker/queue throughput
# (See docs/load-test-report.md for the documented rate-limit policy decision.)
k6 run -e TARGET_URL=http://127.0.0.1:8000 --summary-export load/results/run_api.json load/generate.js
```

## Rate-Limit Treatment Decision
During load testing, Nginx's per-IP `generate_limit` (`15r/m`, burst `10`) intentionally returns HTTP `429` when all 50 VUs share a single source IP (`127.0.0.1`).
We record **both** behaviors rather than silently disabling security controls:
1. **Edge test (Nginx enabled)**: proves anti-abuse rate limits shed burst traffic cleanly with JSON `429`.
2. **Backend capacity test (direct internal/dedicated rate-limit bypass header or replica config in isolated lab only)**: measures true API + Postgres lock contention + Redis queue depth + worker drain time for 50 jobs.

Never disable rate limits in production to make benchmarks look faster.
