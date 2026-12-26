"""Recount the WatchTracks discovery thresholds after scoring.

    .venv/bin/python -m career_intel.discovery

Three counts (the fourth, "a possible new track", needs two months of history and a human eye;
it comes with the monthly review in Phase 4):
  new_title                  a title no track lists, among good fits, in the last 30 days (threshold 3)
  new_certification_or_tool  a certification or tool not on the watch list and not held, in postings
                             in the last 30 days (threshold 5). WatchTracks says "5 or more postings",
                             not good fits, so all scored postings count here.
  new_company                an employer not in the Employers table, among good fits, in the last
                             60 days (threshold 3). Job boards and staffing aggregators are left out.

Candidates are kept from 2 sightings up, so ones that are getting close are visible too;
meets_threshold marks the ones that crossed. A review decision (promoted/kept/dismissed) is never
overwritten, so a dismissed candidate doesn't come back.
"""
import re
from collections import Counter, defaultdict

from career_intel.db import connect
from career_intel.sources import load_settings

MIN_TO_LIST = 2
# Boards and aggregators that repost other employers' jobs: not employers to discover.
AGGREGATORS = {"jobgether", "ladders", "swooped", "haystack", "lensa", "dice", "talent.com", "ziprecruiter",
               "jobs via dice", "jobot", "insight global", "robert half", "teksystems", "cybercoders",
               "actalent", "kforce", "randstad", "adecco", "aerotek", "apex systems", "motion recruitment",
               "tpi global solutions", "penfield search partners", "hireio", "jobs for humanity", "virtualvocations",
               "remote jobs", "flexjobs", "careerbuilder", "monster", "indeed", "linkedin", "glassdoor"}

# Certification/tool counting only looks at postings he could plausibly go for (fit 5+), and skips
# generic names that say nothing about what to learn. (WatchTracks says "5 or more postings"; counting
# every scored posting let unrelated jobs flood the list - 31 items crossed after two days.)
RELEVANT_MIN_FIT = 5
GENERIC_TERMS = {"windows", "spreadsheets", "spreadsheet", "crm", "crm systems", "erp", "erp systems",
                 "project management software", "project management tools", "office software", "email",
                 "computer skills", "database", "databases", "reporting tools", "cloud", "cloud platforms",
                 "ticketing systems", "bi tools", "data visualization tools"}

LEVEL_WORDS = r"\b(sr|senior|jr|junior|lead|principal|staff|associate|i{1,3}|iv|v|1|2|3|4)\b\.?"


def norm_title(t: str) -> str:
    t = t.lower()
    t = re.split(r"\s[-–|/]\s|,|\(|:", t)[0]           # drop "- Remote", "(Hybrid)", ", Medicaid" ...
    t = re.sub(r"\b(remote|hybrid|onsite|on-site|contract|temporary|temp|part[- ]time|full[- ]time)\b", " ", t)
    t = re.sub(LEVEL_WORDS, " ", t)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9& ]", " ", t)).strip()


def norm_company(c: str) -> str:
    c = c.lower()
    c = re.sub(r"\b(inc|llc|ltd|corp|corporation|co|company|plc|lp|llp)\b\.?", " ", c)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9& ]", " ", c)).strip()


def refresh() -> dict:
    watch = load_settings("watch")
    good = watch.good_fit_min_score
    rules = {r.kind: r for r in watch.discovery_rules}
    known_titles = {norm_title(k) for t in watch.tracks for k in t.title_keywords}
    found: list[dict] = []
    with connect() as conn:
        # new titles among good fits
        r = rules.get("new_title")
        win, thr = (r.window_days, r.min_count or 3) if r else (30, 3)
        rows = conn.execute(
            """SELECT p.id, p.title, s.best_track FROM postings p JOIN posting_scores s ON s.posting_id = p.id
               WHERE s.fit >= %s AND p.first_seen > now() - make_interval(days => %s)""", (good, win)).fetchall()
        groups = defaultdict(list)
        for row in rows:
            key = norm_title(row["title"])
            if key and not any(k and (k == key or k in key) for k in known_titles):
                groups[key].append(row)
        for key, rs in groups.items():
            found.append(dict(kind="new_title", key=key, name=rs[0]["title"], count=len(rs), window_days=win,
                              threshold=thr, example=rs[0]["id"],
                              track=Counter(x["best_track"] for x in rs).most_common(1)[0][0]))

        # new certifications or tools, in postings with fit 5+
        r = rules.get("new_certification_or_tool")
        win, thr = (r.window_days, r.min_count or 5) if r else (30, 5)
        rows = conn.execute(
            """SELECT t.id, t.name, count(DISTINCT q.posting_id) n, min(q.posting_id) example,
                      mode() WITHIN GROUP (ORDER BY s.best_track) track
               FROM posting_requirements q JOIN standard_terms t ON t.id = q.term_id
               JOIN posting_scores s ON s.id = q.score_id
               JOIN postings p ON p.id = q.posting_id
               WHERE t.kind IN ('certification', 'tool') AND NOT t.on_watch_list AND t.held <> 'yes'
                 AND p.first_seen > now() - make_interval(days => %s) AND s.fit >= %s
               GROUP BY t.id, t.name""", (win, RELEVANT_MIN_FIT)).fetchall()
        for row in rows:
            if row["name"].strip().lower() in GENERIC_TERMS:
                continue
            found.append(dict(kind="new_certification_or_tool", key=row["id"], name=row["name"], count=row["n"],
                              window_days=win, threshold=thr, example=row["example"], track=row["track"]))

        # new companies among good fits
        r = rules.get("new_company")
        win, thr = (r.window_days, r.min_count or 3) if r else (60, 3)
        rows = conn.execute(
            """SELECT p.id, p.company, s.best_track FROM postings p JOIN posting_scores s ON s.posting_id = p.id
               WHERE p.employer_id IS NULL AND p.company IS NOT NULL AND s.fit >= %s
                 AND p.first_seen > now() - make_interval(days => %s)""", (good, win)).fetchall()
        groups = defaultdict(list)
        for row in rows:
            key = norm_company(row["company"])
            if key and key not in AGGREGATORS:
                groups[key].append(row)
        for key, rs in groups.items():
            found.append(dict(kind="new_company", key=key, name=rs[0]["company"], count=len(rs), window_days=win,
                              threshold=thr, example=rs[0]["id"],
                              track=Counter(x["best_track"] for x in rs).most_common(1)[0][0]))

        with conn.transaction():
            # recount from scratch; rows with a review decision keep it
            conn.execute("UPDATE discovery_candidates SET count = 0, meets_threshold = false")
            for f in found:
                if f["count"] < MIN_TO_LIST:
                    continue
                conn.execute(
                    """INSERT INTO discovery_candidates (kind, key, name, count, window_days, threshold,
                           meets_threshold, example_posting_id, closest_track)
                       VALUES (%(kind)s, %(key)s, %(name)s, %(count)s, %(window_days)s, %(threshold)s,
                               %(count)s >= %(threshold)s, %(example)s, %(track)s)
                       ON CONFLICT (kind, key) DO UPDATE SET name = EXCLUDED.name, count = EXCLUDED.count,
                           window_days = EXCLUDED.window_days, threshold = EXCLUDED.threshold,
                           meets_threshold = EXCLUDED.meets_threshold,
                           example_posting_id = EXCLUDED.example_posting_id,
                           closest_track = EXCLUDED.closest_track, last_counted = now()""", f)
            conn.execute("DELETE FROM discovery_candidates WHERE count = 0 AND review = 'open'")
        out = conn.execute("""SELECT kind, count(*) listed, count(*) FILTER (WHERE meets_threshold) crossed
                              FROM discovery_candidates GROUP BY kind ORDER BY kind""").fetchall()
    return {r["kind"]: f"{r['crossed']} crossed / {r['listed']} listed" for r in out}


if __name__ == "__main__":
    print(refresh())
