"""Load the standard names and employers into the database from the settings files.

    .venv/bin/python -m career_intel.seed

Reads settings/watch.json and settings/candidate.json (made by career_intel.sources)
and the hand-kept settings/aliases.json. Safe to run again: rows from these files
are updated in place; rows the scan discovers on its own are never touched.
"""
import json
import re

from career_intel.db import connect
from career_intel.sources import SETTINGS_DIR, load_settings


def _has(alias: str, text: str, case_sensitive: bool = False) -> bool:
    if not case_sensitive:
        alias, text = alias.lower(), text.lower()
    return re.search(rf"(?<![\w-]){re.escape(alias)}(?![\w-])", text) is not None


def _term_has(t: dict, text: str) -> bool:
    return (any(_has(a, text) for a in t["aliases"])
            or any(_has(a, text, True) for a in t.get("case_sensitive_aliases", [])))


def build_terms(watch, cand, aliases) -> list[dict]:
    held_certs = " | ".join(cand.certifications_held)
    terms = []
    for t in aliases["terms"]:
        keys = set(t["aliases"]) | {t["id"].split(":", 1)[1].replace("_", " ")}
        # held: from CandidateProfile only. Certifications match held certifications;
        # tools also match the tools list, taking its yes/partial level.
        held = "no"
        if t["kind"] == "certification" and any(_has(a, held_certs) for a in t["aliases"]):
            held = "yes"
        elif t["kind"] in ("tool", "skill"):
            levels = [tool.level for tool in cand.tools if _term_has(t, tool.name)]
            if levels:
                held = "yes" if "yes" in levels else "partial"
        # on watch list: degree buckets all are; certifications if WatchTracks lists them to log
        on_watch = t["kind"] == "degree"
        for c in watch.certifications_to_log:
            text = " ".join([c.name, *c.abbreviations])
            if (t["kind"] == "certification" or t["id"] == "tool:sql") and any(_has(k, text) for k in keys):
                on_watch = True
        terms.append({**t, "case_sensitive_aliases": t.get("case_sensitive_aliases", []),
                      "held": held, "on_watch_list": on_watch})
    return terms


def build_employers(watch, aliases) -> list[dict]:
    extra = aliases["employer_aliases"]
    expand = aliases["expand_employers"]
    rows = []
    for e in watch.employers:
        if e.name in expand:
            for sub in expand[e.name]["employers"]:
                rows.append(dict(name=sub["name"], aliases=sub["aliases"], category=e.category,
                                 status=e.status, why_it_fits=e.why_it_fits,
                                 source="aliases_file", date_added=e.date_added))
            continue
        rows.append(dict(name=e.name, aliases=extra.get(e.name, []), category=e.category,
                         status=e.status, why_it_fits=e.why_it_fits,
                         source="watch_list", date_added=e.date_added))
    for r in rows:  # the plain name always matches too
        r["aliases"] = sorted({a.lower() for a in r["aliases"]} | {r["name"].lower()})
    return rows


def seed() -> dict:
    watch, cand = load_settings("watch"), load_settings("candidate")
    aliases = json.loads((SETTINGS_DIR / "aliases.json").read_text())
    terms, employers = build_terms(watch, cand, aliases), build_employers(watch, aliases)
    with connect() as conn, conn.transaction():
        conn.execute("DELETE FROM standard_terms WHERE source = 'seed' AND NOT (id = ANY(%s))",
                     ([t["id"] for t in terms],))
        for t in terms:
            conn.execute(
                "INSERT INTO standard_terms (id, kind, name, aliases, case_sensitive_aliases, on_watch_list, held, source) "
                "VALUES (%(id)s, %(kind)s, %(name)s, %(aliases)s, %(case_sensitive_aliases)s, %(on_watch_list)s, %(held)s, 'seed') "
                "ON CONFLICT (id) DO UPDATE SET kind = EXCLUDED.kind, name = EXCLUDED.name, "
                "aliases = EXCLUDED.aliases, case_sensitive_aliases = EXCLUDED.case_sensitive_aliases, on_watch_list = EXCLUDED.on_watch_list, held = EXCLUDED.held", t)
        conn.execute("DELETE FROM employers WHERE source <> 'discovered' AND NOT (name = ANY(%s))",
                     ([e["name"] for e in employers],))
        for e in employers:
            conn.execute(
                "INSERT INTO employers (name, aliases, category, status, why_it_fits, source, date_added) "
                "VALUES (%(name)s, %(aliases)s, %(category)s, %(status)s, %(why_it_fits)s, %(source)s, %(date_added)s) "
                "ON CONFLICT (name) DO UPDATE SET aliases = EXCLUDED.aliases, category = EXCLUDED.category, "
                "status = EXCLUDED.status, why_it_fits = EXCLUDED.why_it_fits, source = EXCLUDED.source, "
                "date_added = EXCLUDED.date_added, updated_at = now()", e)
        for t in [*watch.tracks]:  # dashboard labels follow WatchTracks track names
            conn.execute("INSERT INTO track_labels (id, name) VALUES (%s, %s) "
                         "ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name", (t.id, t.name))
    unmatched = [c.name for c in watch.certifications_to_log
                 if not any(t["on_watch_list"] and any(_has(k, " ".join([c.name, *c.abbreviations]))
                            for k in set(t["aliases"]) | {t["id"].split(":", 1)[1].replace("_", " ")})
                            for t in terms)]
    return {"terms": len(terms), "employers": len(employers), "watch_certs_without_a_term": unmatched}


if __name__ == "__main__":
    print(seed())
