import logging

from app.core.config import get_settings
from app.core.db import get_admin_conn
from app.core.logging import configure_logging
from app.core.security import hash_password

logger = logging.getLogger("seed")


def seed_users() -> None:
    settings = get_settings()
    accounts = [
        (settings.seed_alice_email, settings.seed_alice_password, "user", settings.seed_alice_credits),
        (settings.seed_bob_email, settings.seed_bob_password, "user", settings.seed_bob_credits),
        (settings.seed_admin_email, settings.seed_admin_password, "admin", settings.seed_admin_credits),
        (settings.seed_probe_email, settings.seed_probe_password, "user", settings.seed_probe_credits),
    ]

    with get_admin_conn() as conn:
        with conn.cursor() as cur:
            for email, password, role, initial_credits in accounts:
                cur.execute("SELECT id FROM users WHERE lower(email) = lower(%s)", (email,))
                existing = cur.fetchone()
                if existing:
                    logger.info("Seed account already exists: %s (%s)", email, role)
                    continue

                pw_hash = hash_password(password)
                cur.execute(
                    """
                    INSERT INTO users (email, password_hash, role, credits_balance, credits_reserved)
                    VALUES (%s, %s, %s, %s, 0)
                    RETURNING id
                    """,
                    (email, pw_hash, role, initial_credits),
                )
                user_id = cur.fetchone()["id"]
                cur.execute(
                    """
                    INSERT INTO credit_ledger (user_id, job_id, entry_type, amount, balance_delta, reserved_delta, note)
                    VALUES (%s, NULL, 'grant', %s, %s, 0, 'Initial synthetic seed credits')
                    """,
                    (user_id, initial_credits, initial_credits),
                )
                logger.info("Created seed account: %s (%s) with %d credits", email, role, initial_credits)


if __name__ == "__main__":
    configure_logging(service="seed")
    seed_users()
