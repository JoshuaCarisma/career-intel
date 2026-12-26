"""Database connection and migrations for the jobintel database."""
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from career_intel.config import ROOT, db_conninfo

MIGRATIONS = ROOT / "migrations"


def connect(read_only: bool = False) -> psycopg.Connection:
    return psycopg.connect(db_conninfo(read_only=read_only), row_factory=dict_row)


def migrate() -> list[str]:
    """Apply any migrations/NNN_*.sql not yet applied, each in its own transaction."""
    applied_now = []
    with connect() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations "
                     "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")
        conn.commit()
        done = {r["name"] for r in conn.execute("SELECT name FROM schema_migrations")}
        for path in sorted(MIGRATIONS.glob("[0-9][0-9][0-9]_*.sql")):
            if path.name in done:
                continue
            with conn.transaction():
                conn.execute(path.read_text())
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
            applied_now.append(path.name)
    return applied_now


if __name__ == "__main__":
    print("applied:", migrate() or "nothing new")
