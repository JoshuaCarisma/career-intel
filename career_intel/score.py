"""Score kept postings with Claude Haiku: fit, seniority, gaps, automation risk, requirements.

    .venv/bin/python -m career_intel.score               # score everything waiting (up to --limit)
    .venv/bin/python -m career_intel.score --limit 5     # a small test
    .venv/bin/python -m career_intel.score --ids 12 40   # specific postings (rescored)
    .venv/bin/python -m career_intel.score --batch       # half price via the Batches API (nightly run)

--batch sends every waiting posting as one Message Batch (50% off, same model and prompt) and
waits for it. The batch id is kept in logs/score_batch.json, so if the wait times out or the
process dies, the next run collects that batch before sending a new one. Any posting the batch
could not score is retried right away with a normal call.

Each call returns a fixed structure, so there is no broken JSON to skip. A failed call is
retried once, then stored as failed (it is tried again on the next run). The whole
CandidateProfile, his resumes and what he has told the system by email go into a cached
system prompt, so each posting costs little extra.

Held certifications and tools are not left to the AI: when a requirement maps to a
standard name, "meets" comes from the held level in standard_terms (which comes from
CandidateProfile, plus tools he confirmed by email). Certifications come from the profile
only. That is what keeps a Green Belt from ever counting as held.
"""
import argparse
import json
import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Literal

import anthropic
from pydantic import BaseModel, Field

from career_intel.config import PERSON, ROOT, anthropic_api_key
from career_intel.db import connect
from career_intel.schemas import HeldTool
from career_intel.seed import _has, _term_has
from career_intel.resumes import resumes
from career_intel.sources import PROFILE_ADDITIONS, emailed, find_source, load_settings, read_source

log = logging.getLogger("score")

MODEL = "claude-haiku-5-5"
PROMPT_VERSION = "p3.3"  # p3.3: resumes and emailed facts added; p3.2: healthcare scope cap; p3.1: first version
STILL_GOOD = ("p3.2", "p3.3")   # postings scored with these are not scored again
EFFORT = "medium"
WORKERS = 4
DEFAULT_LIMIT = 400              # most postings scored in one run
RESCORE_MIN_FIT, RESCORE_DAYS = 4, 30   # when he confirms a tool or license, jobs asking for it are scored again
TITLE_ONLY_AFTER_DAYS = 3        # wait this long for a description before scoring on the title alone
MAX_DESCRIPTION_CHARS = 15000
# Haiku 5.5, per million tokens (prompts under 100K): input, cache write, cache read, output
PRICE = {"in": 0.10, "cache_write": 0.125, "cache_read": 0.01, "out": 0.50}
BATCH_DISCOUNT = 0.5             # Batches API: half price on all tokens
BATCH_POLL_SECONDS = 30
BATCH_MAX_WAIT_MINUTES = 150     # give up waiting after this; the next run collects it
BATCH_STATE = ROOT / "logs" / "score_batch.json"
MAX_TOKENS = 8000

SENIORITY = Literal["entry", "coordinator", "analyst_specialist", "senior", "lead_manager", "director_plus"]


class Requirement(BaseModel):
    kind: Literal["certification", "degree", "license", "tool", "skill", "years_experience", "other"]
    name: str = Field(description="One item only, by its common standard name, e.g. 'Lean Six Sigma Green Belt', 'SQL', 'Epic', "
                                  "'Bachelor's degree', 'RN license', 'HEDIS', 'Process improvement'. For years "
                                  "of experience, name the area, e.g. 'Healthcare operations experience'. A list such as "
                                  "'Microsoft Office (Word, Excel, Outlook)' becomes one requirement per product.")
    as_written: str = Field(description="The posting's own words for it, at most 20 words")
    importance: Literal["required", "preferred"] = Field(
        description="'preferred' for preferred, desired, nice-to-have or a plus; otherwise 'required'")
    meets: Literal["yes", "partial", "no"] = Field(description="Whether the candidate meets it, judged from his profile")
    issuer: str = Field(description="For certifications, the issuer the posting names (e.g. IASSC, ASQ); else ''")
    degree_bucket: Literal["analytics", "health_informatics", "information_systems", "mba_mha",
                           "masters_unspecified", "none"] = Field(
        description="Master's degrees only: analytics/data science; health informatics; information "
                    "systems/IT; MBA, MHA or healthcare administration; 'masters_unspecified' for a "
                    "master's with no field. 'none' for anything else, including bachelor's degrees.")
    years: int | None = Field(description="Number of years, for years_experience only; else null")


class PostingScore(BaseModel):
    fit: int = Field(description="Fit 1-10, by the rubric")
    fit_reason: str = Field(description="One or two sentences on why this score")
    seniority: SENIORITY = Field(description="The role's real level from its duties and requirements, not its title")
    gap_summary: str = Field(description="One line: the requirements the candidate lacks that matter most, or 'No real gaps'")
    automation_risk: Literal["low", "medium", "high"] = Field(
        description="How much of this role's core work AI and automation could take over in the next 3-5 years")
    automation_reason: str = Field(description="One short sentence")
    best_track: str = Field(description="The id of the watch track this role fits best, or 'none'")
    requirements: list[Requirement] = Field(
        description="Every certification, degree, license, tool or system, substantive skill and years-of-"
                    "experience requirement the posting names. Leave out generic soft skills "
                    "(communication, teamwork, attention to detail).")


RUBRIC = """\
Fit scale (1-10), judged against the candidate's profile and career direction:
- 9-10: a strong match. He meets every required item, the level is right (coordinator to manager), and it is in his direction.
- 7-8: a good fit. At most one minor gap, or only preferred items missing. 7 is the "good fit" line.
- 5-6: plausible. One real required gap, or a level or domain stretch.
- 3-4: weak. Several required gaps, or mostly outside his direction.
- 1-2: wrong field, wrong level (far above or below), or blocked outright.
Target industries: {industries}. A role outside them scores at most 6, however well the
duties match; closely adjacent employers count as inside.
Blockers that cap fit at 2: a required clinical license (RN, LPN, LCSW and the like), a role below coordinator level,
or on-site work outside the {home} area. Model-building roles (machine learning engineer, data scientist) and
software engineering cap at 3.
Required items weigh much more than preferred ones. Do not count a certification or credential he does not hold as
met, even if it looks close.
Judge from the posting as written; do not assume duties or requirements it does not state."""


def additions() -> list[dict]:
    return json.loads(PROFILE_ADDITIONS.read_text()).get("tools", []) if PROFILE_ADDITIONS.exists() else []


def build_system(watch, cand, profile_md: str, res: dict[str, str], facts: list[str]) -> list[dict]:
    tracks = "\n".join(f"- {t.id}: {t.name} ({t.type}). Titles: {', '.join(t.title_keywords[:12])}"
                       for t in watch.tracks)
    held = "\n".join(f"- {c}" for c in cand.certifications_held)
    never = "\n".join(f"- {c}" for c in cand.credentials_never_to_claim)
    added = "\n".join(f"- {t['name']}: {t['note']}" for t in additions())
    rubric = RUBRIC.replace("{home}", PERSON["home_city"]).replace("{industries}", "; ".join(watch.scope.industries_in_priority_order))
    text = f"""You score job postings for the candidate's career intelligence scan. For each posting you
return a fixed structure: fit, real seniority, a one-line gap summary, automation risk, the best watch
track, and every requirement the posting names with whether he meets it.

{rubric}

Watch tracks (use the id for best_track):
{tracks}

Certifications he holds (only these):
{held}

Never treat as held:
{never}

Confirmed by the candidate but not yet in the profile document (treat as held):
{added or "- none"}

What he has told the system since (true, and newer than everything below; a plan is not something he has yet):
{chr(10).join(f"- {x}" for x in facts) or "- none"}

His full candidate profile and his current resumes follow. Use them as the facts about him; they are not part
of any posting. The resumes tell one work history in different versions: judge him on all of them and the profile
together. Something a version leaves out is not a gap if it appears anywhere here.
<candidate_profile>
{profile_md}
</candidate_profile>
{chr(10).join(f'<resume version="{k}">{chr(10)}{v}</resume>' for k, v in res.items())}"""
    return [{"type": "text", "text": text, "cache_control": {"type": "ephemeral"}}]


def posting_message(p: dict, title_only: bool) -> str:
    pay = ""
    if p["salary_min"] or p["salary_max"]:
        pay = f"\nPay: {p['salary_min'] or '?'}-{p['salary_max'] or '?'} {p['salary_interval'] or ''}"
    body = ("(No description was available. Score from the title and company alone, and say so in "
            "fit_reason; list only requirements the title itself implies.)" if title_only
            else (p["description"] or "")[:MAX_DESCRIPTION_CHARS])
    return (f"<posting>\nTitle: {p['title']}\nCompany: {p['company'] or 'unknown'}\n"
            f"Location: {p['location'] or 'unknown'} (remote: {p['is_remote']})"
            f"{pay}\nFound by tracks: {', '.join(p['tracks']) or 'exploration'}\n\n{body}\n</posting>")


def call_claude(client, system, p: dict, title_only: bool):
    """One posting -> (PostingScore | None, usage dict, error str). Retries once on any failure."""
    err = ""
    for attempt in (1, 2):
        try:
            r = client.messages.parse(
                model=MODEL, max_tokens=MAX_TOKENS, system=system,
                output_config={"effort": EFFORT},
                messages=[{"role": "user", "content": posting_message(p, title_only)}],
                output_format=PostingScore,
            )
            usage = usage_of(r)
            if r.stop_reason == "end_turn" and r.parsed_output is not None:
                return r.parsed_output, usage, ""
            err = f"stopped with '{r.stop_reason}'"
        except Exception as e:  # API, network or validation error
            err = f"{type(e).__name__}: {e}"[:500]
            usage = {}
        if attempt == 1:
            time.sleep(3)
    return None, usage, err


def usage_of(msg) -> dict:
    u = msg.usage
    return dict(input_tokens=u.input_tokens, output_tokens=u.output_tokens,
                cache_read_tokens=u.cache_read_input_tokens or 0,
                cache_write_tokens=u.cache_creation_input_tokens or 0)


def cost(u: dict) -> float:
    full = (u.get("input_tokens", 0) * PRICE["in"] + u.get("cache_write_tokens", 0) * PRICE["cache_write"]
            + u.get("cache_read_tokens", 0) * PRICE["cache_read"] + u.get("output_tokens", 0) * PRICE["out"]) / 1e6
    return full * (BATCH_DISCOUNT if u.get("batch") else 1)


# ── batch mode ───────────────────────────────────────────────────────────────
def batch_request(system, p: dict, title_only: bool) -> dict:
    return {"custom_id": f"p{p['id']}",
            "params": {"model": MODEL, "max_tokens": MAX_TOKENS, "system": system,
                       "output_config": {"effort": EFFORT,
                                         "format": {"type": "json_schema",
                                                    "schema": anthropic.transform_schema(PostingScore)}},
                       "messages": [{"role": "user", "content": posting_message(p, title_only)}]}}


def batch_outcome(result) -> tuple[PostingScore | None, dict, str]:
    """One batch result -> (PostingScore | None, usage, error)."""
    r = result.result
    if r.type != "succeeded":
        e = getattr(getattr(r, "error", None), "error", None)
        return None, {}, f"batch {r.type}" + (f": {e.type}: {e.message}"[:400] if e else "")
    msg = r.message
    usage = dict(usage_of(msg), batch=True)
    if msg.stop_reason != "end_turn":
        return None, usage, f"stopped with '{msg.stop_reason}'"
    text = next((b.text for b in msg.content if b.type == "text"), "")
    try:
        return PostingScore.model_validate_json(text), usage, ""
    except Exception as e:
        return None, usage, f"{type(e).__name__}: {e}"[:500]


def wait_for_batch(client, batch_id: str):
    deadline = time.monotonic() + BATCH_MAX_WAIT_MINUTES * 60
    while True:
        b = client.messages.batches.retrieve(batch_id)
        if b.processing_status == "ended":
            return b
        if time.monotonic() > deadline:
            return None
        log.info("  batch %s: %d processing, %d done", batch_id, b.request_counts.processing,
                 b.request_counts.succeeded + b.request_counts.errored)
        time.sleep(BATCH_POLL_SECONDS)


# ── standard names ───────────────────────────────────────────────────────────
PREFIX = {"certification": "cert", "tool": "tool", "license": "license", "skill": "skill", "degree": "degree"}
DISCOVER_KINDS = ("certification", "tool", "license")  # unknown ones become new 'discovered' terms


BEYOND_USE = re.compile(r"\b(implement\w*|deliver\w*|lead\w*|adoption|strateg\w*|governance|enterprise|apis?|"
                        r"build\w*|agent\w*|architect\w*|administ\w*|engineer\w*|legal|research)\b"
                        r"|\bdevelopment\b(?! tools)")


def tool_key(s: str) -> str:
    """'MS Office Suite' and 'Microsoft Office' compare equal."""
    s = re.sub(r"\bms\b", "microsoft", s.lower())
    s = re.sub(r"\b(google suite|g suite|gsuite)\b", "google workspace", s)
    short = re.sub(r"\s+", " ", re.sub(r"\b(suite|software|platform|applications?)\b", " ", s)).strip()
    if " " in short:  # never down to a bare company name: "Adobe Suite" is not everything by Adobe
        s = short
    s = s.replace("office 365", "microsoft 365")
    return re.sub(r"\s+", " ", s).strip()


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")[:60]


def license_key(s: str) -> str:
    """"Valid US driver's license" and "Driver license" compare equal; a state's, a commercial one or one with
    extra conditions does not."""
    s = re.sub(r"[’']s\b", "", s.lower())
    s = re.sub(r"\b(a|valid|current|active|us|u\.s\.|usa|state|licence)\b", lambda m: "license" if m[0] == "licence" else " ", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


class Terms:
    def __init__(self, conn, held_tools=(), held_licenses=(), taken_back=None):
        self.conn = conn
        self.taken_back = taken_back        # Terms made of what he told the system and later dropped
        self.held_licenses = {license_key(x) for x in held_licenses}
        self.held_tools = list(held_tools)  # CandidateSettings.tools: name + yes/partial
        self.rows = conn.execute("SELECT id, kind, name, aliases, case_sensitive_aliases, held, source "
                                 "FROM standard_terms").fetchall()

    def match(self, req: Requirement) -> dict | None:
        if req.kind == "degree":
            if req.degree_bucket == "none":
                return None
            tid = {"analytics": "degree:analytics", "mba_mha": "degree:mba_mha",
                   "masters_unspecified": "degree:masters_unspecified"}.get(req.degree_bucket,
                                                                            f"degree:{req.degree_bucket}")
            return next((t for t in self.rows if t["id"] == tid), None)
        if req.kind in ("years_experience", "other"):
            return None
        candidates = [t for t in self.rows if t["kind"] != "degree"]
        hits = [t for t in candidates if _term_has(t, req.name) or _has(t["name"], req.name)]
        if not hits:  # the posting's own words, only when they point at exactly one term
            hits = [t for t in candidates if _term_has(t, req.as_written)]
            hits = hits if len(hits) == 1 else []
        if hits:
            # prefer a term of the same kind (Power BI the certification vs Power BI the tool)
            same = [t for t in hits if t["kind"] == req.kind]
            return (same or hits)[0]
        if req.kind in DISCOVER_KINDS:
            return self.discover(req)
        return None

    def discover(self, req: Requirement) -> dict:
        tid = f"{PREFIX[req.kind]}:{slug(req.name)}"
        row = next((t for t in self.rows if t["id"] == tid), None)
        if row:
            return row
        row = dict(id=tid, kind=req.kind, name=req.name, aliases=[req.name.lower()],
                   case_sensitive_aliases=[], held=self.profile_level(req) or "no", source="discovered")
        self.conn.execute(
            "INSERT INTO standard_terms (id, kind, name, aliases, held, source) "
            "VALUES (%(id)s, %(kind)s, %(name)s, %(aliases)s, %(held)s, 'discovered') ON CONFLICT (id) DO NOTHING", row)
        self.rows.append(row)
        return row


    def profile_level(self, req: Requirement) -> str | None:
        """yes/partial if the profile's tools list names this tool. A requirement that asks for more
        than using the tool ("Claude enterprise implementation", "leading AI adoption") is left to
        the AI. The reverse match (requirement inside a tool name) needs 2+ words, so "AI" or
        "development" don't count as held because of "AI tools" or "AI-assisted development tools"."""
        if req.kind in ("license", "other"):
            return "yes" if license_key(req.name) in self.held_licenses else None
        if req.kind not in ("tool", "skill"):
            return None
        name = tool_key(req.name)
        if not name or BEYOND_USE.search(name):
            return None
        levels = [t.level for t in self.held_tools
                  if _has(tool_key(t.name), name)
                  or (len(name.split()) >= 2 and _has(name, tool_key(t.name)))]
        return ("yes" if "yes" in levels else "partial") if levels else None


def make_terms(conn, cand, holds, dropped) -> Terms:
    lic = lambda hs: [h["name"] for h in hs if h["kind"] == "license"]
    back = Terms(conn, [HeldTool(name=h["name"], level=h["level"], note="") for h in dropped if h["kind"] == "tool"], lic(dropped))
    return Terms(conn, cand.tools, lic(holds), back)


def meets_for(terms: Terms, req: Requirement, term: dict | None) -> tuple[str, str]:
    """Held certifications and tools come from the profile, not the AI."""
    if term and term["source"] == "seed" and term["kind"] in ("certification", "tool", "skill"):
        return term["held"], "profile"
    level = terms.profile_level(req)
    if level:
        return level, "profile"
    return req.meets, "ai"


def reapply_profile(conn, terms: "Terms") -> tuple[dict, set[int]]:
    """After the profile, profile_additions.json or his emailed facts change, bring stored data in line:
    discovered terms and AI-judged requirements take the level his information gives where it names them.
    What he told the system and then dropped goes back to 'no'. Returns (counts, postings touched)."""
    stats, touched = dict(terms=0, requirements=0), set()

    def level_of(kind, name):
        req = Requirement.model_construct(kind=kind, name=name, as_written=name, importance="required", meets="no")
        return terms.profile_level(req) or ("no" if terms.taken_back and terms.taken_back.profile_level(req) else None)

    for t in terms.rows:
        if t["source"] == "discovered" and t["kind"] in ("tool", "skill", "license"):
            level = level_of(t["kind"], t["name"])
            if level and level != t["held"]:
                conn.execute("UPDATE standard_terms SET held = %s WHERE id = %s", (level, t["id"]))
                t["held"] = level
                stats["terms"] += 1
    rows = conn.execute("""SELECT r.id, r.posting_id, r.kind, r.name, r.meets, r.meets_from FROM posting_requirements r
                           LEFT JOIN standard_terms t ON t.id = r.term_id
                           WHERE r.kind IN ('tool', 'skill', 'license', 'other')
                             AND (r.meets_from = 'ai' OR coalesce(t.source, '') <> 'seed')""").fetchall()
    for r in rows:
        level = level_of(r["kind"], r["name"])
        if level and level != r["meets"]:
            conn.execute("UPDATE posting_requirements SET meets = %s, meets_from = 'profile' WHERE id = %s",
                         (level, r["id"]))
            stats["requirements"] += 1
            touched.add(r["posting_id"])
    return stats, touched


# ── store ────────────────────────────────────────────────────────────────────
def save(conn, terms: Terms, p: dict, run_id, title_only: bool, s: PostingScore | None, usage: dict, err: str,
         track_ids: set[str]) -> None:
    ok = s is not None
    fit = max(1, min(10, s.fit)) if ok else None
    best = (s.best_track if s.best_track in track_ids else "none") if ok else None
    with conn.transaction():
        row = conn.execute(
            """INSERT INTO scores (posting_id, run_id, prompt_version, model, status, title_only, fit, fit_reason,
                   seniority, gap_summary, automation_risk, automation_reason, best_track, input_tokens,
                   cache_read_tokens, cache_write_tokens, output_tokens, cost_usd, error)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               ON CONFLICT (posting_id, prompt_version) DO UPDATE SET
                   run_id=EXCLUDED.run_id, model=EXCLUDED.model, scored_at=now(), status=EXCLUDED.status,
                   title_only=EXCLUDED.title_only, fit=EXCLUDED.fit, fit_reason=EXCLUDED.fit_reason,
                   seniority=EXCLUDED.seniority, gap_summary=EXCLUDED.gap_summary,
                   automation_risk=EXCLUDED.automation_risk, automation_reason=EXCLUDED.automation_reason,
                   best_track=EXCLUDED.best_track, input_tokens=EXCLUDED.input_tokens,
                   cache_read_tokens=EXCLUDED.cache_read_tokens, cache_write_tokens=EXCLUDED.cache_write_tokens,
                   output_tokens=EXCLUDED.output_tokens, cost_usd=EXCLUDED.cost_usd, error=EXCLUDED.error, rescore=false
               RETURNING id""",
            (p["id"], run_id, PROMPT_VERSION, MODEL, "ok" if ok else "failed", title_only, fit,
             s.fit_reason if ok else None, s.seniority if ok else None, s.gap_summary if ok else None,
             s.automation_risk if ok else None, s.automation_reason if ok else None, best,
             usage.get("input_tokens"), usage.get("cache_read_tokens"), usage.get("cache_write_tokens"),
             usage.get("output_tokens"), round(cost(usage), 6), err or None)).fetchone()
        conn.execute("DELETE FROM posting_requirements WHERE score_id = %s", (row["id"],))
        if not ok:
            return
        conn.execute("UPDATE scores SET rescore = false WHERE posting_id = %s", (p["id"],))
        seen = set()
        for req in s.requirements:
            term = terms.match(req)
            key = (term["id"] if term else req.name.lower(), req.importance)
            if key in seen:
                continue
            seen.add(key)
            meets, source = meets_for(terms, req, term)
            conn.execute(
                """INSERT INTO posting_requirements (score_id, posting_id, kind, name, term_id, as_written,
                       importance, meets, meets_from, issuer, years)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (row["id"], p["id"], req.kind, req.name[:200], term["id"] if term else None,
                 req.as_written[:400], req.importance, meets, source, req.issuer or None,
                 req.years if req.kind == "years_experience" else None))


def waiting(conn, limit: int, ids: list[int] | None):
    cols = ("p.id, p.title, p.company, p.location, p.is_remote, p.salary_min, p.salary_max, "
            "p.salary_interval, p.tracks, p.description, p.first_seen")
    if ids:
        return conn.execute(f"SELECT {cols} FROM postings p WHERE p.id = ANY(%s)", (ids,)).fetchall()
    return conn.execute(
        f"""SELECT {cols} FROM postings p
            WHERE p.filter_status = 'kept'
              AND NOT EXISTS (SELECT 1 FROM scores s WHERE s.posting_id = p.id
                              AND s.prompt_version = ANY(%s) AND s.status = 'ok' AND NOT s.rescore)
              AND (p.description IS NOT NULL OR p.first_seen < now() - make_interval(days => %s))
            ORDER BY p.first_seen DESC LIMIT %s""",
        (list(STILL_GOOD), TITLE_ONLY_AFTER_DAYS, limit)).fetchall()


def record(conn, terms, p, run_id, title_only, s, usage, err, track_ids, stats) -> None:
    save(conn, terms, p, run_id, title_only, s, usage, err, track_ids)
    conn.commit()  # each posting stands on its own; a crash loses at most one
    stats["cost_usd"] += cost(usage)
    if s is None:
        stats["failed"] += 1
        log.warning("  failed %d %s: %s", p["id"], p["title"][:60], err)
    else:
        stats["scored"] += 1
        stats["title_only"] += title_only
        log.info("  %2d  %-14s %s @ %s", s.fit, s.seniority, p["title"][:60], (p["company"] or "")[:30])


def score_now(client, system, todo, record_one) -> None:
    """Normal calls, 4 at a time. The first runs alone so the others read its cache."""
    first, rest = todo[:1], todo[1:]
    for group, workers in ((first, 1), (rest, WORKERS)):
        with ThreadPoolExecutor(workers) as pool:
            futures = {pool.submit(call_claude, client, system, p, not p["description"]): p for p in group}
            for f in as_completed(futures):
                p = futures[f]
                record_one(p, not p["description"], *f.result())


def score_batched(client, system, conn, todo, record_one) -> list[dict]:
    """Send (or resume) one batch; record what it scored. Returns postings to retry with normal calls."""
    state = json.loads(BATCH_STATE.read_text()) if BATCH_STATE.exists() else None
    if state:
        log.info("Collecting batch %s left from an earlier run", state["batch_id"])
        ids = state["posting_ids"]
        todo = waiting(conn, len(ids), ids)
    else:
        if not todo:
            return []
        b = client.messages.batches.create(
            requests=[batch_request(system, p, not p["description"]) for p in todo])
        state = {"batch_id": b.id, "posting_ids": [p["id"] for p in todo], "created": time.strftime("%FT%T")}
        BATCH_STATE.write_text(json.dumps(state))
        log.info("Sent batch %s with %d postings", b.id, len(todo))
    if wait_for_batch(client, state["batch_id"]) is None:
        log.warning("Batch %s still running after %d minutes; the next run will collect it",
                    state["batch_id"], BATCH_MAX_WAIT_MINUTES)
        return []
    by_id = {f"p{p['id']}": p for p in todo}
    retry = []
    for result in client.messages.batches.results(state["batch_id"]):
        p = by_id.pop(result.custom_id, None)
        if p is None:
            continue
        s, usage, err = batch_outcome(result)
        if s is None:
            log.info("  batch could not score %d (%s); retrying now", p["id"], err)
            retry.append(p)
            continue
        record_one(p, not p["description"], s, usage, err)
    BATCH_STATE.unlink()
    return retry + list(by_id.values())


def score_all(limit: int = DEFAULT_LIMIT, ids: list[int] | None = None, batch: bool = False) -> dict:
    watch, cand = load_settings("watch"), load_settings("candidate")
    facts, holds, dropped = emailed()
    system = build_system(watch, cand, read_source(find_source("CandidateProfile")), resumes(), facts)
    track_ids = {t.id for t in watch.tracks}
    client = anthropic.Anthropic(api_key=anthropic_api_key(), max_retries=3)
    stats = dict(scored=0, failed=0, title_only=0, cost_usd=0.0)
    with connect() as conn:
        run = conn.execute("SELECT id FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        run_id = run["id"] if run else None
        terms = make_terms(conn, cand, holds, dropped)
        fixed, touched = reapply_profile(conn, terms)
        # kept until each one is scored again, so a run that dies halfway loses none
        conn.execute("""UPDATE scores s SET rescore = true FROM posting_scores v JOIN postings p ON p.id = v.posting_id
                        WHERE s.id = v.id AND v.posting_id = ANY(%s) AND v.fit >= %s AND p.filter_status = 'kept'
                          AND p.first_seen >= now() - make_interval(days => %s)""",
                     (list(touched), RESCORE_MIN_FIT, RESCORE_DAYS))
        conn.commit()
        if any(fixed.values()):
            log.info("Profile changes applied to stored data: %s", fixed)
        todo = waiting(conn, limit, ids)

        def record_one(p, title_only, s, usage, err):
            record(conn, terms, p, run_id, title_only, s, usage, err, track_ids, stats)

        if batch:
            try:
                retry = []
                if BATCH_STATE.exists():  # a batch left from an earlier run comes first
                    retry = score_batched(client, system, conn, [], record_one)
                    again = {p["id"] for p in retry}
                    todo = [] if BATCH_STATE.exists() else [p for p in waiting(conn, limit, ids)
                                                           if p["id"] not in again]
                log.info("Scoring %d postings with %s (prompt %s) as a batch", len(todo), MODEL, PROMPT_VERSION)
                retry += score_batched(client, system, conn, todo, record_one) if todo else []
            except anthropic.APIError as e:
                log.warning("Batch failed (%s); scoring with normal calls instead", e)
                retry = waiting(conn, limit, ids)
            if retry:
                log.info("Scoring %d postings with normal calls", len(retry))
                score_now(client, system, retry, record_one)
            if BATCH_STATE.exists():
                stats["batch_pending"] = True
        else:
            log.info("Scoring %d postings with %s (prompt %s)", len(todo), MODEL, PROMPT_VERSION)
            if todo:
                score_now(client, system, todo, record_one)
        if run_id and (stats["scored"] or stats["failed"]):
            conn.execute("UPDATE runs SET ai_calls = ai_calls + %s, ai_failed = ai_failed + %s, "
                         "ai_cost_usd = ai_cost_usd + %s WHERE id = %s",
                         (stats["scored"] + stats["failed"], stats["failed"], stats["cost_usd"], run_id))
            conn.commit()
    stats["cost_usd"] = round(stats["cost_usd"], 4)
    return stats


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    ap.add_argument("--ids", type=int, nargs="+")
    ap.add_argument("--batch", action="store_true", help="half price via the Batches API")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s")
    for noisy in ("httpx", "httpx2", "httpcore", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
        logging.getLogger(noisy).propagate = False
    print(score_all(a.limit, a.ids, a.batch))


if __name__ == "__main__":
    main()
