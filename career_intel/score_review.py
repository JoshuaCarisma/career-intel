"""The Phase 3 check: the candidate scores a sample of postings, and we compare with the AI.

    .venv/bin/python -m career_intel.score_review export          # writes review/scoring_review_<date>.xlsx
    .venv/bin/python -m career_intel.score_review import FILE     # reads his answers, prints agreement

The sample is spread across fit scores and tracks, so it shows where the AI is too generous
and where it is too strict, not just the top of the list. His scores are stored in
score_reviews, which later prompt versions can be tested against.
"""
import datetime as dt
import random
import sys
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

from career_intel.config import ROOT
from career_intel.db import connect
from career_intel.score import PROMPT_VERSION

REVIEW_DIR = ROOT / "review"
# how many postings to take from each fit band, 25 in all
BANDS = [((9, 10), 4), ((7, 8), 7), ((5, 6), 7), ((3, 4), 5), ((1, 2), 2)]

COLUMNS = [  # header, width
    ("ID", 7), ("Title", 34), ("Company", 22), ("Link", 12), ("AI track", 14), ("AI seniority", 14),
    ("AI fit", 7), ("Your fit (1-10)", 10), ("AI reason", 55), ("AI gaps", 45),
    ("Gaps right? (Y/N)", 10), ("Automation risk", 10), ("Requirements found", 70), ("Your notes", 45),
]


def sample(conn) -> list[dict]:
    rows = conn.execute(
        """SELECT p.id, p.title, p.company, p.job_url, s.id score_id, s.fit, s.fit_reason, s.gap_summary,
                  s.seniority, s.best_track, s.automation_risk, s.automation_reason, s.title_only
           FROM posting_scores s JOIN postings p ON p.id = s.posting_id
           WHERE s.prompt_version = %s AND NOT s.title_only""", (PROMPT_VERSION,)).fetchall()
    rng = random.Random(20261214)
    picked, spare = [], []
    for (lo, hi), n in BANDS:
        band = [r for r in rows if lo <= r["fit"] <= hi]
        rng.shuffle(band)
        band.sort(key=lambda r: r["best_track"])           # spread tracks: round-robin by track
        by_track: dict[str, list] = {}
        for r in band:
            by_track.setdefault(r["best_track"], []).append(r)
        order = []
        while any(by_track.values()):
            for t in list(by_track):
                if by_track[t]:
                    order.append(by_track[t].pop())
        picked += order[:n]
        spare += order[n:]
    rng.shuffle(spare)
    picked += spare[:25 - len(picked)]                     # fill if a band ran short
    rng.shuffle(picked)                                     # so he doesn't see them sorted by AI fit
    return picked


def requirements_text(conn, score_id: int) -> str:
    reqs = conn.execute("""SELECT kind, name, importance, meets FROM posting_requirements WHERE score_id = %s
                           ORDER BY importance DESC, kind, name""", (score_id,)).fetchall()
    mark = {"yes": "✓", "partial": "~", "no": "✗"}
    return "\n".join(f"{mark[r['meets']]} {r['name']} ({r['importance']})" for r in reqs)


def export() -> Path:
    REVIEW_DIR.mkdir(exist_ok=True)
    path = REVIEW_DIR / f"scoring_review_{dt.date.today():%Y-%m-%d}.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Review"
    with connect() as conn:
        rows = sample(conn)
        ws.append([h for h, _ in COLUMNS])
        for r in rows:
            ws.append([r["id"], r["title"], r["company"], r["job_url"], r["best_track"], r["seniority"],
                       r["fit"], None, r["fit_reason"], r["gap_summary"], None,
                       f"{r['automation_risk']}: {r['automation_reason']}", requirements_text(conn, r["score_id"]),
                       None])
    yellow = PatternFill("solid", fgColor="FFF2CC")
    for i, (_, width) in enumerate(COLUMNS, start=1):
        ws.column_dimensions[ws.cell(1, i).column_letter].width = width
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        link = row[3]
        if link.value:
            link.hyperlink, link.value, link.style = link.value, "open", "Hyperlink"
        for c in (row[7], row[10], row[13]):  # his columns
            c.fill = yellow
    fit_dv = DataValidation(type="whole", operator="between", formula1="1", formula2="10", allow_blank=True)
    yn_dv = DataValidation(type="list", formula1='"Y,N"', allow_blank=True)
    ws.add_data_validation(fit_dv)
    ws.add_data_validation(yn_dv)
    fit_dv.add(f"H2:H{ws.max_row}")
    yn_dv.add(f"K2:K{ws.max_row}")
    ws.freeze_panes = "C2"

    guide = wb.create_sheet("How to review")
    for line in [
        "For each row, open the link if needed, then fill the yellow cells:",
        "  Your fit (1-10): your own score, before or after looking at the AI's. 7+ means you'd seriously consider it.",
        "  Gaps right? Y if the AI's gap line is fair, N if it missed or invented a gap.",
        "  Your notes: anything the AI got wrong (level, track, a requirement you do or don't meet).",
        "",
        "Fit scale the AI uses: 9-10 strong match · 7-8 good fit · 5-6 plausible · 3-4 weak · 1-2 wrong field/level or blocked.",
        "Requirements: ✓ you meet it · ~ partly · ✗ you don't. Certifications and tools come from your profile, not the AI.",
        "",
        "Phase 3 is done when most of your scores are within 1 point of the AI's and the gap lines hold up.",
        "Save the file and tell Claude where it is; it will be read with: python -m career_intel.score_review import FILE",
    ]:
        guide.append([line])
    guide.column_dimensions["A"].width = 120
    wb.save(path)
    return path


def import_review(path: str) -> dict:
    ws = load_workbook(path)["Review"]
    head = [c.value for c in ws[1]]
    col = {h: i for i, h in enumerate(head)}
    answers = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        if row[col["ID"]] is None:
            continue
        mine = row[col["Your fit (1-10)"]]
        answers.append(dict(posting_id=int(row[col["ID"]]), ai_fit=row[col["AI fit"]],
                            my_fit=int(mine) if mine not in (None, "") else None,
                            gaps_ok=(str(row[col["Gaps right? (Y/N)"]] or "").strip().upper()[:1] or None),
                            notes=row[col["Your notes"]]))
    with connect() as conn, conn.transaction():
        for a in answers:
            conn.execute("""INSERT INTO score_reviews (posting_id, prompt_version, ai_fit, my_fit, gaps_ok, notes)
                            VALUES (%(posting_id)s, %(pv)s, %(ai_fit)s, %(my_fit)s, %(gaps_ok)s, %(notes)s)
                            ON CONFLICT (posting_id, prompt_version) DO UPDATE SET ai_fit = EXCLUDED.ai_fit,
                              my_fit = EXCLUDED.my_fit, gaps_ok = EXCLUDED.gaps_ok, notes = EXCLUDED.notes,
                              reviewed_at = now()""", {**a, "pv": PROMPT_VERSION})
    scored = [a for a in answers if a["my_fit"] is not None]
    diffs = [a["ai_fit"] - a["my_fit"] for a in scored]
    gaps = [a["gaps_ok"] for a in answers if a["gaps_ok"] in ("Y", "N")]
    return {
        "reviewed": len(scored),
        "within_1_point": sum(abs(d) <= 1 for d in diffs),
        "ai_higher_by_2plus": sum(d >= 2 for d in diffs),
        "ai_lower_by_2plus": sum(d <= -2 for d in diffs),
        "mean_difference_ai_minus_you": round(sum(diffs) / len(diffs), 2) if diffs else None,
        "good_fit_agreement": sum((a["ai_fit"] >= 7) == (a["my_fit"] >= 7) for a in scored),
        "gaps_right": f"{gaps.count('Y')} of {len(gaps)}",
    }


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "export":
        print(export())
    elif len(sys.argv) == 3 and sys.argv[1] == "import":
        print(import_review(sys.argv[2]))
    else:
        print(__doc__)
