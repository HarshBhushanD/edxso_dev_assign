"""
Demo scraping script for rate-limit before/after evidence.

Supports both:
  - login: rapid invalid POST /api/auth/login attempts
  - jobs:  authenticated bulk GET /api/jobs scraping bursts
  - all:   runs both checks

Usage:
  python scripts/scrape_demo.py --base-url http://127.0.0.1:8080 --count 30 --mode login
  python scripts/scrape_demo.py --base-url http://127.0.0.1:8080 --count 60 --mode jobs --email user@example.com --password pw
"""

import argparse
import collections
import json
import time
import urllib.error
import urllib.request


def http_req(url: str, method: str = "GET", body: dict | None = None, headers: dict | None = None) -> tuple[int, str]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return int(resp.status), resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read().decode("utf-8", errors="replace")
    except Exception:
        return 0, ""


def run_login_burst(base_url: str, count: int) -> None:
    counts: collections.Counter[int] = collections.Counter()
    start = time.perf_counter()
    for i in range(count):
        status, _ = http_req(
            f"{base_url}/api/auth/login",
            method="POST",
            body={"email": "alice@example.com", "password": f"wrong-pass-{i}"},
        )
        counts[status] += 1
    elapsed = time.perf_counter() - start
    print(f"[login] Sent {count} rapid login requests to {base_url} in {elapsed:.2f}s")
    for code, total in sorted(counts.items()):
        print(f"  HTTP {code}: {total}")


def run_jobs_bulk_read(base_url: str, count: int, email: str, password: str) -> None:
    status, body = http_req(
        f"{base_url}/api/auth/login",
        method="POST",
        body={"email": email, "password": password},
    )
    if status != 200:
        print(f"[jobs] Login failed with HTTP {status}; skipping bulk read")
        return
    token = json.loads(body)["access_token"]
    counts: collections.Counter[int] = collections.Counter()
    start = time.perf_counter()
    for _ in range(count):
        code, _ = http_req(
            f"{base_url}/api/jobs",
            method="GET",
            headers={"Authorization": f"Bearer {token}"},
        )
        counts[code] += 1
    elapsed = time.perf_counter() - start
    print(f"[jobs] Sent {count} rapid GET /api/jobs requests to {base_url} in {elapsed:.2f}s")
    for code, total in sorted(counts.items()):
        print(f"  HTTP {code}: {total}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--mode", choices=["login", "jobs", "all"], default="login")
    parser.add_argument("--email", default="")
    parser.add_argument("--password", default="")
    args = parser.parse_args()

    if args.mode in ("login", "all"):
        run_login_burst(args.base_url, args.count)
    if args.mode in ("jobs", "all"):
        if not args.email or not args.password:
            print("[jobs] --email and --password are required for bulk job read mode")
            return
        run_jobs_bulk_read(args.base_url, args.count, args.email, args.password)


if __name__ == "__main__":
    main()
