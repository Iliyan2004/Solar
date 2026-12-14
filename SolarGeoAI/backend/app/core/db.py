"""Database engine and the SQL migration runner."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from backend.app.core.config import PROJECT_ROOT, get_settings

log = logging.getLogger(__name__)
MIGRATIONS_DIR = PROJECT_ROOT / "database" / "migrations"


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    return create_engine(get_settings().database_url, pool_size=10, max_overflow=10, pool_pre_ping=True, future=True)


def migrate(engine: Engine | None = None) -> list[str]:
    """Apply every database/migrations/NNN_*.sql not yet recorded. Returns applied names."""
    engine = engine or get_engine()
    applied: list[str] = []
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
            )
        )
        done = {r[0] for r in conn.execute(text("SELECT name FROM schema_migrations"))}
    for f in sorted(MIGRATIONS_DIR.glob("*.sql")):
        if f.name in done:
            continue
        sql = f.read_text(encoding="utf-8")
        with engine.begin() as conn:
            conn.exec_driver_sql(sql)
            conn.execute(text("INSERT INTO schema_migrations(name) VALUES (:n)"), {"n": f.name})
        log.info("applied migration %s", f.name)
        applied.append(f.name)
    return applied


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print("applied:", migrate() or "nothing (up to date)")
