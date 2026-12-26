"""Settings and secrets for career_intel.

Secrets never live in code or in the crontab:
  - ~/career_intel/.env                    database users and passwords (chmod 600)
  - ~/.config/secrets/anthropic.env        ANTHROPIC_API_KEY
"""
import json
import os
import re
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
SOURCES_DIR = ROOT / "sources"
ANTHROPIC_ENV = Path.home() / ".config" / "secrets" / "anthropic.env"

load_dotenv(ROOT / ".env")
load_dotenv(ANTHROPIC_ENV)  # does not override a key already set in the environment


def _person() -> dict:
    path = ROOT / "settings" / "person.json"
    if not path.exists():
        raise RuntimeError("Copy settings/person.example.json to settings/person.json and edit it first.")
    return json.loads(path.read_text())


PERSON = _person()


def any_of(phrases: list[str]) -> re.Pattern:
    """A pattern that finds any of the phrases; an empty list finds nothing."""
    return re.compile("|".join(re.escape(p) for p in phrases) or r"(?!)", re.I)


def db_conninfo(read_only: bool = False) -> str:
    """psycopg connection string for the jobintel database."""
    prefix = "JOBINTEL_RO" if read_only else "JOBINTEL_APP"
    return (
        f"host={os.environ['PGHOST']} port={os.environ['PGPORT']} "
        f"dbname={os.environ['PGDATABASE']} "
        f"user={os.environ[prefix + '_USER']} password={os.environ[prefix + '_PASSWORD']}"
    )


def anthropic_api_key() -> str:
    key = os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        raise RuntimeError(f"ANTHROPIC_API_KEY not set; expected it in {ANTHROPIC_ENV}")
    return key
