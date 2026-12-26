"""Phase 0 check: can the program reach everything it needs?

Run:  .venv/bin/python -m scripts.check_connections
Makes no API calls that cost money; only confirms the key is present.
"""
import sys

import psycopg

from career_intel.config import anthropic_api_key, db_conninfo

ok = True

for label, ro in (("app user (read-write)", False), ("read-only user", True)):
    try:
        with psycopg.connect(db_conninfo(read_only=ro), connect_timeout=5) as conn:
            db, user = conn.execute("select current_database(), current_user").fetchone()
            print(f"OK   Postgres {label}: {user}@{db}")
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f"FAIL Postgres {label}: {e}")

# The read-only user must not be able to create tables.
try:
    with psycopg.connect(db_conninfo(read_only=True), connect_timeout=5) as conn:
        conn.execute("create table _ro_write_test (x int)")
    ok = False
    print("FAIL read-only user was able to create a table")
except psycopg.errors.InsufficientPrivilege:
    print("OK   read-only user cannot write")

try:
    key = anthropic_api_key()
    print(f"OK   Anthropic key loaded ({len(key)} chars)")
except RuntimeError as e:
    ok = False
    print(f"FAIL {e}")

sys.exit(0 if ok else 1)
