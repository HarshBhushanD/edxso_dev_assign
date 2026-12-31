import os
import subprocess
from pathlib import Path

import jwt
import pytest

from app.core.security import create_access_token, decode_access_token, hash_password, verify_password
from app.services.catalog import get_style_preset, list_public_presets

ROOT = Path(__file__).resolve().parent.parent


def test_password_hashing_uses_salted_scrypt_and_verifies() -> None:
    h1 = hash_password("synthetic-pass-123")
    h2 = hash_password("synthetic-pass-123")
    assert h1.startswith("scrypt$")
    assert h1 != h2  # unique random salt per hash
    assert verify_password("synthetic-pass-123", h1) is True
    assert verify_password("wrong-pass", h1) is False


def test_jwt_roundtrip_and_tamper_rejection() -> None:
    token = create_access_token(user_id="user-1", email="alice@example.com", role="user")
    payload = decode_access_token(token)
    assert payload["sub"] == "user-1"
    assert payload["role"] == "user"

    # Tampering with token signature must fail verification
    parts = token.split(".")
    tampered = f"{parts[0]}.{parts[1]}.invalid_sig"
    with pytest.raises(jwt.PyJWTError):
        decode_access_token(tampered)


def test_public_presets_exclude_internal_prompts() -> None:
    public = list_public_presets()
    assert len(public) >= 3
    for item in public:
        assert "system_prompt" not in item
        assert "INTERNAL_PROMPT_" not in str(item)
        assert item["cost_credits"] > 0

    hd = get_style_preset("hd")
    assert hd is not None
    assert "INTERNAL_PROMPT_HD" in hd.system_prompt


def test_web_build_succeeds_cleanly_and_blocks_localhost() -> None:
    web_dir = ROOT / "web"
    # Clean build must succeed with exit code 0
    ok_res = subprocess.run(
        ["node", "build.js"],
        cwd=web_dir,
        env={**os.environ, "WEB_API_BASE_URL": "", "ALLOW_UNSAFE_BUNDLE": "false"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok_res.returncode == 0, ok_res.stderr

    dist_js = (web_dir / "dist" / "app.js").read_text(encoding="utf-8")
    assert "localhost" not in dist_js.lower()
    assert "127.0.0.1" not in dist_js
    assert "INTERNAL_PROMPT_" not in dist_js

    # Deliberately injecting localhost must FAIL the production build gate
    bad_res = subprocess.run(
        ["node", "build.js"],
        cwd=web_dir,
        env={**os.environ, "WEB_API_BASE_URL": "http://localhost:8000", "ALLOW_UNSAFE_BUNDLE": "false"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_res.returncode != 0
    assert "localhost" in (bad_res.stdout + bad_res.stderr).lower()

    # Restore clean dist/
    subprocess.run(
        ["node", "build.js"],
        cwd=web_dir,
        env={**os.environ, "WEB_API_BASE_URL": "", "ALLOW_UNSAFE_BUNDLE": "false"},
        check=True,
    )
