"""The information banks: everything the system may say about the candidate, as one block of text.

    python -m career_intel.banks            # list learned entries
    python -m career_intel.banks questions  # the question bank, for working on the resumes; not part of the emails
    python -m career_intel.banks todo       # his resume to-do list
    python -m career_intel.banks export     # learned entries -> banks/additions.md, for the next bank update

Files: profile, resumes, resume rules, cover letter voice, best lines (see banks/README.md). Table bank_entries: what he adds by email.
"""
import hashlib
import json
import sys

from psycopg.types.json import Jsonb

from . import db
from .config import ROOT
from .docx_md import docx_to_markdown
from .resumes import resumes
from .sources import PROFILE_ADDITIONS, find_source, read_source

RULES = [ROOT / "banks" / f for f in ("ResumeRules.md", "CoverLetterVoice.md", "TailoringRules.md")]  # whichever exist
BEST_LINES = ROOT / "banks" / "BestLines.md"


def entries(conn, *status):
    return conn.execute("SELECT * FROM bank_entries WHERE status = ANY(%s) ORDER BY id", (list(status),)).fetchall()


def questions(conn):
    return [r for r in entries(conn, "open") if r["kind"] == "question"]


def todos(conn):
    return [r for r in entries(conn, "open") if r["kind"] == "todo"]


def add_todo(conn, text, message_id=None) -> dict:
    same = conn.execute("SELECT * FROM bank_entries WHERE kind = 'todo' AND status = 'open' AND lower(text) = lower(%s)", (text,)).fetchone()
    return same or conn.execute("INSERT INTO bank_entries (kind, text, status, message_id) VALUES ('todo',%s,'open',%s) RETURNING *",
                                (text, message_id)).fetchone()


def close_todos(conn, ids, status) -> list[dict]:
    """status: 'done', or 'dropped' when he takes an item off the list."""
    return conn.execute("UPDATE bank_entries SET status = %s, decided_at = now() WHERE id = ANY(%s) AND kind = 'todo' "
                        "AND status = 'open' RETURNING *", (status, list(ids))).fetchall()


def additions() -> str:
    d = json.loads(PROFILE_ADDITIONS.read_text()) if PROFILE_ADDITIONS.exists() else {}
    return "\n".join([f"- Has: {t['name']} ({t['note']})" for t in d.get("tools", [])]
                     + [f"- Planned, not earned, never claim: {t['name']}" for t in d.get("plans", [])])


def knowledge(conn) -> tuple[str, str]:
    """(text for the model, short hash of it)."""
    learned = entries(conn, "active")
    parts = ["=== CANDIDATE PROFILE ===\n" + read_source(find_source("CandidateProfile")),
             "=== CONFIRMED BY HIM SINCE THE PROFILE WAS WRITTEN ===\n" + additions(),
             "=== TAILORING RULES ===\n" + "\n\n".join(p.read_text() for p in RULES if p.exists())]
    if BEST_LINES.exists():
        parts.append("=== BEST LINES (his strongest material, to draw on; never use what is marked confirm) ===\n" + BEST_LINES.read_text())
    parts += [f"=== RESUME: {k} ===\n{v}" for k, v in resumes().items()]
    parts.append("=== CONFIRMED BANK ENTRIES (newest information; they win over the files above) ===\n"
                 + ("\n".join(f"B{r['id']} [{r['kind']}] {r['text']}" for r in learned) or "none yet"))
    text = "\n\n".join(parts)
    return text, hashlib.sha256(text.encode()).hexdigest()[:16]


def add(conn, kind, text, message_id=None, answers=None, holds=()) -> dict:
    """What he says about himself is used at once and shown back to him; questions stay open for resume work."""
    status = "open" if kind == "question" else "active"
    same = conn.execute("SELECT * FROM bank_entries WHERE lower(text) = lower(%s) AND status <> 'dropped' AND kind <> 'todo'", (text,)).fetchone()
    if same:
        return same
    row = conn.execute("INSERT INTO bank_entries (kind, text, status, message_id, answers, holds) VALUES (%s,%s,%s,%s,%s,%s) "
                       "RETURNING *", (kind, text, status, message_id, answers, Jsonb(list(holds)))).fetchone()
    if answers:
        conn.execute("UPDATE bank_entries SET status = 'answered', decided_at = now() WHERE id = %s AND kind = 'question'", (answers,))
    return row


def drop(conn, ids) -> list[dict]:
    return conn.execute("UPDATE bank_entries SET status = 'dropped', decided_at = now() WHERE id = ANY(%s) AND kind <> 'question' "
                        "AND status = 'active' RETURNING *", (list(ids),)).fetchall()


def main():
    with db.connect() as conn:
        rows = {"questions": questions, "todo": todos}.get("".join(sys.argv[1:]), lambda c: entries(c, "active"))(conn)
        if sys.argv[1:] == ["export"]:
            out = ROOT / "banks" / "additions.md"
            out.write_text("# Additions since the last bank update\n\n"
                           + "\n".join(f"- B{r['id']} ({r['kind']}, {r['created_at']:%b %-d, %Y}): {r['text']}"
                                       for r in rows if r["status"] == "active") + "\n")
            print(out)
        else:
            for r in rows:
                print(f"{'T' if r['kind'] == 'todo' else 'B'}{r['id']:<4}{r['status']:9}{r['kind']:11}{r['text']}")


if __name__ == "__main__":
    main()
