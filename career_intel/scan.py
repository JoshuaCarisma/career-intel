"""Daily scan: search job sites, store postings, apply rule filters and tags. No AI.

    .venv/bin/python -m career_intel.scan              # today's full scan
    .venv/bin/python -m career_intel.scan --plan       # show today's searches, run nothing
    .venv/bin/python -m career_intel.scan --test 3     # first 3 of today's searches, marked as a test run
    .venv/bin/python -m career_intel.scan --date 2026-12-20 --plan

Searches rotate: every track title is searched both remote and in Local, about
25 searches a day, so the whole list is covered every ~5 days. Each search looks back
far enough to cover the gap until its next turn; repeats are merged.
"""
import argparse
import datetime as dt
import hashlib
import logging
import math
import random
import re
import time
from dataclasses import dataclass

import pandas as pd
from jobspy import scrape_jobs

from career_intel.config import PERSON
from career_intel.apply_links import web
from career_intel.db import connect
from career_intel.linkedin_details import backfill
from career_intel.sources import load_settings

log = logging.getLogger("scan")

SEARCHES_PER_DAY = 25
# Google and ZipRecruiter return nothing in JobSpy 1.x as of 2026-12-13; Glassdoor works.
SITES = ("indeed", "linkedin", "glassdoor")
RESULTS_PER_SITE = 15
LOCAL_RADIUS_MILES = PERSON["home_radius_miles"]
LOCAL_AREA = tuple(PERSON["home_area"])
BELOW_LEVEL_EXTRA = ()  # anything to add beyond WatchTracks' examples


def search_term(title: str) -> str:
    """'EHR (electronic health record) Analyst' -> 'EHR Analyst';
    'Computer Systems Analyst (healthcare)' -> 'healthcare Computer Systems Analyst'."""
    m = re.search(r"\s*\(([a-z ]+)\)\s*$", title)
    if m:
        title = f"{m.group(1)} {title[:m.start()]}"
    return re.sub(r"\s*\([^)]*\)", "", title).strip()


@dataclass
class Search:
    term: str
    mode: str               # 'remote' | 'local'
    track_id: str | None    # None = exploration
    exploratory: bool = False


# ── planning ─────────────────────────────────────────────────────────────────
def all_regular_searches(watch) -> list[Search]:
    """Every (title, place) pair, interleaved across tracks so each day gets a mix."""
    per_track = [[Search(search_term(title), mode, t.id) for title in t.title_keywords for mode in ("remote", "local")]
                 for t in watch.tracks]
    out = []
    for i in range(max(len(x) for x in per_track)):
        out += [x[i] for x in per_track if i < len(x)]
    return out


def plan(watch, day: dt.date, n: int = SEARCHES_PER_DAY) -> tuple[list[Search], int]:
    """Today's searches and how many hours back each should look.
    Exploration terms (from WatchTracks) are searched remote, each at most once a day;
    slots they can't fill go to regular searches."""
    regular = all_regular_searches(watch)
    terms = list(dict.fromkeys(watch.exploration_example_terms))
    n_explore = min(len(terms), max(1, int(n * watch.exploration_share + 0.5))) if terms else 0
    n_regular = n - n_explore
    start = (day.toordinal() * n_regular) % len(regular)
    today = [regular[(start + i) % len(regular)] for i in range(min(n_regular, len(regular)))]
    first = (day.toordinal() * n_explore) % len(terms) if terms else 0
    today += [Search(terms[(first + i) % len(terms)], "remote", None, True) for i in range(n_explore)]
    cycle_days = math.ceil(len(regular) / n_regular)
    return today, 24 * (cycle_days + 1)


# ── fetching ─────────────────────────────────────────────────────────────────
def fetch(s: Search, site: str, hours_old: int) -> pd.DataFrame:
    """One site, one search. LinkedIn ignores JobSpy's remote flag and Indeed can't combine it
    with hours_old, so remote searches put "remote" in the keywords on every site.
    LinkedIn descriptions are filled in afterwards (linkedin_details)."""
    # LinkedIn: one page (10) per search; a second page request is where it starts refusing.
    kw = dict(site_name=[site], results_wanted=10 if site == "linkedin" else RESULTS_PER_SITE, hours_old=hours_old,
              description_format="markdown", verbose=0, fetch_description=(site == "glassdoor"))
    if s.mode == "remote":
        term = s.term if "remote" in s.term.lower() else f"{s.term} remote"
        kw.update(search_term=term, location="United States")
    else:
        kw.update(search_term=s.term, location=PERSON["home_city"], distance=LOCAL_RADIUS_MILES)
    return scrape_jobs(**kw)


class JobSpyErrors(logging.Handler):
    """JobSpy logs site failures instead of raising; collect them per call."""
    def __init__(self):
        super().__init__(logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record):
        self.messages.append(f"{record.name.split('.')[-1]}: {record.getMessage()}"[:200])


# ── normalizing and rules ────────────────────────────────────────────────────
def _v(x):
    """pandas missing values -> None"""
    try:
        return None if pd.isna(x) else x
    except (TypeError, ValueError):
        return x


def _norm(s: str | None) -> str:
    s = (s or "").lower()
    s = re.sub(r"\((?:remote|hybrid|on-?site)[^)]*\)|\s[-–|]\s*(?:remote|hybrid).*$", " ", s)
    s = re.sub(r"\b(inc|llc|l\.l\.c|corp|corporation|co|ltd|the)\b\.?", " ", s)
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _has(alias: str, text: str, case_sensitive: bool = False) -> bool:
    if not case_sensitive:
        alias, text = alias.lower(), text.lower()
    return re.search(rf"(?<![\w-]){re.escape(alias)}(?![\w-])", text) is not None


def place_of(location: str | None, is_remote, title: str, description: str | None) -> tuple[bool, bool]:
    loc = (location or "").lower()
    country_only = loc.strip(" ,") in ("united states", "usa", "us", "united states of america", "")
    desc = (description or "").lower()
    remote = (bool(is_remote) or "remote" in loc or "remote" in title.lower()
              or (country_only and ("remote" in desc or "work from home" in desc)))
    local = any(p in loc for p in LOCAL_AREA)
    return remote, local


COMPANY_FILLER = (r"\b(inc|incorporated|llc|l l c|pllc|corp|corporation|co|company|ltd|plc|lp|llp|pc|the|usa|us|"
                  r"of america|america|group|holdings|services)\b")


def company_key(company: str | None) -> str:
    """'Example Healthcare USA, LLC' -> 'example health'; 'First Technology FCU' -> 'first tech ...'."""
    s = _norm(company)
    s = re.sub(r"\bhealth ?care\b", "health", s)
    s = re.sub(r"\btechnology\b", "tech", s)
    return re.sub(r"\s+", " ", re.sub(COMPANY_FILLER, " ", s)).strip()


def dedupe_key(company, title, remote: bool, location, employer_id=None) -> str:
    """Same company + title + place = same job, whichever site it came from. A company matched to
    the Employers table uses its id, so aliases (two names for one company) count as one."""
    place = "remote" if remote else _norm((location or "").split(",")[0])
    who = f"employer:{employer_id}" if employer_id else company_key(company)
    return hashlib.sha1(f"{who}|{_norm(title)}|{place}".encode()).hexdigest()


def merge_duplicates(conn) -> int:
    """Recompute every key with the current rules and mark postings that now share one.
    The posting that stays: kept over excluded, scored over unscored, then the oldest. It takes
    the others' tracks, sightings count and the longest description. Returns postings marked."""
    rows = conn.execute("""SELECT p.id, p.title, p.company, p.location, p.is_remote, p.employer_id,
                                  p.filter_status, p.tracks, p.times_seen, p.description, p.dedupe_key,
                                  EXISTS (SELECT 1 FROM scores s WHERE s.posting_id = p.id AND s.status = 'ok') AS scored
                           FROM postings p WHERE p.filter_status <> 'duplicate'""").fetchall()
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(dedupe_key(r["company"], r["title"], r["is_remote"], r["location"], r["employer_id"]),
                          []).append(r)
    marked = 0
    for key, rs in groups.items():
        rs.sort(key=lambda r: (r["filter_status"] != "kept", not r["scored"], r["id"]))
        keep, dups = rs[0], rs[1:]
        for d in dups:
            conn.execute("UPDATE postings SET filter_status = 'duplicate', duplicate_of = %s, "
                         "filter_reason = 'same job as #' || %s, dedupe_key = %s WHERE id = %s",
                         (keep["id"], keep["id"], f"{key}:dup{d['id']}", d["id"]))
            marked += 1
        if dups:
            desc = max((r["description"] or "" for r in rs), key=len) or None
            conn.execute("""UPDATE postings SET tracks = %s, times_seen = %s, description = %s,
                                last_seen = (SELECT max(last_seen) FROM postings WHERE id = ANY(%s)),
                                first_seen = (SELECT min(first_seen) FROM postings WHERE id = ANY(%s))
                            WHERE id = %s""",
                         (sorted({t for r in rs for t in r["tracks"]}), sum(r["times_seen"] for r in rs), desc,
                          [r["id"] for r in rs], [r["id"] for r in rs], keep["id"]))
        if keep["dedupe_key"] != key:
            conn.execute("UPDATE postings SET dedupe_key = %s WHERE id = %s", (key, keep["id"]))
    return marked


def filter_posting(title: str, tracks: list[str], exploratory_only: bool, remote: bool, local: bool,
                   watch) -> tuple[str, str | None]:
    """('kept', None) or ('excluded', reason). Track skip words apply per track:
    a posting stays if at least one track that found it does not skip it."""
    for lic in watch.scope.clinical_licenses_excluded:
        if _has(lic, title, case_sensitive=lic.isupper()):
            return "excluded", f"license in title: {lic}"
    for b in (*watch.scope.below_level_examples_excluded, *BELOW_LEVEL_EXTRA):
        if _has(b, title):
            return "excluded", f"below level: {b}"
    if not (remote or local):
        return "excluded", "not remote and not Local area"
    if tracks and not exploratory_only:
        by_id = {t.id: t for t in watch.tracks}
        reasons = []
        for tid in tracks:
            hit = next((x for x in by_id[tid].exclude_title_terms
                        if _has(x, title, case_sensitive=x.isupper())), None)
            if hit is None:
                return "kept", None
            reasons.append(f"{tid}: {hit}")
        return "excluded", "skip word: " + "; ".join(reasons)
    return "kept", None


# ── storing ──────────────────────────────────────────────────────────────────
class Store:
    def __init__(self, conn, watch):
        self.conn, self.watch = conn, watch
        self.employers = conn.execute("SELECT id, aliases FROM employers WHERE status <> 'Dismissed'").fetchall()
        self.terms = conn.execute("SELECT id, aliases, case_sensitive_aliases FROM standard_terms").fetchall()
        self.seen_this_run: set[int] = set()

    def employer_for(self, company: str | None):
        if not company:
            return None
        for e in self.employers:
            if any(_has(a, company) for a in e["aliases"]):
                return e["id"]
        return None

    def tag_terms(self, posting_id: int, text: str):
        for t in self.terms:
            hit = next((a for a in t["aliases"] if _has(a, text)), None) or \
                  next((a for a in t["case_sensitive_aliases"] if _has(a, text, True)), None)
            if hit:
                self.conn.execute("INSERT INTO posting_terms VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                                  (posting_id, t["id"], hit))

    def fill_description(self, pid: int, desc: str):
        """A description arrived later: store it, recheck remote, tag terms."""
        p = self.conn.execute("SELECT title, location, is_remote, local_area, tracks, exploratory_only, "
                              "filter_status, filter_reason FROM postings WHERE id = %s", (pid,)).fetchone()
        remote, local = place_of(p["location"], p["is_remote"], p["title"], desc)
        status, reason = filter_posting(p["title"], p["tracks"], p["exploratory_only"], remote, local, self.watch)
        if p["filter_status"] == "duplicate":
            status, reason = p["filter_status"], p["filter_reason"]
        self.conn.execute("UPDATE postings SET description = %s, is_remote = %s, filter_status = %s, "
                          "filter_reason = %s WHERE id = %s", (desc, remote, status, reason, pid))
        self.tag_terms(pid, f"{p['title']}\n{desc}")

    def save(self, row: dict, search: Search, search_id: int, run) -> str:
        """Insert or merge one result. Returns 'new', 'new_kept', 'again' or 'skip'."""
        title = _v(row.get("title"))
        if not title:
            return "skip"
        company, location = _v(row.get("company")), _v(row.get("location"))
        desc = _v(row.get("description"))
        remote, local = place_of(location, _v(row.get("is_remote")), title, desc)
        employer_id = self.employer_for(company)
        key = dedupe_key(company, title, remote, location, employer_id)
        apply_url = web(_v(row.get("job_url_direct")))
        url = _v(row.get("job_url")) or apply_url
        old = self.conn.execute("SELECT id, tracks, exploratory_only, description FROM postings "
                                "WHERE dedupe_key = %s", (key,)).fetchone()
        if old:
            pid = old["id"]
            tracks = sorted(set(old["tracks"]) | ({search.track_id} if search.track_id else set()))
            expl_only = old["exploratory_only"] and search.exploratory
            status, reason = filter_posting(title, tracks, expl_only, remote, local, self.watch)
            first_today = pid not in self.seen_this_run
            self.conn.execute(
                "UPDATE postings SET apply_url = coalesce(apply_url, %s), last_seen = now(), times_seen = times_seen + %s, tracks = %s, "
                "exploratory_only = %s, filter_status = %s, filter_reason = %s, "
                "description = CASE WHEN length(coalesce(description,'')) < length(coalesce(%s,'')) "
                "THEN %s ELSE description END WHERE id = %s",
                (apply_url, 1 if (first_today and run["first_run_id_differs"](pid)) else 0, tracks, expl_only,
                 status, reason, desc, desc, pid))
            if desc and len(desc) > len(old["description"] or ""):
                self.tag_terms(pid, f"{title}\n{desc}")
            result = "again" if first_today else "skip"
        else:
            tracks = [search.track_id] if search.track_id else []
            status, reason = filter_posting(title, tracks, search.exploratory, remote, local, self.watch)
            dp = _v(row.get("date_posted"))
            pid = self.conn.execute(
                "INSERT INTO postings (dedupe_key, title, company, employer_id, location, is_remote, "
                "local_area, date_posted, salary_min, salary_max, salary_interval, job_url, description, "
                "tracks, exploratory_only, filter_status, filter_reason, first_run_id, apply_url) VALUES "
                "(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                (key, title, company, employer_id, location, remote, local,
                 pd.Timestamp(dp).date() if dp is not None else None,
                 _v(row.get("min_amount")), _v(row.get("max_amount")), _v(row.get("interval")),
                 url, desc, tracks, search.exploratory, status, reason, run["id"], apply_url)).fetchone()["id"]
            self.tag_terms(pid, f"{title}\n{desc or ''}")
            result = "new_kept" if status == "kept" else "new"
        self.seen_this_run.add(pid)
        self.conn.execute("INSERT INTO sightings VALUES (%s, %s, %s) ON CONFLICT DO NOTHING", (pid, search_id, url))
        return result


# ── the run ──────────────────────────────────────────────────────────────────
def run_scan(day: dt.date, limit: int | None = None) -> dict:
    watch = load_settings("watch")
    searches, hours_old = plan(watch, day)
    if limit:
        searches = searches[:limit]
    with connect() as conn:
        conn.autocommit = True
        sha = conn.execute("SELECT sha256 FROM source_versions WHERE source='watch' AND ok "
                           "ORDER BY loaded_at DESC LIMIT 1").fetchone()
        run = conn.execute("INSERT INTO runs (kind, searches_planned, watch_sha256) VALUES (%s, %s, %s) "
                           "RETURNING id", ("test" if limit else "daily", len(searches),
                                            sha["sha256"] if sha else None)).fetchone()
        run_id = run["id"]
        first_run = lambda pid: conn.execute(  # noqa: E731 - count a re-sighting only from a later run
            "SELECT first_run_id IS DISTINCT FROM %s AS d FROM postings WHERE id = %s", (run_id, pid)).fetchone()["d"]
        ctx = {"id": run_id, "first_run_id_differs": first_run}
        store = Store(conn, watch)
        totals = dict(rows=0, new=0, again=0, new_kept=0, errors=0, done=0)
        try:
            for i, s in enumerate(searches, 1):
                log.info("[%d/%d] %s | %s%s", i, len(searches), s.term, s.mode, " (explore)" if s.exploratory else "")
                for site in SITES:
                    t0 = time.monotonic()
                    sid = conn.execute("INSERT INTO searches (run_id, track_id, term, location_mode, exploratory, site) "
                                       "VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
                                       (run_id, s.track_id, s.term, s.mode, s.exploratory, site)).fetchone()["id"]
                    errs = JobSpyErrors()
                    logging.getLogger("jobspy").addHandler(errs)
                    try:
                        df = fetch(s, site, hours_old)
                        rows = df.to_dict("records") if df is not None else []
                        with conn.transaction():
                            for row in rows:
                                r = store.save(row, s, sid, ctx)
                                if r in ("new", "new_kept"):
                                    totals["new"] += 1
                                if r == "new_kept":
                                    totals["new_kept"] += 1
                                if r == "again":
                                    totals["again"] += 1
                        totals["rows"] += len(rows)
                        note = "; ".join(errs.messages) or None
                        conn.execute("UPDATE searches SET rows_returned=%s, seconds=%s, error=%s WHERE id=%s",
                                     (len(rows), time.monotonic() - t0, note, sid))
                        if note and not rows:
                            totals["errors"] += 1
                        log.info("    %-9s %3d rows%s", site, len(rows), f"  ({note})" if note else "")
                    except Exception as e:  # noqa: BLE001 - one site failing must not stop the run
                        totals["errors"] += 1
                        msg = f"{type(e).__name__}: {e}"[:500]
                        conn.execute("UPDATE searches SET error=%s, seconds=%s WHERE id=%s",
                                     (msg, time.monotonic() - t0, sid))
                        log.warning("    %-9s ERROR %s", site, msg)
                    finally:
                        logging.getLogger("jobspy").removeHandler(errs)
                    time.sleep(random.uniform(8, 15) if site == "linkedin" else random.uniform(2, 5))
                totals["done"] += 1
                conn.execute("UPDATE runs SET searches_done=%s, rows_returned=%s, postings_new=%s, "
                             "postings_seen_again=%s, postings_kept_new=%s WHERE id=%s",
                             (totals["done"], totals["rows"], totals["new"], totals["again"],
                              totals["new_kept"], run_id))
            log.info("Filling LinkedIn descriptions...")
            with conn.transaction():
                fill = backfill(conn, run_id, store.fill_description)
            log.info("LinkedIn descriptions: %s", fill)
            with conn.transaction():
                totals["duplicates"] = merge_duplicates(conn)
            log.info("Duplicates marked: %d", totals["duplicates"])
            conn.execute("UPDATE runs SET postings_kept_new = (SELECT count(*) FROM postings "
                         "WHERE first_run_id = %s AND filter_status = 'kept') WHERE id = %s", (run_id, run_id))
            calls = len(searches) * len(SITES)
            status = "failed" if totals["rows"] == 0 else ("partial" if totals["errors"] else "ok")
            err = f"{totals['errors']} of {calls} site searches failed" if totals["errors"] else None
            if totals["rows"] == 0:
                err = (err or "") + "; no results from any site"
        except BaseException as e:
            status, err = "failed", f"{type(e).__name__}: {e}"[:500]
            raise
        finally:
            conn.execute("UPDATE runs SET finished_at=now(), status=%s, error=%s WHERE id=%s",
                         (locals().get("status", "failed"), locals().get("err"), run_id))
    return {"run_id": run_id, "status": status, **totals}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", type=dt.date.fromisoformat, default=dt.date.today())
    ap.add_argument("--plan", action="store_true", help="show the day's searches and stop")
    ap.add_argument("--test", type=int, metavar="N", help="run only the first N searches, as a test run")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s")
    if a.plan:
        searches, hours = plan(load_settings("watch"), a.date)
        print(f"{a.date}: {len(searches)} searches x {len(SITES)} sites, looking back {hours} h")
        for s in searches:
            print(f"  {s.track_id or 'explore':16} {s.mode:9} {s.term}")
        return
    print(run_scan(a.date, a.test))


if __name__ == "__main__":
    main()
