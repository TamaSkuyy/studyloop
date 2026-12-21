"""Apply pending SQL migrations. Usage: ``python -m app.migrate``.

Migrations live in ``backend/migrations/`` as ``000N_description.sql`` and are
append-only. Each file runs in one transaction together with its
``schema_migrations`` row; a session advisory lock prevents two containers from
migrating at once. The runner is idempotent and safe to rerun on every start.
"""

from __future__ import annotations

from pathlib import Path

import psycopg

from app.config import get_settings

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
ADVISORY_LOCK_KEY = 7_342_001  # arbitrary; unique to StudyLoop migrations


def migration_files(migrations_dir: Path = MIGRATIONS_DIR) -> list[Path]:
    return sorted(migrations_dir.glob("*.sql"))


def migrate(database_url: str, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply all pending migrations in order; return the versions applied."""
    applied: list[str] = []
    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (ADVISORY_LOCK_KEY,))
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version text PRIMARY KEY,
                    applied_at timestamptz NOT NULL DEFAULT now()
                )
                """
            )
            applied_versions = {
                row[0] for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
            }
            for path in migration_files(migrations_dir):
                version = path.stem
                if version in applied_versions:
                    continue
                sql = path.read_text(encoding="utf-8")
                with conn.transaction():
                    conn.execute(sql)
                    conn.execute(
                        "INSERT INTO schema_migrations (version) VALUES (%s)",
                        (version,),
                    )
                applied.append(version)
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (ADVISORY_LOCK_KEY,))
    return applied


def main() -> int:
    applied = migrate(get_settings().database_url)
    if applied:
        print("Applied migrations: " + ", ".join(applied))
    else:
        print("No pending migrations.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
