from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    log_level: str = "INFO"

    database_url: str = "postgresql://app_user:change_me_app_user_pw@localhost:5432/edxso"
    database_admin_url: str = "postgresql://postgres:change_me_postgres_owner@localhost:5432/edxso"
    database_worker_url: str = "postgresql://worker_user:change_me_worker_user_pw@localhost:5432/edxso"

    redis_url: str = "redis://localhost:6379/0"
    rq_queue_name: str = "generation"

    jwt_secret_key: str = "test-secret-key-for-unit-tests-only"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60

    generation_cost_credits: int = 5
    job_sleep_min_seconds: int = 30
    job_sleep_max_seconds: int = 90
    job_max_retries: int = 2
    job_stale_timeout_seconds: int = 180
    enqueue_grace_seconds: int = 30
    result_storage_dir: str = "/var/lib/edxso/results"

    reconciler_interval_seconds: int = 15

    # MUST stay disabled by default; enable only in isolated test runs.
    test_failure_switch_enabled: bool = False

    cookie_secure: bool = False
    cors_allowed_origins: str = ""

    # Seed defaults (synthetic accounts only)
    seed_alice_email: str = "alice@example.com"
    seed_alice_password: str = "change_me_alice_demo"
    seed_alice_credits: int = 100

    seed_bob_email: str = "bob@example.com"
    seed_bob_password: str = "change_me_bob_demo"
    seed_bob_credits: int = 100

    seed_admin_email: str = "admin@example.com"
    seed_admin_password: str = "change_me_admin_demo"
    seed_admin_credits: int = 500

    seed_probe_email: str = "probe@example.com"
    seed_probe_password: str = "change_me_probe_demo"
    seed_probe_credits: int = 10000


@lru_cache
def get_settings() -> Settings:
    return Settings()
