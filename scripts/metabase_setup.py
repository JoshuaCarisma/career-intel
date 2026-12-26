"""One-time Metabase setup: admin account plus the jobintel connection (read-only user).

Run once after the first boot:  .venv/bin/python -m scripts.metabase_setup <admin-email>
The admin password is generated and saved to .env as METABASE_ADMIN_PASSWORD.
Change it in Metabase (Account settings) after first login if you like.
"""
import json
import os
import secrets
import sys
import urllib.request

from career_intel.config import ROOT  # also loads .env

BASE = "http://127.0.0.1:3000"


def call(method: str, path: str, body: dict | None = None, session: str | None = None) -> dict:
    req = urllib.request.Request(BASE + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    if session:
        req.add_header("X-Metabase-Session", session)
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def main() -> None:
    email = sys.argv[1]
    props = call("GET", "/api/session/properties")
    token = props.get("setup-token")
    if not token or props.get("has-user-setup"):
        sys.exit("Metabase is already set up; nothing to do.")

    password = secrets.token_urlsafe(18)
    result = call("POST", "/api/setup", {
        "token": token,
        "user": {"email": email, "first_name": "Career", "last_name": "Intel",
                 "password": password, "site_name": "Career intelligence"},
        "prefs": {"site_name": "Career intelligence", "site_locale": "en",
                  "allow_tracking": False},
        "database": {"engine": "postgres", "name": "jobintel", "details": {
            "host": "hive-postgres", "port": 5432, "dbname": "jobintel",
            "user": os.environ["JOBINTEL_RO_USER"],
            "password": os.environ["JOBINTEL_RO_PASSWORD"], "ssl": False}},
    })
    with open(ROOT / ".env", "a") as f:
        f.write(f"METABASE_ADMIN_EMAIL={email}\nMETABASE_ADMIN_PASSWORD={password}\n")

    session = result["id"]
    # In v0.65 the "database" field of /api/setup is ignored, so add the connection explicitly.
    dbs = call("GET", "/api/database", session=session)
    if not any(d["name"] == "jobintel" for d in dbs.get("data", dbs)):
        call("POST", "/api/database", {"engine": "postgres", "name": "jobintel", "details": {
            "host": "hive-postgres", "port": 5432, "dbname": "jobintel",
            "user": os.environ["JOBINTEL_RO_USER"],
            "password": os.environ["JOBINTEL_RO_PASSWORD"], "ssl": False}}, session=session)
    dbs = call("GET", "/api/database", session=session)
    names = [d["name"] for d in dbs.get("data", dbs)]
    print("Setup complete. Databases in Metabase:", names)


if __name__ == "__main__":
    main()
