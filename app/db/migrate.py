import os
from pathlib import Path

from psycopg import sql

from app.core.db import get_admin_conn
from app.core.logging import configure_logging

import logging

logger = logging.getLogger("migrate")


def run_migrations() -> None:
    migrations_dir = Path(__file__).parent / "migrations"
    files = sorted(migrations_dir.glob("*.sql"))
    if not files:
        raise RuntimeError(f"No migration files found in {migrations_dir}")

    app_pw = os.environ.get("POSTGRES_APP_PASSWORD", "change_me_app_user_pw")
    worker_pw = os.environ.get("POSTGRES_WORKER_PASSWORD", "change_me_worker_user_pw")

    with get_admin_conn() as conn:
        with conn.cursor() as cur:
            for mig in files:
                logger.info("Applying migration %s", mig.name)
                cur.execute(mig.read_text(encoding="utf-8"))

            # Safely apply passwords for non-owner runtime roles
            cur.execute(sql.SQL("ALTER ROLE app_user WITH PASSWORD {}").format(sql.Literal(app_pw)))
            cur.execute(sql.SQL("ALTER ROLE worker_user WITH PASSWORD {}").format(sql.Literal(worker_pw)))
            logger.info("Migrations complete and non-owner role credentials updated.")


if __name__ == "__main__":
    configure_logging(service="migrate")
    run_migrations()
