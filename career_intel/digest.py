"""Daily digest email (6:00 AM): which jobs to apply to, what to work on next, and the market.

    .venv/bin/python -m career_intel.digest              # build and send today's digest
    .venv/bin/python -m career_intel.digest --dry-run    # write review/digest_<date>.html, send nothing
    .venv/bin/python -m career_intel.digest --test       # send a copy that does not count as shown

Layout:
  Apply this week   fit 7+ and a realistic reach from his actual job history (full cards)
  Stretch roles     fit 7+ but a step up from his current titles (short cards with steps to get there)
  Worth a look      fit 6, one line each with the main gap and the best move
  What to work on next, What you already have, Degrees, Credentials by role type, Market
Analysis sections all use one base: postings that fit 5+ ("fit roles") against all scored postings
("all roles"), since the scan began. System details appear only when something needs attention.

A posting appears in the job sections once (digest_items remembers it). Job text comes from
job_reads (nightly, fit 6+); degree results from degree_reads. --test and --dry-run record nothing.
"""
import argparse
import html
import logging
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from career_intel.config import PERSON, ROOT  # also loads .env
from career_intel.db import connect
from career_intel.discovery import GENERIC_TERMS
from career_intel.mailer import new_message_id, send
from career_intel.resume_picks import missing_words, not_on_resume
from career_intel.sources import load_settings

log = logging.getLogger("digest")

APPLY, STRETCH, LOOK = 5, 5, 6
FIT_BASE = 5                  # "fit roles" = postings scoring this or more
WORK_ON, HELD = 10, 10
FOLLOW_UP_DAYS = 10
STAGE = {"interested": "Interested", "docs_ready": "Documents ready", "applied": "Applied", "screening": "Phone screen",
         "interview": "Interview", "offer": "Offer", "accepted": "Accepted", "rejected": "Rejected", "withdrawn": "Withdrawn"}
TZ = ZoneInfo("America/Los_Angeles")
MARK = {"yes": "✓", "partial": "~", "no": "✗"}
COLOR = {"yes": "#1a7f37", "partial": "#9a6700", "no": "#cf222e"}
REACH = {"realistic": "#1a7f37", "stretch": "#9a6700", "long shot": "#cf222e"}
SHORT = {"Coordination and Project Management": "Coordination/PM", "Health Informatics and Information Systems":
         "Informatics", "AI and Automation": "AI", "No track": "Other roles"}
FAMILY = {"business_management": "Business / management", "computer_science_it_information_systems": "Computer science / IT",
          "data_statistics_math": "Data / statistics / math", "healthcare_admin_public_health": "Healthcare admin / public health",
          "finance_accounting_economics": "Finance / accounting / economics", "communications_marketing": "Communications / marketing",
          "engineering": "Engineering", "clinical_nursing_health_science": "Clinical / nursing / health science",
          "social_behavioral_science": "Social / behavioral science", "law_policy": "Public admin / law / policy",
          "education": "Education", "humanities_liberal_arts": "Humanities / liberal arts",
          "life_physical_science": "Life / physical science", "hr_organizational_development": "HR / organizational development",
          "other": "Other"}
OWN_FAMILY = PERSON["degree_family"]
# one name per item everywhere: Lean Six Sigma belts grouped, Epic variants grouped
NAME = """CASE WHEN requirement ~* 'six sigma|green belt|black belt' THEN 'Lean Six Sigma (any belt)'
               WHEN requirement ~* '^epic' THEN 'Epic' ELSE requirement END"""
ITEM_KINDS = "('certification','license','tool','skill')"

e = html.escape


# ── data ─────────────────────────────────────────────────────────────────────
class Data:
    def __init__(self, conn):
        self.conn = conn
        self.now = datetime.now(timezone.utc)
        last = conn.execute("SELECT sent_at FROM digests WHERE kind = 'daily' AND status = 'sent' "
                            "ORDER BY sent_at DESC LIMIT 1").fetchone()
        self.since = last["sent_at"] if last else self.now - timedelta(hours=24)
        self.watch = load_settings("watch")
        self.good = self.watch.good_fit_min_score

    def q(self, sql, *args):
        return self.conn.execute(sql, args).fetchall()

    def one(self, sql, *args):
        return self.conn.execute(sql, args).fetchone()

    def run(self):
        return self.one("SELECT * FROM runs WHERE kind = 'daily' ORDER BY id DESC LIMIT 1")

    # ── jobs ─────────────────────────────────────────────────────────────────
    def unseen(self, sections, where, limit, *args):
        """Scored postings matching `where` that no earlier digest showed in any of `sections`."""
        return self.q(f"""
            SELECT p.id, p.title, p.company, p.location, p.is_remote, p.local_area, p.job_url, p.apply_url,
                   (SELECT array_agg(DISTINCT g.job_url) FROM sightings g WHERE g.posting_id = p.id) AS boards,
                   p.salary_min, p.salary_max, p.salary_interval, p.first_seen,
                   s.fit, s.fit_reason, s.gap_summary, s.title_only, e.status AS employer_status,
                   j.summary, j.why_you, j.gap, j.reach, j.reach_reason, j.actions, j.top_move, j.resume, k.adjust
            FROM posting_scores s JOIN postings p ON p.id = s.posting_id
            LEFT JOIN employers e ON e.id = p.employer_id
            LEFT JOIN job_reads j ON j.posting_id = p.id
            LEFT JOIN resume_picks k ON k.posting_id = p.id
            WHERE p.filter_status = 'kept' AND ({where})
              AND NOT EXISTS (SELECT 1 FROM digest_items d JOIN digests g ON g.id = d.digest_id
                              WHERE d.posting_id = p.id AND d.section = ANY(%s)
                                AND g.kind = 'daily' AND g.status = 'sent')
            ORDER BY s.fit DESC, (e.status = 'Priority') DESC NULLS LAST, p.first_seen DESC
            LIMIT %s""", *args, sections, limit)

    def jobs(self):
        good = self.unseen(["top", "stretch"], "s.fit >= %s", 60, self.good)
        apply = [p for p in good if (p["reach"] or "realistic") == "realistic"]
        stretch = [p for p in good if p["reach"] in ("stretch", "long shot")]
        look = self.unseen(["look"], "s.fit = %s", 60, self.good - 1)
        absent = not_on_resume(self.conn, [p["id"] for p in good])
        cand = load_settings("candidate")
        for p in good + look:
            p["pay_flag"] = pay_flag(p, cand)
        for p in good:
            p["absent"] = missing_words(absent.get(p["id"], []))
        return apply, stretch, look

    # ── analysis (one base for every section) ────────────────────────────────
    def base(self):
        r = self.one(f"""SELECT min(first_seen) a, max(first_seen) b, count(*) n,
                                count(*) FILTER (WHERE fit >= {FIT_BASE}) f
                         FROM dash_postings WHERE fit IS NOT NULL""")
        now = datetime.now(TZ)   # nothing scored yet
        a, b = (r["a"] or now).astimezone(TZ), (r["b"] or now).astimezone(TZ)
        r["when"] = f"{a:%b %-d}–{b:%-d}" if a.month == b.month else f"{a:%b %-d}–{b:%b %-d}"
        return r

    def items(self):
        rows = self.q(f"""
            SELECT lower({NAME}) k, min({NAME}) AS name,
                   count(DISTINCT posting_id) FILTER (WHERE fit >= {FIT_BASE}) n,
                   count(DISTINCT posting_id) FILTER (WHERE fit >= {FIT_BASE} AND importance = 'required') req,
                   count(DISTINCT posting_id) FILTER (WHERE fit >= %s) good,
                   count(DISTINCT posting_id) market,
                   mode() WITHIN GROUP (ORDER BY you) you
            FROM dash_requirements WHERE fit IS NOT NULL AND kind IN {ITEM_KINDS}
            GROUP BY 1 HAVING count(DISTINCT posting_id) FILTER (WHERE fit >= {FIT_BASE}) > 0
            ORDER BY 3 DESC""", self.good)
        rows = [r for r in rows if r["k"].strip() not in GENERIC_TERMS]
        only = {r["k"]: r["n"] for r in self.q(f"""
            WITH unmet AS (SELECT posting_id, array_agg(DISTINCT lower({NAME})) r FROM dash_requirements
                           WHERE importance = 'required' AND you <> 'yes' AND fit >= {FIT_BASE}
                             AND kind IN {ITEM_KINDS} GROUP BY 1)
            SELECT r[1] AS k, count(*) n FROM unmet WHERE cardinality(r) = 1 GROUP BY 1""")}
        askers = defaultdict(list)
        for r in self.q(f"""SELECT lower({NAME}) k, best_track, count(DISTINCT posting_id) n FROM dash_requirements
                            WHERE fit >= {FIT_BASE} AND kind IN {ITEM_KINDS} GROUP BY 1, 2 ORDER BY 1, 3 DESC"""):
            askers[r["k"]].append(f'{SHORT.get(r["best_track"], r["best_track"])} {r["n"]}')
        example = {r["k"]: f'{r["title"]} ({r["company"]})' for r in self.q(f"""
            SELECT DISTINCT ON (lower({NAME})) lower({NAME}) k, p.title, p.company
            FROM dash_requirements d JOIN dash_postings p ON p.id = d.posting_id
            WHERE d.fit >= {FIT_BASE} AND d.kind IN {ITEM_KINDS}
            ORDER BY lower({NAME}), d.fit DESC, (d.importance = 'required') DESC, p.first_seen DESC""")}
        for r in rows:
            r["only"] = only.get(r["k"], 0)
            r["askers"], r["example"] = askers[r["k"]][:3], example.get(r["k"], "")
            # rank: required counts 3x, postings where it is the only gap 5x, good fits naming it 2x
            r["score"] = 3 * r["req"] + (r["n"] - r["req"]) + 5 * r["only"] + 2 * r["good"]
        lack = sorted([r for r in rows if r["you"] != "yes"], key=lambda r: -r["score"])
        held = [r for r in rows if r["you"] == "yes"]
        return lack, held

    def degrees(self):
        per = self.q(f"""SELECT posting_id, max(fit) fit,
                                max(CASE candidate WHEN 'yes' THEN 3 WHEN 'likely' THEN 2 ELSE 1 END) st,
                                bool_or(level IN ('master','doctorate')) master,
                                bool_or(level IN ('master','doctorate') AND importance = 'required') master_req
                         FROM dash_degrees WHERE level <> 'high_school' AND fit >= {FIT_BASE} GROUP BY 1""")
        fields = self.q(f"""SELECT f, count(DISTINCT posting_id) FILTER (WHERE fit >= {FIT_BASE}) n,
                                   count(DISTINCT posting_id) FILTER (WHERE fit >= {FIT_BASE} AND importance = 'required') req,
                                   count(DISTINCT posting_id) market
                            FROM dash_degrees, unnest(fields) f WHERE level <> 'high_school' AND fit IS NOT NULL
                            GROUP BY 1 HAVING count(DISTINCT posting_id) FILTER (WHERE fit >= {FIT_BASE}) > 0
                            ORDER BY 2 DESC""")
        named = self.one(f"""SELECT count(DISTINCT posting_id) n FROM dash_degrees
                             WHERE fit >= {FIT_BASE} AND level <> 'high_school' AND cardinality(fields) > 0""")["n"]
        tracks = self.q(f"""SELECT best_track, count(*) n, count(*) FILTER (WHERE st = 3) yes,
                                   count(*) FILTER (WHERE st = 2) likely, count(*) FILTER (WHERE st = 1) no
                            FROM (SELECT posting_id, min(best_track) best_track,
                                         max(CASE candidate WHEN 'yes' THEN 3 WHEN 'likely' THEN 2 ELSE 1 END) st
                                  FROM dash_degrees WHERE fit >= {FIT_BASE} AND level <> 'high_school' GROUP BY 1) x
                            WHERE best_track <> 'No track' GROUP BY 1 ORDER BY 2 DESC""")
        tfields = defaultdict(list)
        for r in self.q(f"""SELECT best_track, f, count(DISTINCT posting_id) n FROM dash_degrees, unnest(fields) f
                            WHERE fit >= {FIT_BASE} AND level <> 'high_school' GROUP BY 1, 2 ORDER BY 1, 3 DESC"""):
            tfields[r["best_track"]].append(r)
        return dict(per=per, fields=fields, named=named, tracks=tracks, tfields=tfields)

    def credentials(self):
        tracks = self.q(f"""SELECT best_track, count(*) FILTER (WHERE fit >= {FIT_BASE}) f, count(*) n
                            FROM dash_postings WHERE fit IS NOT NULL AND best_track <> 'No track'
                            GROUP BY 1 ORDER BY 3 DESC""")
        by = defaultdict(list)
        for r in self.q(f"""SELECT best_track, min({NAME}) AS name,
                                   count(DISTINCT posting_id) FILTER (WHERE fit >= {FIT_BASE}) n,
                                   count(DISTINCT posting_id) FILTER (WHERE fit >= {FIT_BASE} AND importance = 'required') req,
                                   count(DISTINCT posting_id) market, mode() WITHIN GROUP (ORDER BY you) you
                            FROM dash_requirements WHERE fit IS NOT NULL AND kind IN ('certification','license')
                            GROUP BY 1, lower({NAME})
                            HAVING count(DISTINCT posting_id) FILTER (WHERE fit >= {FIT_BASE}) > 0
                            ORDER BY 1, 5 DESC, 3 DESC"""):
            by[r["best_track"]].append(r)
        return tracks, by

    def market(self):
        return self.q("""SELECT best_track, count(*) n,
                                count(*) FILTER (WHERE first_seen >= now() - interval '7 days') wk
                         FROM dash_postings WHERE fit IS NOT NULL AND best_track <> 'No track'
                         GROUP BY 1 ORDER BY 2 DESC""")

    def applications(self):
        return self.q("""SELECT a.*, coalesce((SELECT max(event_on) FROM application_events e
                                                WHERE e.application_id = a.id), a.created_at::date) AS last_on,
                                (SELECT note FROM application_events e WHERE e.application_id = a.id
                                 ORDER BY e.id DESC LIMIT 1) AS note
                         FROM applications a WHERE stage NOT IN ('rejected', 'withdrawn', 'accepted')
                         ORDER BY array_position(ARRAY['offer','interview','screening','applied','docs_ready','interested'],
                                                 a.stage), last_on DESC""")

    # ── system ───────────────────────────────────────────────────────────────
    def problems(self):
        """Only what needs attention; a healthy day returns []."""
        out, run = [], self.run()
        if not run:
            return ["No scan has run yet."]
        started = run["started_at"].astimezone(TZ).strftime("%a %-I:%M %p")
        if run["started_at"] < self.now - timedelta(hours=20):
            out.append(f"No scan ran today. Last run: {started}.")
        elif run["finished_at"] is None:
            out.append(f"Today's scan (started {started}) was still running; its results show tomorrow.")
        elif run["ai_failed"]:
            out.append(f"{run['ai_failed']} postings failed AI scoring; they are retried tonight.")
        if (ROOT / "logs" / "score_batch.json").exists():
            out.append("A scoring batch is still running; it is collected on the next run.")
        for s in self.q("""SELECT DISTINCT ON (source) file_name, loaded_at, change_summary FROM source_versions
                           WHERE ok ORDER BY source, loaded_at DESC"""):
            if s["loaded_at"] > self.since:
                out.append(f'{s["file_name"]} changed: {"; ".join(s["change_summary"] or [])}')
        return out

    def discovery(self):
        return self.q("""SELECT kind, name, count, window_days, closest_track, example_posting_id
                         FROM discovery_candidates WHERE meets_threshold AND review = 'open'
                         ORDER BY kind, count DESC""")

    def monthly_due(self):
        r = self.one("""SELECT count(*) AS n FROM digests WHERE kind = 'daily' AND status = 'sent'
                        AND sent_at >= date_trunc('month', now())""")
        return r["n"] == 0


# ── html ─────────────────────────────────────────────────────────────────────
CSS_H2 = ("font:bold 17px Arial,sans-serif;color:#1f2328;margin:26px 0 6px;padding-bottom:4px;"
          "border-bottom:2px solid #1f2328")
CSS_H3 = "font:bold 14px Arial,sans-serif;color:#1f2328;margin:18px 0 4px"
CSS_P = "font:14px/1.45 Arial,sans-serif;color:#1f2328;margin:4px 0"
CSS_MUTED = "font:12px/1.4 Arial,sans-serif;color:#656d76"
CSS_TD = "font:13px Arial,sans-serif;padding:4px 8px;border-bottom:1px solid #eaeef2;vertical-align:top"
CSS_CARD = "border:1px solid #d0d7de;border-radius:6px;padding:10px 12px;margin:10px 0"


def h2(title, sub=""):
    s = f'<span style="font-weight:normal;color:#656d76;font-size:13px"> · {e(sub)}</span>' if sub else ""
    return f'<div style="{CSS_H2}">{e(title)}{s}</div>'


def badge(text, color):
    return (f'<span style="font:600 11px Arial,sans-serif;color:{color};border:1px solid {color};'
            f'border-radius:10px;padding:1px 7px;margin-left:4px;white-space:nowrap">{e(text)}</span>')


def pay(p):
    if not (p["salary_min"] or p["salary_max"]):
        return ""
    f = lambda v: f"${v / 1000:.0f}k" if v and v >= 1000 else (f"${v:.0f}" if v else "?")
    return f"{f(p['salary_min'])}–{f(p['salary_max'])}" + (" /hr" if p["salary_interval"] == "hourly" else "")


PER_YEAR = {"hourly": 2080, "daily": 260, "weekly": 52, "monthly": 12}


def pay_flag(p, cand):
    """His pay floor as a label, never a filter: under it only when the whole listed range is."""
    top = p["salary_max"] or p["salary_min"]
    if not top:
        return ""
    k = PER_YEAR.get(p["salary_interval"], 1)
    if cand.pay_minimum and top * k < cand.pay_minimum:
        return badge(f"under your ${cand.pay_minimum // 1000}k minimum", "#cf222e")
    if cand.pay_much_better and (p["salary_min"] or 0) * k >= cand.pay_much_better:
        return badge(f"pays ${cand.pay_much_better // 1000}k+", "#1a7f37")
    return ""


def where(p):
    return "Remote" if p["is_remote"] else ("Local area" if p["local_area"] else (p["location"] or ""))


def found(p, now):
    n = (now - p["first_seen"]).days
    return "found today" if n <= 0 else f"found {n} day{'s' if n > 1 else ''} ago"


def table(head, rows):
    th = "".join(f'<th style="{CSS_TD};text-align:left;color:#656d76;font-weight:600">{h}</th>' for h in head)
    tr = "".join("<tr>" + "".join(f'<td style="{CSS_TD}">{c}</td>' for c in r) + "</tr>" for r in rows)
    return f'<table style="border-collapse:collapse;width:100%"><tr>{th}</tr>{tr}</table>'


def mark(y):
    return f'<span style="color:{COLOR.get(y, "#656d76")};font-weight:bold">{MARK.get(y, "?")}</span>'


def pct(n, d):
    return f"{round(100 * n / d)}%" if d else "–"


BOARD = {"indeed": "Indeed", "glassdoor": "Glassdoor", "linkedin": "LinkedIn", "ziprecruiter": "ZipRecruiter", "google": "Google Jobs"}


def links(p):
    """[(label, address)]: the application page first, then each job board where the posting was seen."""
    out = [("Application page", p["apply_url"])] if p["apply_url"] else []
    for u in dict.fromkeys([p["job_url"], *(p["boards"] or [])]):
        name = next((v for k, v in BOARD.items() if f"{k}." in (urlsplit(u or "").hostname or "")), "Job posting")
        if u and u != p["apply_url"] and name not in [x for x, _ in out]:
            out.append((name, u))
    return out


def open_line(p):
    a = " · ".join(f'<a href="{e(u)}" style="color:#0969da">{e(n)}</a>' for n, u in links(p))
    return f'<div style="{CSS_P}"><b>Open:</b> {a}</div>' if a else ""


def heading(p, size=15):
    b = badge(f"fit {p['fit']}", "#0969da")
    if p["reach"]:
        b += badge(p["reach"], REACH[p["reach"]])
    if p["employer_status"] == "Priority":
        b += badge("priority employer", "#8250df")
    if p["title_only"]:
        b += badge("scored on title only", "#656d76")
    b += p["pay_flag"]
    return (f'<a href="{e(p["apply_url"] or p["job_url"] or "")}" style="font:bold {size}px Arial,sans-serif;color:#0969da;'
            f'text-decoration:none">{e(p["title"])}</a>{b}')


def line(label, text):
    return f'<div style="{CSS_P}"><b>{label}</b> {e(text or "")}</div>'


def send_lines(p):
    return ((line("Send:", p["resume"]) if p["resume"] else "")
            + (line("Have it, but not on this resume:", p["absent"]) if p["absent"] else "")
            + (line("Adjust:", p["adjust"]) if p["adjust"] else ""))


def meta(p, now):
    return " · ".join(x for x in (p["company"], where(p), pay(p), found(p, now), f"#{p['id']}") if x)


def card(p, now):
    top = f'<div style="{CSS_CARD}"><div>{heading(p)}</div><div style="{CSS_MUTED}">{e(meta(p, now))}</div>' + open_line(p)
    if not p["summary"]:  # no job read yet: fall back to the scorer's text
        return top + line("Why it fits:", p["fit_reason"]) + line("Gaps:", p["gap_summary"]) + "</div>"
    return (top + line("The job:", p["summary"]) + line("Why you:", p["why_you"]) + line("Gaps:", p["gap"])
            + line("Reach:", p["reach_reason"]) + send_lines(p) + "</div>")


def small_card(p, now):
    return (f'<div style="{CSS_CARD}"><div>{heading(p, 14)}</div><div style="{CSS_MUTED}">{e(meta(p, now))}</div>' + open_line(p)
            + line("The job:", p["summary"]) + line("Why you:", p["why_you"]) + line("Gap:", p["gap"])
            + line("To get there:", p["actions"]) + send_lines(p) + "</div>")


def look_row(p):
    role = (f'<a href="{e(p["apply_url"] or p["job_url"] or "")}" style="color:#0969da;text-decoration:none">{e(p["title"])}</a>{p["pay_flag"]}'
            f'<div style="{CSS_MUTED}">{e(p["company"] or "")} · {e(where(p))} · #{p["id"]}</div>'
            + (f'<div style="{CSS_MUTED}">{e(p["summary"])}</div>' if p["summary"] else "")
            + (f'<div style="{CSS_MUTED}">Send: {e(p["resume"])}</div>' if p["resume"] else ""))
    reach = badge(p["reach"], REACH[p["reach"]]) if p["reach"] else ""
    gap = e(p["gap"] or p["gap_summary"] or "")
    if p["top_move"]:
        gap += f'<div style="{CSS_P};margin-top:3px"><b>Best move:</b> {e(p["top_move"])}</div>'
    return [role, reach, gap]


def build(d: Data) -> tuple[str, str, dict]:
    apply_all, stretch_all, look_all = d.jobs()
    apply, stretch, look = apply_all[:APPLY], stretch_all[:STRETCH], look_all[:LOOK]
    b = d.base()
    FIT, ALL = b["f"], b["n"]
    lack, held = d.items()
    today = datetime.now(TZ).strftime("%a %b %-d")
    dash = os.environ.get("DASHBOARD_URL", "")

    parts = [f'<div style="max-width:720px;margin:0 auto;padding:8px 12px;font:14px Arial,sans-serif;color:#1f2328">',
             f'<div style="font:bold 21px Arial,sans-serif;margin:6px 0 2px">Career intel · {today}</div>',
             f'<div style="{CSS_P}"><b>{len(apply_all)} to apply</b> · {len(stretch_all)} stretch role'
             f'{"s" if len(stretch_all) != 1 else ""}'
             + (f' · top gap to close: <b>{e(lack[0]["name"])}</b>' if lack else "") + "</div>"]
    first = next((f' ("documents for {p["id"]}")' for p in apply + stretch + look), "")
    parts.append(f'<div style="{CSS_MUTED}">Reply to get a tailored resume and cover letter{first}, '
                 f'log an application, or ask a question.</div>')
    for msg in d.problems():
        parts.append(f'<div style="{CSS_P};color:#cf222e"><b>Note:</b> {e(msg)}</div>')

    # jobs
    parts.append(h2("Apply this week", f"fit {d.good}+, realistic reach"))
    parts += [card(p, d.now) for p in apply] or [f'<div style="{CSS_P}">No new ones today.</div>']
    if len(apply_all) > APPLY:
        parts.append(f'<div style="{CSS_MUTED}">{len(apply_all) - APPLY} more in the Fit dashboard.</div>')
    if stretch:
        parts.append(h2("Stretch roles", f"fit {d.good}+, a step up from your current titles"))
        parts += [small_card(p, d.now) for p in stretch]
    if look:
        parts.append(h2("Worth a look", f"fit {d.good - 1}"))
        parts.append(table(["Role", "Reach", "Main gap and best move"], [look_row(p) for p in look]))

    # applications in progress (logged by replying to the email)
    apps = d.applications()
    if apps:
        day, rows = datetime.now(TZ).date(), []
        for a in apps:
            idle = (day - a["last_on"]).days
            nxt = (f"No word for {idle} days: worth a follow-up" if a["stage"] == "applied" and idle >= FOLLOW_UP_DAYS else
                   "Documents ready, not logged as applied" if a["stage"] == "docs_ready" else a["note"] or "")
            rows.append([f'<b>{e(a["title"])}</b><div style="{CSS_MUTED}">{e(a["company"])}'
                         + (f' · #{a["posting_id"]}' if a["posting_id"] else "") + "</div>",
                         e(STAGE.get(a["stage"], a["stage"])), f'{a["last_on"]:%b %-d}', e(nxt)])
        parts += [h2("Your applications"), table(["Role", "Stage", "Since", "Next"], rows)]

    # what to work on next
    if lack:
        rows = [[f'<b>{e(r["name"])}</b>' + (f' <span style="color:{COLOR["partial"]}">(you have some)</span>'
                                              if r["you"] == "partial" else ""),
                 f'{r["n"]} <span style="{CSS_MUTED}">({pct(r["n"], FIT)})</span>', str(r["req"]),
                 str(r["only"] or "–"), pct(r["market"], ALL),
                 e(", ".join(r["askers"])) + (f'<div style="{CSS_MUTED}">e.g. {e(r["example"])}</div>'
                                              if r["example"] else "")] for r in lack[:WORK_ON]]
        parts += [h2("What to work on next"),
                  table(["Item you lack", "In fit roles", "Required", "Only gap in", "All roles", "Asked for by"], rows)]
        if len(lack) > 1:
            parts.append(f'<div style="{CSS_P};margin-top:8px"><b>What the numbers say:</b> {e(lack[0]["name"])} is in '
                         f'{pct(lack[0]["n"], FIT)} of fit roles; no other item you lack is above '
                         f'{pct(max(r["n"] for r in lack[1:]), FIT)}.</div>')
    if held:
        rows = [[e(r["name"]), f'{r["n"]} ({pct(r["n"], FIT)})', str(r["req"]), str(r["good"]), pct(r["market"], ALL)]
                for r in held[:HELD]]
        parts += [f'<div style="{CSS_H3}">What you already have that they ask for</div>',
                  table(["Item", "In fit roles", "Required", "In good fits", "All roles"], rows)]

    # degrees
    dg = d.degrees()
    if dg["per"]:
        st = defaultdict(int)
        for r in dg["per"]:
            st[r["st"]] += 1
        total = len(dg["per"])
        parts += [h2("Degrees"),
                  f'<div style="{CSS_P}"><b>{total}</b> fit roles mention a degree. Your BA '
                  f'<b style="color:{COLOR["yes"]}">qualifies in {st[3]}</b> ({pct(st[3], total)}), '
                  f'<b style="color:{COLOR["partial"]}">likely qualifies in {st[2]}</b> ({pct(st[2], total)}: related '
                  f'field or experience accepted), and <b style="color:{COLOR["no"]}">does not in {st[1]}</b>. '
                  f'{dg["named"]} name a field. A master\'s is mentioned in {sum(r["master"] for r in dg["per"])}, '
                  f'required in {sum(r["master_req"] for r in dg["per"])}.</div>']
        rows = [[e(FAMILY.get(r["f"], r["f"])) + (f' <span style="color:{COLOR["yes"]}">(yours)</span>'
                                                  if r["f"] == OWN_FAMILY else ""),
                 str(r["n"]), str(r["req"]), str(r["market"])] for r in dg["fields"][:10]]
        parts += [f'<div style="{CSS_H3}">Fields named</div>',
                  table(["Field", "In fit roles", "Required", "All roles"], rows)]
        rows = [[e(r["best_track"]), str(r["n"]),
                 f'<span style="color:{COLOR["yes"]}">{r["yes"]}</span> / <span style="color:{COLOR["partial"]}">'
                 f'{r["likely"]}</span> / <span style="color:{COLOR["no"]}">{r["no"]}</span>',
                 e(", ".join(f'{FAMILY.get(f["f"], f["f"]).split(" /")[0]} {f["n"]}'
                             for f in dg["tfields"][r["best_track"]][:3]) or "–")] for r in dg["tracks"]]
        parts += [f'<div style="{CSS_H3}">By role type</div>',
                  table(["Track", "Mention a degree", "Yours: yes / likely / no", "Top fields named"], rows)]

    # credentials by role type, ordered by market demand
    tracks, by = d.credentials()
    blocks = []
    for t in tracks:
        cr = by.get(t["best_track"], [])[:6]
        if not cr:
            continue
        rows = [[e(r["name"]), f'{r["n"]} ({pct(r["n"], t["f"])})', str(r["req"]), pct(r["market"], t["n"]),
                 mark(r["you"])] for r in cr]
        blocks.append(f'<div style="{CSS_P};margin-top:12px"><b>{e(t["best_track"])}</b> '
                      f'<span style="{CSS_MUTED}">{t["f"]} fit roles · {t["n"]} all</span></div>'
                      + table(["Credential", "In fit roles", "Required", "All roles", "You hold"], rows))
    if blocks:
        parts += [h2("Credentials by role type")] + blocks

    # market
    mk = d.market()
    if mk:
        parts += [h2("Market"),
                  f'<div style="{CSS_P}">Scored postings by track, {b["when"]}: '
                  + ", ".join(f'{e(r["best_track"])} {r["n"]}' + (f' ({r["wk"]} this week)' if r["wk"] != r["n"] else "")
                              for r in mk) + ".</div>"]

    # monthly review
    if d.monthly_due():
        disc = d.discovery()
        parts.append(h2("Monthly review: candidates to add", 'lines for WatchTracks.md "Candidates to add"'))
        if disc:
            label = {"new_title": "Title", "new_certification_or_tool": "Certification/tool", "new_company": "Company"}
            lines = [f"- {label.get(r['kind'], r['kind'])}: {r['name']} — {r['count']} postings in {r['window_days']} days"
                     + (f"; closest track: {r['closest_track']}" if r["closest_track"] else "")
                     + (f"; example #{r['example_posting_id']}" if r["example_posting_id"] else "") for r in disc]
            parts.append(f'<pre style="font:12px/1.5 Consolas,monospace;background:#f6f8fa;padding:10px;'
                         f'white-space:pre-wrap">{e(chr(10).join(lines))}</pre>')
        else:
            parts.append(f'<div style="{CSS_P}">Nothing crossed a threshold this month.</div>')

    # footer
    run = d.run()
    scan = (f'last scan {run["started_at"].astimezone(TZ):%a %-I:%M %p}, {run["status"]}' if run else "no scan yet")
    parts.append(f'<div style="{CSS_MUTED};margin-top:20px;border-top:1px solid #d0d7de;padding-top:8px">'
                 f'System: {e(scan)} · Fit roles = the {FIT} postings that fit you {FIT_BASE}+; all roles = {ALL:,} '
                 f'scored; {b["when"]}' + (f' · <a href="{e(dash)}" style="color:#0969da">dashboards</a>' if dash else "")
                 + "</div></div>")

    n_apply, n_stretch = len(apply_all), len(stretch_all)
    subject = (f"Career intel {datetime.now(TZ):%b %-d}: "
               + (f"{n_apply} to apply" if n_apply else "nothing new to apply to")
               + (f", {n_stretch} stretch role{'s' if n_stretch != 1 else ''}" if n_stretch else ""))
    shown = {"top": [p["id"] for p in apply], "stretch": [p["id"] for p in stretch], "look": [p["id"] for p in look]}
    return subject, "".join(parts), shown


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="write the HTML to review/, send nothing")
    ap.add_argument("--test", action="store_true", help="send, but don't mark postings as shown")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s")
    with connect() as conn:
        d = Data(conn)
        subject, body, shown = build(d)
        run = d.run()
        if a.dry_run:
            out = ROOT / "review" / f"digest_{datetime.now():%Y-%m-%d}.html"
            out.parent.mkdir(exist_ok=True)
            out.write_text(f"<!DOCTYPE html><meta charset='utf-8'><title>{e(subject)}</title>{body}")
            out.chmod(0o600)
            print(subject, "\n", out)
            return
        kind = "test" if a.test else "daily"
        status, err = "sent", None
        mid = new_message_id()
        try:
            send(subject, body, message_id=mid)
        except Exception as ex:  # record the failure, then fail the cron job
            status, err = "failed", f"{type(ex).__name__}: {ex}"[:500]
        row = conn.execute("INSERT INTO digests (kind, subject, run_id, status, error, message_id) "
                           "VALUES (%s,%s,%s,%s,%s,%s) RETURNING id",
                           (kind, subject, run["id"] if run else None, status, err, mid)).fetchone()
        if status == "sent":  # a test copy's list lets replies to it find the jobs; only daily ones count as shown
            for section, ids in shown.items():
                for pid in ids:
                    conn.execute("INSERT INTO digest_items VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                                 (row["id"], pid, section))
        conn.commit()
        print(subject, "→", status, err or "")
        if status != "sent":
            raise SystemExit(1)


if __name__ == "__main__":
    main()
