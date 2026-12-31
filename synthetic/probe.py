"""
Synthetic Playwright browser check for EDXSO.

Loads the deployed frontend page, logs in as a synthetic user, clicks Generate
every minute, and verifies that a job ID is created via the real UI path.
This detects client-side API URL failures (such as hardcoded localhost) that
never reach the backend server and therefore leave API error rates flat.
"""

import json
import logging
import os
import sys
import time
import uuid
from datetime import datetime, timezone

from playwright.sync_api import sync_playwright
from prometheus_client import Counter, Gauge, start_http_server

SYNTHETIC_SUCCESS = Gauge(
    "edxso_synthetic_generate_success",
    "1 if the latest synthetic Playwright Generate check succeeded, 0 otherwise",
)
SYNTHETIC_LAST_SUCCESS_TS = Gauge(
    "edxso_synthetic_generate_last_success_timestamp_seconds",
    "Unix timestamp of the last successful synthetic Generate check",
)
SYNTHETIC_DURATION_SECONDS = Gauge(
    "edxso_synthetic_generate_duration_seconds",
    "Duration of the most recent synthetic check in seconds",
)
SYNTHETIC_RUNS_TOTAL = Counter(
    "edxso_synthetic_generate_runs_total",
    "Total synthetic Generate checks executed",
    ["outcome"],
)


class JsonHandler(logging.StreamHandler):
    def emit(self, record: logging.LogRecord) -> None:
        payload = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "service": "synthetic-probe",
            "message": record.getMessage(),
        }
        sys.stdout.write(json.dumps(payload) + "\n")
        sys.stdout.flush()


logger = logging.getLogger("synthetic-probe")
logger.setLevel(logging.INFO)
logger.addHandler(JsonHandler())


def run_once(target_url: str, email: str, password: str) -> bool:
    start = time.perf_counter()
    idem_key = f"synthetic-{uuid.uuid4()}"
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context()
            page = context.new_page()
            page.set_default_timeout(15000)

            page.goto(target_url, wait_until="networkidle")

            # Log in if login screen is visible
            if page.locator("#loginForm").is_visible():
                page.fill("#emailInput", email)
                page.fill("#passwordInput", password)
                page.click('#loginForm button[type="submit"]')
                page.locator("#appView").wait_for(state="visible", timeout=15000)

            page.fill("#promptInput", "Synthetic health generation probe")
            page.fill("#idempotencyInput", idem_key)

            with page.expect_response(
                lambda r: "/api/generate" in r.url and r.request.method == "POST",
                timeout=10000,
            ) as resp_info:
                page.click("#generateBtn")

            resp = resp_info.value
            if resp.status not in (200, 202):
                raise RuntimeError(f"Unexpected /api/generate status: {resp.status}")

            body = resp.json()
            if not body.get("job_id"):
                raise RuntimeError("Response did not include job_id")

            status_text = page.locator("#generateStatus").inner_text(timeout=5000)
            if body["job_id"] not in status_text:
                raise RuntimeError("UI did not display created job_id")

            browser.close()

        duration = time.perf_counter() - start
        SYNTHETIC_SUCCESS.set(1)
        SYNTHETIC_LAST_SUCCESS_TS.set(time.time())
        SYNTHETIC_DURATION_SECONDS.set(duration)
        SYNTHETIC_RUNS_TOTAL.labels(outcome="success").inc()
        logger.info("Synthetic check passed in %.2fs (job_id=%s)", duration, body["job_id"])
        return True
    except Exception as exc:
        duration = time.perf_counter() - start
        SYNTHETIC_SUCCESS.set(0)
        SYNTHETIC_DURATION_SECONDS.set(duration)
        SYNTHETIC_RUNS_TOTAL.labels(outcome="failure").inc()
        logger.error("Synthetic check failed in %.2fs: %s", duration, exc)
        return False


def main() -> None:
    target_url = os.environ.get("SYNTHETIC_TARGET_URL", "http://nginx:8080")
    email = os.environ.get("SYNTHETIC_USER_EMAIL", "alice@example.com")
    password = os.environ.get("SYNTHETIC_USER_PASSWORD", "change_me_alice_demo")
    interval = int(os.environ.get("SYNTHETIC_CHECK_INTERVAL_SECONDS", "60"))
    metrics_port = int(os.environ.get("SYNTHETIC_METRICS_PORT", "9103"))

    start_http_server(metrics_port)
    SYNTHETIC_SUCCESS.set(1)
    logger.info("Synthetic probe started targeting %s every %ds", target_url, interval)

    while True:
        run_once(target_url, email, password)
        time.sleep(interval)


if __name__ == "__main__":
    main()
