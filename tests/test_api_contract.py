from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.core.security import create_access_token
from app.main import app

client = TestClient(app)


def test_healthz_and_security_headers() -> None:
    res = client.get("/healthz")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}
    assert res.headers.get("X-Content-Type-Options") == "nosniff"
    assert res.headers.get("X-Frame-Options") == "DENY"
    assert res.headers.get("Referrer-Policy") == "no-referrer"
    assert res.headers.get("X-Request-ID")


def test_metrics_endpoint_exposes_core_series() -> None:
    res = client.get("/metrics")
    assert res.status_code == 200
    body = res.text
    assert "edxso_http_requests_total" in body
    assert "edxso_auth_failures_total" in body
    assert "edxso_queue_length" in body


def test_protected_routes_require_authentication() -> None:
    endpoints = [
        ("POST", "/api/generate", {"prompt": "test", "style_preset": "standard"}),
        ("GET", "/api/jobs", None),
        ("GET", "/api/jobs/00000000-0000-0000-0000-000000000001", None),
        ("GET", "/api/credits/balance", None),
        ("GET", "/api/credits/ledger", None),
        ("GET", "/api/admin/overview", None),
    ]
    for method, path, body in endpoints:
        res = client.request(method, path, json=body)
        assert res.status_code == 401, f"{method} {path} returned {res.status_code}"


def test_regular_user_blocked_from_admin_routes() -> None:
    token = create_access_token(
        user_id="00000000-0000-0000-0000-000000000010",
        email="alice@example.com",
        role="user",
    )
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/admin/overview", headers=headers).status_code == 403
    assert client.get("/api/admin/jobs", headers=headers).status_code == 403


def test_test_failure_switch_disabled_by_default() -> None:
    assert get_settings().test_failure_switch_enabled is False
    token = create_access_token(
        user_id="00000000-0000-0000-0000-000000000010",
        email="alice@example.com",
        role="user",
    )
    res = client.post(
        "/api/generate",
        headers={"Authorization": f"Bearer {token}", "Idempotency-Key": "switch-check-1"},
        json={"prompt": "test", "style_preset": "standard", "simulate_failure": True},
    )
    assert res.status_code == 403
    assert "disabled" in res.json()["detail"].lower()


def test_generate_requires_idempotency_key_and_valid_preset() -> None:
    token = create_access_token(
        user_id="00000000-0000-0000-0000-000000000010",
        email="alice@example.com",
        role="user",
    )
    headers = {"Authorization": f"Bearer {token}"}

    missing = client.post("/api/generate", headers=headers, json={"prompt": "hi"})
    assert missing.status_code == 400

    bad_preset = client.post(
        "/api/generate",
        headers={**headers, "Idempotency-Key": "bad-preset-1"},
        json={"prompt": "hi", "style_preset": "nonexistent"},
    )
    assert bad_preset.status_code == 400
