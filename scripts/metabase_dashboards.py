"""Build the 7 Metabase dashboards from the dash_* views (migration 007).

    .venv/bin/python -m scripts.metabase_dashboards

Safe to re-run: everything lives in the "Career intel" collection, which is emptied (archived)
and rebuilt each time, so edit the cards here rather than in Metabase.
"""
import json
import os
import urllib.request

from career_intel.config import ROOT  # noqa: F401  (loads .env)

BASE = "http://127.0.0.1:3000"
DB_NAME = "jobintel"
COLLECTION = "Career intel"
W = 24  # dashboard grid width


def call(method, path, body=None, session=None):
    req = urllib.request.Request(BASE + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    if session:
        req.add_header("X-Metabase-Session", session)
    with urllib.request.urlopen(req, timeout=120) as r:
        raw = r.read()
        return json.loads(raw) if raw else {}


def line(x, y, series=None, **extra):
    v = {"graph.dimensions": [x] + ([series] if series else []), "graph.metrics": [y]}
    v.update(extra)
    return v


# Each dashboard: (name, description, [cards]); a card is (title, display, sql, viz, width, height)
# or ("text", markdown, width, height).
DASHBOARDS = [
    ("1 · Demand", "New and still-open postings per track; priority-employer activity.", [
        ("text", "**New postings per day by track.** A posting found by two tracks counts in both. "
                 "Searches rotate through the week, so compare weeks, not days.", W, 2),
        ("New postings per day", "line",
         "SELECT date_trunc('day', first_seen)::date AS day, track, count(*) AS postings FROM dash_demand "
         "WHERE first_seen > now() - interval '120 days' GROUP BY 1, 2 ORDER BY 1",
         line("day", "postings", "track"), W, 7),
        ("New postings per week", "bar",
         "SELECT date_trunc('week', first_seen)::date AS week, track, count(*) AS postings FROM dash_demand "
         "GROUP BY 1, 2 ORDER BY 1", line("week", "postings", "track", **{"stackable.stack_type": "stacked"}), 12, 7),
        ("Still open (seen in the last 7 days)", "row",
         "SELECT track, count(*) AS postings FROM dash_demand WHERE still_open GROUP BY 1 ORDER BY 2 DESC",
         line("track", "postings"), 12, 7),
        ("Priority and watched employers, last 30 days", "table",
         "SELECT employer, employer_status AS status, count(*) AS postings, "
         "count(*) FILTER (WHERE fit >= 7) AS good_fits, max(fit) AS best_fit, max(first_seen)::date AS latest "
         "FROM dash_postings WHERE employer IS NOT NULL AND first_seen > now() - interval '30 days' "
         "GROUP BY 1, 2 ORDER BY (employer_status = 'Priority') DESC, 3 DESC", {}, W, 8),
    ]),
    ("2 · Fit", "How well postings fit, by track, over time; every scored posting with its link.", [
        ("Fit score spread by track", "bar",
         "SELECT fit, best_track AS track, count(*) AS postings FROM dash_postings WHERE fit IS NOT NULL "
         "GROUP BY 1, 2 ORDER BY 1", line("fit", "postings", "track", **{"stackable.stack_type": "stacked"}), 12, 7),
        ("Good fits (7+) per week", "bar",
         "SELECT date_trunc('week', first_seen)::date AS week, best_track AS track, count(*) AS good_fits "
         "FROM dash_postings WHERE fit >= 7 GROUP BY 1, 2 ORDER BY 1",
         line("week", "good_fits", "track", **{"stackable.stack_type": "stacked"}), 12, 7),
        ("Real seniority of scored postings", "row",
         "SELECT seniority, count(*) AS postings FROM dash_postings WHERE fit IS NOT NULL GROUP BY 1 ORDER BY 2 DESC",
         line("seniority", "postings"), 12, 6),
        ("Automation risk among good fits", "pie",
         "SELECT automation_risk, count(*) AS postings FROM dash_postings WHERE fit >= 7 GROUP BY 1",
         {"pie.dimension": "automation_risk", "pie.metric": "postings"}, 12, 6),
        ("Postings scored 6 or more (newest first)", "table",
         "SELECT id, fit, title, company, place, best_track AS track, automation_risk AS risk, "
         "employer_status AS employer, first_seen::date AS found, gap_summary AS gaps, job_url AS link "
         "FROM dash_postings WHERE fit >= 6 ORDER BY first_seen DESC, fit DESC", {}, W, 10),
    ]),
    ("3 · Gaps", "What postings that fit 5+ ask for, and what one missing item stands between you and a role.", [
        ("Requirements in postings that fit 5+, last 30 days", "table",
         "SELECT requirement, kind, count(DISTINCT posting_id) AS postings, "
         "count(DISTINCT posting_id) FILTER (WHERE importance = 'required') AS required_in, "
         "mode() WITHIN GROUP (ORDER BY you) AS you "
         "FROM dash_requirements WHERE fit >= 5 AND first_seen > now() - interval '30 days' "
         "AND kind <> 'other' GROUP BY 1, 2 ORDER BY 3 DESC", {}, 12, 12),
        ("Missing items you lack most (fit 5+, 30 days)", "row",
         "SELECT requirement, count(DISTINCT posting_id) AS postings FROM dash_requirements "
         "WHERE fit >= 5 AND you IN ('no', 'partial') AND kind IN ('certification', 'tool', 'skill', 'degree', 'license') "
         "AND first_seen > now() - interval '30 days' GROUP BY 1 ORDER BY 2 DESC LIMIT 15",
         line("requirement", "postings"), 12, 12),
        ("One step away, grouped by what's missing", "row",
         "SELECT missing, count(*) AS postings FROM dash_step_away GROUP BY 1 ORDER BY 2 DESC LIMIT 15",
         line("missing", "postings"), 12, 8),
        ("One step away: the postings", "table",
         "SELECT id, fit, title, company, best_track AS track, missing, first_seen::date AS found, job_url AS link "
         "FROM dash_step_away ORDER BY fit DESC, first_seen DESC", {}, 12, 8),
    ]),
    ("4 · Certifications", "The watch-list certifications by track; CPHQ against Green Belt; Green Belt issuers.", [
        ("Watch-list certifications by track (8 weeks)", "bar",
         "SELECT requirement AS certification, best_track AS track, count(DISTINCT posting_id) AS postings "
         "FROM dash_requirements WHERE kind = 'certification' AND (on_watch_list OR term_id IN "
         "('cert:cphq','cert:green_belt','cert:black_belt','cert:pmp','cert:power_bi','cert:cphims','cert:aigp')) "
         "AND first_seen > now() - interval '8 weeks' GROUP BY 1, 2 ORDER BY 3 DESC",
         line("certification", "postings", "track", **{"stackable.stack_type": "stacked"}), W, 8),
        ("CPHQ vs Green Belt per week (quality signpost)", "line",
         "SELECT date_trunc('week', first_seen)::date AS week, "
         "CASE term_id WHEN 'cert:cphq' THEN 'CPHQ' ELSE 'Green Belt' END AS certification, "
         "count(DISTINCT posting_id) AS postings FROM dash_requirements "
         "WHERE term_id IN ('cert:cphq', 'cert:green_belt') GROUP BY 1, 2 ORDER BY 1",
         line("week", "postings", "certification"), 12, 7),
        ("Green Belt: issuer named", "pie",
         "SELECT coalesce(issuer, 'none named') AS issuer, count(DISTINCT posting_id) AS postings "
         "FROM dash_requirements WHERE term_id = 'cert:green_belt' GROUP BY 1",
         {"pie.dimension": "issuer", "pie.metric": "postings"}, 12, 7),
        ("All certifications named, required vs preferred", "table",
         "SELECT requirement AS certification, you, count(DISTINCT posting_id) AS postings, "
         "count(DISTINCT posting_id) FILTER (WHERE importance = 'required') AS required, "
         "count(DISTINCT posting_id) FILTER (WHERE fit >= 7) AS in_good_fits "
         "FROM dash_requirements WHERE kind = 'certification' GROUP BY 1, 2 ORDER BY 3 DESC", {}, W, 9),
    ]),
    ("5 · Degrees", "Degree mentions by bucket and track, required or preferred.", [
        ("Degree mentions, required vs preferred", "bar",
         "SELECT degree_level AS degree, importance, count(DISTINCT posting_id) AS postings "
         "FROM dash_requirements WHERE kind = 'degree' GROUP BY 1, 2 ORDER BY 3 DESC",
         line("degree", "postings", "importance", **{"stackable.stack_type": "stacked"}), W, 8),
        ("Degree mentions by track", "table",
         "SELECT best_track AS track, degree_level AS degree, count(DISTINCT posting_id) AS postings, "
         "count(DISTINCT posting_id) FILTER (WHERE importance = 'required') AS required "
         "FROM dash_requirements WHERE kind = 'degree' GROUP BY 1, 2 ORDER BY 1, 3 DESC", {}, W, 9),
    ]),
    ("6 · Discovery", "Candidates to add to WatchTracks.md: new titles, certifications/tools and companies.", [
        ("text", "Rows marked **meets threshold** go into the monthly review in the email. "
                 "Certifications/tools count postings that fit 5+ in 30 days; titles and companies count good fits.", W, 2),
        ("Discovery queue", "table",
         "SELECT d.kind, d.name, d.count, d.threshold, d.meets_threshold, d.window_days AS days, "
         "coalesce(tl.name, d.closest_track) AS closest_track, d.example_posting_id AS example, "
         "p.job_url AS example_link, d.review, d.first_counted::date AS since "
         "FROM discovery_candidates d LEFT JOIN track_labels tl ON tl.id = d.closest_track "
         "LEFT JOIN postings p ON p.id = d.example_posting_id "
         "ORDER BY d.meets_threshold DESC, d.kind, d.count DESC", {}, W, 12),
    ]),
    ("7 · System health", "Runs, per-site yield, failures and AI cost.", [
        ("AI cost per day (USD)", "bar",
         "SELECT started_at::date AS day, sum(ai_cost_usd) AS cost_usd FROM runs GROUP BY 1 ORDER BY 1",
         line("day", "cost_usd"), 12, 6),
        ("Results per site per run", "bar",
         "SELECT started_at::date AS day, site, sum(rows_returned) AS rows_returned FROM dash_site_yield "
         "WHERE kind = 'daily' GROUP BY 1, 2 ORDER BY 1", line("day", "rows_returned", "site"), 12, 6),
        ("Runs", "table",
         "SELECT id, kind, status, started_at, round(extract(epoch FROM finished_at - started_at) / 60) AS minutes, "
         "searches_done AS searches, rows_returned AS results, postings_new AS new, postings_seen_again AS again, "
         "postings_kept_new AS kept_new, ai_calls, ai_failed, ai_cost_usd, error FROM runs ORDER BY id DESC", {}, W, 7),
        ("Empty or failed site searches", "table",
         "SELECT run_id, site, searches, empty_or_failed, rows_returned FROM dash_site_yield ORDER BY run_id DESC, site",
         {}, 12, 6),
        ("Digests sent", "table",
         "SELECT sent_at, kind, status, subject, error FROM digests ORDER BY sent_at DESC", {}, 12, 6),
    ]),
]


def main():
    s = call("POST", "/api/session", {"username": os.environ["METABASE_ADMIN_EMAIL"],
                                      "password": os.environ["METABASE_ADMIN_PASSWORD"]})["id"]
    dbs = call("GET", "/api/database", session=s)
    db_id = next(d["id"] for d in dbs.get("data", dbs) if d["name"] == DB_NAME)
    call("POST", f"/api/database/{db_id}/sync_schema", {}, session=s)

    coll = next((c for c in call("GET", "/api/collection", session=s)
                 if c.get("name") == COLLECTION and not c.get("archived")), None)
    if coll:
        for item in call("GET", f"/api/collection/{coll['id']}/items", session=s).get("data", []):
            kind = {"card": "card", "dataset": "card", "dashboard": "dashboard"}.get(item["model"])
            if kind:
                call("PUT", f"/api/{kind}/{item['id']}", {"archived": True}, session=s)
    else:
        coll = call("POST", "/api/collection", {"name": COLLECTION, "color": "#509EE3"}, session=s)

    made = []
    for name, desc, cards in DASHBOARDS:
        dash = call("POST", "/api/dashboard", {"name": name, "description": desc, "collection_id": coll["id"]},
                    session=s)
        dashcards, row, col, row_h, tmp = [], 0, 0, 0, -1
        for c in cards:
            if c[0] == "text":
                _, text, w, h = c
                entry = {"card_id": None, "visualization_settings": {
                    "virtual_card": {"name": None, "display": "text", "visualization_settings": {},
                                     "dataset_query": {}, "archived": False}, "text": text}}
            else:
                title, display, sql, viz, w, h = c
                card = call("POST", "/api/card", {
                    "name": title, "display": display, "visualization_settings": viz,
                    "collection_id": coll["id"],
                    "dataset_query": {"type": "native", "database": db_id,
                                      "native": {"query": sql, "template-tags": {}}}}, session=s)
                entry = {"card_id": card["id"], "visualization_settings": {}}
            if col + w > W:
                row, col, row_h = row + row_h, 0, 0
            entry.update(id=tmp, row=row, col=col, size_x=w, size_y=h, parameter_mappings=[])
            dashcards.append(entry)
            tmp -= 1
            col, row_h = col + w, max(row_h, h)
        call("PUT", f"/api/dashboard/{dash['id']}", {"dashcards": dashcards}, session=s)
        made.append((dash["id"], name, len(cards)))
    for d in made:
        print(f"dashboard {d[0]}: {d[1]} ({d[2]} cards)")


if __name__ == "__main__":
    main()
