"""Plain-language read of each posting that scores 6+, for the daily email: what the job is, why
the candidate fits, the gap that matters, reach (would a recruiter shortlist him, judged from his actual job
titles), up to three steps to get there, and whether it leans technical or leadership. That lean plus a
randomly drawn format is the resume to send (resume_picks.py), which also gets 1-3 suggested edits.

Draws only on his resumes (resumes/inbox/*.docx), what he told the system by email and the candidate
settings; nothing about him is written here. A posting is read again when it is rescored or either changes.

    python -m career_intel.job_reads              # read postings that need it (fit 6+, last 14 days)
    python -m career_intel.job_reads --ids 2105 534
"""
import argparse
import hashlib
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

import anthropic
from pydantic import BaseModel, Field

from . import db
from .config import anthropic_api_key
from .resume_picks import pick, write_edits
from .resumes import RESUME_DIR, resumes
from .score import PRICE
from .sources import PROFILE_ADDITIONS, emailed, load_settings

log = logging.getLogger("job_reads")
MODEL = "claude-haiku-5-5"
MIN_FIT = 6
DAYS = 14


class JobRead(BaseModel):
    summary: str = Field(description="ONE plain sentence under 25 words: what the job is, day to day. No judgement of fit.")
    why_you: str = Field(description="ONE sentence under 25 words, to him as 'you': the one or two past roles from "
                                     "his resumes that line up. Only facts his resumes state.")
    gap: str = Field(description="ONE sentence under 25 words, to him as 'you': the gap that matters most for "
                                 "getting an interview.")
    reach: Literal["realistic", "stretch", "long shot"] = Field(
        description="Would a recruiter shortlist him, judged from his ACTUAL job titles and years in this specific "
                    "function, not his skills alone. realistic: his recent titles are at or just below this level in "
                    "a related function. stretch: a clear step up in level, or a function he has not held as a job "
                    "title. long shot: two or more levels up, or several years in a function he has never held.")
    reach_reason: str = Field(description="ONE short sentence naming the title or years gap.")
    actions: str = Field(description="ONE sentence under 40 words: AT MOST 3 short, concrete, doable actions that would "
                                     "make his application competitive for THIS role, most useful first, separated by "
                                     "semicolons, one period at the very end, no numbering.")
    top_move: str = Field(description="The single most useful of those actions, under 14 words.")
    emphasis: Literal["Technical", "Leadership"] = Field(
        description="Which way the job leans. Leadership: coordination, program, project, operations and quality work. "
                    "Technical: analyst, data, reporting, systems, implementation and informatics work.")


def system_prompt(res: dict[str, str], facts: list[str]) -> str:
    cand = load_settings("candidate")
    plans = json.loads(PROFILE_ADDITIONS.read_text()).get("plans", []) if PROFILE_ADDITIONS.exists() else []
    return (
        "You help the candidate decide which jobs to apply to and how to improve his odds. You get one posting at a "
        "time. Judge his background ONLY from his resumes below (one work history, told with different emphasis) and "
        "these facts.\n\nCertifications held:\n" + "\n".join(f"- {c}" for c in cand.certifications_held)
        + "\n\nNever claim or assume these:\n" + "\n".join(f"- {c}" for c in cand.credentials_never_to_claim)
        + ("\n\nPlanned, not earned (you may suggest them; never treat them as held; don't suggest other levels of "
           "the same credential):\n" + "\n".join(f"- {p['name']}" for p in plans) if plans else "")
        + ("\n\nWhat he has told you since (true, and newer than the resumes; a plan is not something he has yet):\n"
           + "\n".join(f"- {x}" for x in facts) if facts else "")
        + "\n\nTools at 'partial' level (studied or light use, not paid work): "
        + ", ".join(t.name for t in cand.tools if t.level == "partial")
        + "\n\nWrite every field to him as 'you'. Never invent experience his resumes and these facts don't state.\n\n"
        + "\n\n".join(f"=== {k} ===\n{v}" for k, v in res.items()))


def one_sentence(s: str) -> bool:
    return len(re.findall(r"[.!?](\s|$)", s.strip())) <= 1 and not re.search(r"\b1[.)]\s", s)


def todo(conn, ids, sha):
    if ids:
        where, args = "p.id = ANY(%s)", [list(ids)]
    else:
        where, args = (f"s.fit >= {MIN_FIT} AND p.first_seen >= now() - interval '{DAYS} days' AND "
                       "(j.posting_id IS NULL OR j.score_id <> s.id OR j.resumes_sha <> %s)"), [sha]
    return conn.execute(f"""
        SELECT p.id, p.title, p.company, p.description, s.id AS score_id, s.gap_summary
        FROM posting_scores s JOIN postings p ON p.id = s.posting_id AND p.filter_status = 'kept'
        LEFT JOIN job_reads j ON j.posting_id = p.id
        WHERE {where} ORDER BY s.fit DESC, p.first_seen DESC""", args).fetchall()


def run(ids=None) -> dict:
    res = resumes()
    if not res:
        log.warning("no resumes in %s; skipping", RESUME_DIR)
        return {"read": 0, "failed": 0, "cost_usd": 0}
    facts = emailed()[0]
    sha = hashlib.sha256("".join([*res.values(), *facts]).encode()).hexdigest()[:16]
    with db.connect() as conn:
        rows = todo(conn, ids, sha)
    if not rows:
        return {"read": 0, "failed": 0, "cost_usd": 0}
    system = system_prompt(res, facts)
    client = anthropic.Anthropic(api_key=anthropic_api_key(), max_retries=3)

    def read(r):
        content = (f"Title: {r['title']}\nEmployer: {r['company']}\nGaps found by the scorer: {r['gap_summary']}\n\n"
                   f"{(r['description'] or '')[:9000]}")
        spent = 0.0
        for attempt in range(3):
            try:
                msg = client.messages.parse(
                    model=MODEL, max_tokens=3000,
                    system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                    messages=[{"role": "user", "content": content}], output_format=JobRead)
            except anthropic.APIError as ex:
                log.warning("#%s: %s", r["id"], ex)
                return r, None, spent
            u = msg.usage
            spent += (u.input_tokens * PRICE["in"] + (u.cache_creation_input_tokens or 0) * PRICE["cache_write"]
                      + (u.cache_read_input_tokens or 0) * PRICE["cache_read"] + u.output_tokens * PRICE["out"]) / 1e6
            out = msg.parsed_output
            if out and all(one_sentence(getattr(out, f)) for f in ("summary", "why_you", "gap", "actions")):
                return r, out, spent
            content += "\n\n(Each of summary, why_you, gap and actions must be exactly ONE sentence.)"
        return r, out, spent  # keep the last try even if a field ran long

    done, failed, total = 0, 0, 0.0
    with ThreadPoolExecutor(6) as ex:
        results = list(ex.map(read, rows))
    with db.connect() as conn:
        for r, out, spent in results:
            total += spent
            if out is None:
                failed += 1
                continue
            conn.execute("""
                INSERT INTO job_reads (posting_id, score_id, summary, why_you, gap, reach, reach_reason, actions,
                                       top_move, resume, resumes_sha, cost_usd, model)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (posting_id) DO UPDATE SET score_id = EXCLUDED.score_id, summary = EXCLUDED.summary,
                    why_you = EXCLUDED.why_you, gap = EXCLUDED.gap, reach = EXCLUDED.reach,
                    reach_reason = EXCLUDED.reach_reason, actions = EXCLUDED.actions, top_move = EXCLUDED.top_move,
                    resume = EXCLUDED.resume, resumes_sha = EXCLUDED.resumes_sha, cost_usd = EXCLUDED.cost_usd,
                    model = EXCLUDED.model, read_at = now()""",
                (r["id"], r["score_id"], out.summary, out.why_you, out.gap, out.reach, out.reach_reason,
                 out.actions, out.top_move, pick(conn, r["id"], out.emphasis), sha, round(spent, 5), MODEL))
            done += 1
        conn.commit()
    return {"read": done, "failed": failed, "cost_usd": round(total, 4)}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-8s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", type=int, nargs="*")
    print(run(ap.parse_args().ids))
    print(write_edits())
