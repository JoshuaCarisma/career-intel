"""Working by email: read the candidate's replies in career-intel threads, act on them, answer in the same thread.

    python -m career_intel.thread            # one pass (cron, every 3 minutes: scripts/run_thread.sh)
    python -m career_intel.thread --try 12 "resume for 2129"   # show what it would do in digest 12's thread; changes nothing

Only [Gmail]/Sent Mail is read, so a message counts only if it was sent from his own account. For other mail nothing
but the headers is looked at. A message's work and its answer are committed together; the answer is then sent
from the queue, so a mail failure never repeats the work.
"""
import argparse
import email
import email.policy
import html
import imaplib
import json
import logging
import os
import re
from datetime import date, datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from pypdf import PdfReader
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from . import banks, documents, resume_picks
from .config import PERSON, ROOT
from .db import connect
from .digest import CSS_H2, CSS_MUTED, CSS_P, STAGE
from .docx_edit import Resume
from .resumes import resumes
from .mailer import MARK, new_message_id, send

log = logging.getLogger("thread")
TZ = ZoneInfo("America/Los_Angeles")
MAX_JOBS = 6                 # documents per message; more are listed and left for the next reply
MAX_TRIES = 3
INBOX_DIR = ROOT / "resumes" / "received"
e = html.escape
Stage = Literal["", "interested", "applied", "screening", "interview", "offer", "accepted", "rejected", "withdrawn"]


# ── what he meant ────────────────────────────────────────────────────────────
class Held(BaseModel):
    kind: Literal["tool", "license"]
    name: str = Field(description="Its common standard name, e.g. 'Microsoft Project', 'Driver\'s license'")
    level: Literal["yes", "partial"] = Field(description="partial: only trained in it, studied it or used it lightly; yes: has used it for real work, or holds the license")


class Action(BaseModel):
    type: Literal["make_documents", "log_status", "bank_add", "bank_drop", "show_bank", "todo_add", "todo_done", "todo_drop", "show_todo", "file_received", "answer"]
    posting_id: int = Field(description="The job's number from the lists; 0 if it isn't there")
    application_id: int = Field(description="A-number of an existing application; 0 if none")
    company: str = Field(description="Only for a job that isn't in the lists")
    title: str = Field(description="Only for a job that isn't in the lists")
    documents: Literal["", "resume", "cover_letter", "both"]
    base_resume: str = Field(description="One of his four resume names, Classic or Functional plus Technical or Leadership (e.g. 'Functional Leadership'; 'traditional' means Classic), whenever he "
                                         "names one: to start from, as the one he sent with an application, or as the one a file replaces")
    instructions: str = Field(description="make_documents: what he wants, in his own words, including any facts he gives for this job")
    stage: Stage = Field(description="log_status only")
    event_date: str = Field(description="log_status: the date it happened, YYYY-MM-DD; today if he doesn't say. "
                                        "For an interview that is scheduled, still the date he told you; put the interview time in note")
    note: str = Field(description="log_status: details worth keeping that the other fields don't hold (who, when, what's next). "
                                  "Short, no final period, often empty")
    bank_kind: Literal["", "fact", "story", "preference", "rule"]
    bank_text: str = Field(description="bank_add: one clear self-contained statement about him, only what he said")
    holds: list[Held] = Field(description="bank_add of a fact: every tool, system or license he says he HAS or can use now. For a suite, also list its "
                                          "well-known products and its other common names, one entry each. Never plans, certifications, skills or anything he lacks. Often empty")
    sent_suggested: bool = Field(description="True if he says he sent the resume the email suggested or recommended")
    bank_ids: list[int] = Field(description="bank_drop: B-numbers to drop. todo_done and todo_drop: T-numbers")
    todo_text: str = Field(description="todo_add: the task, short and clear on its own, starting with a verb, addressed to him ('your resume'), "
                                       "no final period")
    attachment: str = Field(description="file_received: the attached file's name")
    question: str = Field(description="answer: what he is asking")


class Reading(BaseModel):
    actions: list[Action]
    unclear: str = Field(description="A short question back to him, only if something can't be acted on without it. Otherwise empty.")


READ = """Read the candidate's latest email in this job-search thread and turn it into actions.

- make_documents: he wants a resume, a cover letter or both for a job, or changes to ones already made. One action per job. If he
  just says "resume" for a new job, that is resume only; "documents", "application" or "catered resume and cover letter" is both.
- log_status: which resume he sent counts too. Set base_resume if he names one of the four, or sent_suggested if he says he sent the
  suggested one. If he only tells you which resume he sent for an application that is already logged, leave stage empty.
- log_status: something happened with an application (applied, a call, an interview, an offer, a rejection, or he withdrew).
  One action per event: "applied, and they already called" is two actions, applied first. A recruiter call or phone screen is "screening". A correction is just a new log_status with the right stage.
- bank_add: he states something lasting about himself (fact or story), or how he wants documents written from now on (preference
  or rule). A tool or license he has is always its own fact. An instruction meant for one job only is not a bank_add. If he has now asked for the same kind of edit several times
  (see his past instructions), also add it as a preference.
- bank_drop: he rejects or takes back saved entries. If he corrects one, drop it and bank_add the corrected version.
- todo_add: he wants to do or fix something later on his own resumes, cover letters, portfolio or website ("add this to my resume
  to-do list", "this should go on my resume"). One action per task, only tasks he names. If it is already on the
  list, still add it, with todo_text copied exactly from the list. Not a preference.
  If the email also says he has or did something that isn't saved yet, add that as a bank_add fact too.
- todo_done: he finished tasks on the list. todo_drop: he wants tasks off the list without doing them. show_todo: he wants to see it.
- show_bank: he wants to see what is stored about him.
- file_received: there is an attachment: a new version of one of his four resumes (set base_resume), or a resume
  or letter for one job: his edited copy, or exactly what he submitted, Word or PDF (set the job and documents = resume or cover_letter;
  if he applied, also add log_status).
- answer: he asks a question.

Match jobs by number, company or title. If a name fits more than one job, or no job, use unclear instead of guessing; a job he
found elsewhere is fine if he gives company and title. Never add actions he didn't ask for."""


def strip_quotes(text: str) -> str:
    text = text.replace("\r\n", "\n").replace(" ", " ")
    text = re.sub(r"(?ms)^On [^\n]{5,200}(?:\n(?!>)[^\n]{0,200}){0,2}?wrote:[ \t]*$", "", text)
    return "\n".join(l for l in text.split("\n") if not l.startswith(">")).strip()


def jobs_for(conn, thrid, digest_id, text) -> str:
    ids = {r["posting_id"] for r in conn.execute("SELECT posting_id FROM digest_items WHERE digest_id = %s", (digest_id,))}
    shown = set(ids)
    ids |= {int(x) for x in re.findall(r"\b\d{1,6}\b", text)}
    named = conn.execute("""SELECT p.id FROM postings p JOIN posting_scores s ON s.posting_id = p.id
                            WHERE p.filter_status = 'kept' AND length(p.company) > 3 AND s.fit >= 4
                              AND %s ILIKE '%%' || split_part(p.company, ',', 1) || '%%'
                            ORDER BY s.fit DESC, p.first_seen DESC LIMIT 15""", (text,)).fetchall()
    ids |= {r["id"] for r in named}
    rows = conn.execute("""SELECT p.id, p.title, p.company, s.fit, j.reach, j.summary, j.gap, coalesce(k.format || ' ' || k.emphasis, j.resume) AS resume, k.adjust, coalesce(p.apply_url, p.job_url) AS job_url
                           FROM postings p LEFT JOIN resume_picks k ON k.posting_id = p.id LEFT JOIN posting_scores s ON s.posting_id = p.id
                           LEFT JOIN job_reads j ON j.posting_id = p.id WHERE p.id = ANY(%s) ORDER BY s.fit DESC NULLS LAST""",
                        (list(ids),)).fetchall()
    absent = resume_picks.not_on_resume(conn, [r["id"] for r in rows])
    apps = conn.execute("""SELECT a.*, (SELECT string_agg(ev.event_on || ' ' || ev.stage || coalesce(': ' || ev.note, ''), '; ' ORDER BY ev.id)
                                         FROM application_events ev WHERE ev.application_id = a.id) AS history,
                                  d.version, d.base_resume, k.format || ' ' || k.emphasis AS suggested
                           FROM applications a LEFT JOIN resume_picks k ON k.posting_id = a.posting_id LEFT JOIN documents d ON d.id = a.resume_doc_id ORDER BY a.id DESC LIMIT 80""").fetchall()
    return ("Jobs:\n" + "\n".join(
        f"#{r['id']}{' (in this email)' if r['id'] in shown else ''} {r['title']} at {r['company']}; fit {r['fit']}, {r['reach'] or 'reach unknown'}; "
        f"suggested resume {r['resume'] or 'unknown'}; {r['summary'] or ''} Gap: {r['gap'] or 'n/a'}"
        + (f" Has, but not on that resume: {resume_picks.missing_words(absent[r['id']])}." if absent.get(r["id"]) else "")
        + (f" Suggested edits: {r['adjust']}" if r["adjust"] else "") for r in rows)
        + "\n\nHis applications:\n" + ("\n".join(
            f"A{a['id']} (#{a['posting_id'] or 'none'}) {a['title']} at {a['company']}: {a['stage']}; "
            f"resume sent {a['resume_sent'] or 'not known'}; suggested {a['resume_suggested'] or a['suggested'] or 'none'}; "
            + (f"tailored v{a['version']} from {a['base_resume']}; " if a["version"] else "") +
            f"{'his copy is on file; ' if a['sent_file'] else ''}"
            f"{a['history'] or ''}" for a in apps) or "none yet")
        + "\n\n" + resume_picks.results(conn))


def context(conn, m, thread, files) -> str:
    past = conn.execute("SELECT direction, body FROM thread_messages WHERE thrid = %s AND id <> %s ORDER BY id DESC LIMIT 10",
                        (m["thrid"], m["id"])).fetchall()[::-1]
    talk = "\n\n".join(f"[{'the candidate' if r['direction'] == 'in' else 'System'}]\n"
                       + (r["body"] if r["direction"] == "in" else BeautifulSoup(r["body"], "html.parser").get_text(" ", strip=True))[:2500]
                       for r in past)
    saved = banks.entries(conn, "active")
    edits = conn.execute("SELECT DISTINCT instructions FROM documents WHERE instructions <> '' ORDER BY 1 LIMIT 25").fetchall()
    return (f"Today is {datetime.now(TZ):%A %Y-%m-%d}. Thread: {thread['subject']}\n\n{jobs_for(conn, m['thrid'], thread['digest_id'], m['body'])}\n\n"
            "Saved bank entries:\n"
            + ("\n".join(f"B{r['id']} {r['kind']}: {r['text']}" for r in saved) or "none")
            + "\n\nHis resume to-do list:\n" + ("\n".join(f"T{r['id']}: {r['text']}" for r in banks.todos(conn)) or "empty")
            + "\n\nHis past document instructions:\n" + ("\n".join("- " + r["instructions"][:200] for r in edits) or "none")
            + f"\n\nEarlier in this thread:\n{talk or 'nothing'}\n\n"
            f"His attachments: {', '.join(files) or 'none'}\n\n<his_email>\n{m['body']}\n</his_email>")


# ── doing it ─────────────────────────────────────────────────────────────────
class Unclear(Exception):
    pass


def application(conn, a: Action, m) -> dict:
    """The application this action is about, created on first mention."""
    if a.application_id:
        row = conn.execute("SELECT * FROM applications WHERE id = %s", (a.application_id,)).fetchone()
        if row:
            return row
    if a.posting_id:
        p = conn.execute("SELECT * FROM postings WHERE id = %s", (a.posting_id,)).fetchone()
        if p and p["duplicate_of"]:
            p = conn.execute("SELECT * FROM postings WHERE id = %s", (p["duplicate_of"],)).fetchone()
        if not p:
            raise Unclear(f"I don't have a job #{a.posting_id}. Which one did you mean?")
        row = conn.execute("SELECT * FROM applications WHERE posting_id = %s", (p["id"],)).fetchone()
        return row or conn.execute(
            "INSERT INTO applications (posting_id, company, title, job_url, description, stage, thrid) "
            "VALUES (%s,%s,%s,%s,%s,'interested',%s) RETURNING *",
            (p["id"], p["company"] or "Unknown employer", p["title"], p.get("apply_url") or p["job_url"], p["description"], m["thrid"])).fetchone()
    if a.company and a.title:
        row = conn.execute("SELECT * FROM applications WHERE lower(company) = lower(%s) AND lower(title) = lower(%s)",
                           (a.company, a.title)).fetchone()
        pasted = m["body"] if len(m["body"]) > 800 else None   # he pasted the posting
        return row or conn.execute("INSERT INTO applications (company, title, description, stage, thrid) "
                                   "VALUES (%s,%s,%s,'interested',%s) RETURNING *",
                                   (a.company, a.title, pasted, m["thrid"])).fetchone()
    raise Unclear("Which job did you mean? The number from the email (like #2129) works best.")


def event(conn, app, stage, on, note, m):
    conn.execute("INSERT INTO application_events (application_id, stage, event_on, note, message_id) VALUES (%s,%s,%s,%s,%s)",
                 (app["id"], stage, on, note or None, m["id"]))
    conn.execute("UPDATE applications SET stage = %s, updated_at = now(), "
                 "applied_on = CASE WHEN %s = 'applied' THEN %s ELSE applied_on END WHERE id = %s", (stage, stage, on, app["id"]))


def p_(s):
    return f'<div style="{CSS_P}">{s}</div>'


def ul(items):
    return f'<ul style="{CSS_P};padding-left:20px">' + "".join(f"<li>{e(i)}</li>" for i in items) + "</ul>"


def job_head(app):
    n = f' <span style="{CSS_MUTED}">#{app["posting_id"]}</span>' if app["posting_id"] else ""
    return f'<div style="{CSS_H2}">{e(app["title"])}, {e(app["company"])}{n}</div>'


class Answer(BaseModel):
    paragraphs: list[str] = Field(description="Plain text, no markdown")


def do_documents(conn, w, a, m):
    app = application(conn, a, m)
    names = list(resumes())
    prev = documents.latest(conn, app["id"], "resume")
    read = conn.execute("SELECT resume FROM job_reads WHERE posting_id = %s", (app["posting_id"],)).fetchone()
    variant = next((x for x in (a.base_resume, prev and prev["base_resume"], read and read["resume"]) if x in names), names[0])
    if len(app["description"] or "") < 300:
        raise Unclear(f"I don't have the full posting for {app['title']} at {app['company']}. "
                      "Paste its text in a reply and I'll write the documents.")
    r = documents.make(conn, w, app, a.documents or "both", variant, a.instructions, m["id"])
    if app["stage"] == "interested":
        event(conn, app, "docs_ready", datetime.now(TZ).date(), "", m)
    label = {"resume": "Resume", "cover_letter": "Cover letter"}
    out = [job_head(app), p_("<b>Attached:</b> " + e(", ".join(f"{label[k]} v{v}" for k, v in r["versions"].items()))
                             + f" (from {e(r['base'])})"), p_("<b>What changed</b>") + ul(r["changes"])]
    if r["gaps"]:
        out.append(p_("<b>They ask for, and I left out</b>") + ul(r["gaps"]))
    if r["flags"]:
        out.append(p_('<b style="color:#cf222e">Check before sending</b>') + ul(r["flags"]))
    if r["question"]:
        # kept for resume work (python -m career_intel.banks questions); never shown in the email
        banks.add(conn, "question", f"{r['question']} (came up for {app['title']}, {app['company']})", m["id"])
    return "".join(out), r["files"]


class Prep(BaseModel):
    likely_questions: list[str] = Field(description="5 questions this employer is likely to ask, each followed by the real example of his to use")
    know_first: list[str] = Field(description="3 things from the posting to have ready")
    weak_spot: str = Field(description="The gap they'll probe and an honest way to answer")
    ask_them: list[str] = Field(description="3 good questions for him to ask")


def which_resume(conn, a, app) -> str:
    """Record what he sent next to what was suggested; returns the words for the answer."""
    k = conn.execute("SELECT format || ' ' || emphasis AS name FROM resume_picks WHERE posting_id = %s", (app["posting_id"],)).fetchone()
    suggested = k and k["name"]
    app = conn.execute("SELECT * FROM applications WHERE id = %s", (app["id"],)).fetchone()   # a file in this email may have changed it
    doc = conn.execute("SELECT * FROM documents WHERE id = %s", (app["resume_doc_id"],)).fetchone()
    named = a.base_resume if a.base_resume in resumes() else suggested if a.sent_suggested else None
    if doc and doc["source"] == "system" and named and named != doc["base_resume"]:
        doc = None                                     # he sent one of his own instead of the tailored one
        conn.execute("UPDATE applications SET resume_doc_id = NULL WHERE id = %s", (app["id"],))
    variant = named or (doc and doc["base_resume"]) or app["resume_variant"]
    copy = " (your copy is saved)" if app["sent_file"] else ""
    tail = f" v{doc['version']}" if doc and doc["source"] == "system" else ""
    conn.execute("UPDATE applications SET resume_suggested = %s, resume_variant = %s, resume_sent = %s WHERE id = %s",
                 (suggested, variant, f"{variant}{tail}" if variant else None, app["id"]))
    if not variant:
        return "Which resume did you send" + (f"? I suggested {e(suggested)}" if suggested else "?") + copy
    if tail and not named:
        return f"Resume: tailored v{doc['version']}, from {e(variant)}. If you sent another one, tell me"
    return f"Resume: {e(variant)}" + (", as suggested" if variant == suggested else f"; I had suggested {e(suggested)}" if suggested else "") + copy


def do_status(conn, w, a, m):
    app = application(conn, a, m)
    if not a.stage and (a.base_resume or a.sent_suggested) and app["applied_on"]:
        return p_(f"Noted for <b>{e(app['title'])}, {e(app['company'])}</b>. {which_resume(conn, a, app)}."), ""
    if not a.stage:
        raise Unclear(f"What happened with {app['title']} at {app['company']}?")
    try:
        on = date.fromisoformat(a.event_date)
    except ValueError:
        on = datetime.now(TZ).date()
    event(conn, app, a.stage, on, a.note, m)
    line = f"<b>{e(app['title'])}, {e(app['company'])}:</b> {e(STAGE[a.stage].lower())}, {on:%b %-d}" + (f". {e(a.note)}" if a.note else "")
    if a.stage == "applied":
        line += ". " + which_resume(conn, a, app)

    extra = ""
    if a.stage in ("screening", "interview"):
        doc = conn.execute("SELECT file_path FROM documents WHERE id = %s", (app["resume_doc_id"],)).fetchone()
        sent = (file_text(ROOT / app["sent_file"]) if app["sent_file"] else Resume(ROOT / doc["file_path"]).text() if doc
                else f"One of his standard resumes: {app['resume_sent'] or 'unknown which'}")
        x = w.ask(f"Prepare the candidate for a {STAGE[a.stage].lower()} for this job. Use only true examples from the banks. Address him as 'you'. "
                  f"Keep every item to one or two sentences.\n\nWhat he said: {a.note}\n\n<posting>\n{app['title']} at {app['company']}\n{(app['description'] or 'not available')[:12000]}\n"
                  f"</posting>\n\nThe resume they have:\n{sent}", Prep)
        extra = (job_head(app).replace(e(app["title"]), "Prep: " + e(app["title"]), 1)
                 + p_("<b>Likely questions, and what to use</b>") + ul(x.likely_questions) + p_("<b>Have ready</b>") + ul(x.know_first)
                 + p_(f"<b>Weak spot:</b> {e(x.weak_spot)}") + p_("<b>Ask them</b>") + ul(x.ask_them))
    return p_("Logged: " + line + ("" if line.endswith("?") else ".")), extra


def file_text(path: Path) -> str:
    """Text of what he submitted, for interview prep; the only time a saved PDF is read."""
    if path.suffix.lower() == ".docx":
        return Resume(path).text()
    try:
        text = "\n".join(p.extract_text() or "" for p in PdfReader(path).pages[:6]).strip()
    except Exception:  # noqa: BLE001 - a damaged PDF shouldn't stop the prep
        text = ""
    return text[:15000] or "(His PDF couldn't be read.)"


def do_file(conn, a, m, files):
    path = next((f for f in files if Path(f).name.lower() == a.attachment.lower()), None)
    for_job = a.documents and (a.posting_id or a.application_id or a.company)
    pdf = bool(path) and path.lower().endswith(".pdf")
    if not path or not (pdf or path.lower().endswith(".docx")):
        raise Unclear("I can take resumes and letters as Word files (.docx) or PDFs.")
    if pdf:
        if not for_job:
            raise Unclear(f"I need the Word version (.docx) of {a.attachment} to replace one of your four resumes. "
                          "If it's what you sent for a job, tell me which job.")
        if not (ROOT / path).read_bytes()[:1024].lstrip().startswith(b"%PDF-"):
            raise Unclear(f"I couldn't open {a.attachment} as a PDF.")
        app = application(conn, a, m)
        col, what = ("sent_cover_file", "cover letter") if a.documents == "cover_letter" else ("sent_file", "resume")
        conn.execute(f"UPDATE applications SET {col} = %s, updated_at = now() WHERE id = %s", (path, app["id"]))
        return p_(f"Saved your {what} for {e(app['title'])}, {e(app['company'])}.")
    try:
        doc = Resume(ROOT / path)
        ok = sum(p.editable for p in doc.paras) >= 4 and PERSON["name"].upper() in doc.text().upper()
    except Exception:  # noqa: BLE001 - any unreadable file gets the same answer
        ok = False
    if for_job:
        app, kind = application(conn, a, m), "cover_letter" if a.documents == "cover_letter" else "resume"
        if kind == "resume" and not ok:
            raise Unclear(f"I couldn't read {a.attachment} as a resume.")
        prev = documents.latest(conn, app["id"], kind)
        v = (prev["version"] if prev else 0) + 1
        row = conn.execute("INSERT INTO documents (application_id, kind, version, source, base_resume, base_path, file_path, message_id) "
                           "VALUES (%s,%s,%s,'candidate',%s,%s,%s,%s) RETURNING id",
                           (app["id"], kind, v, prev["base_resume"] if prev else a.base_resume or None, path, path, m["id"])).fetchone()
        col = "resume_doc_id" if kind == "resume" else "cover_doc_id"
        sent = "sent_file" if kind == "resume" else "sent_cover_file"
        conn.execute(f"UPDATE applications SET {col} = %s, {sent} = %s WHERE id = %s", (row["id"], path, app["id"]))
        return p_(f"Saved your copy as v{v} for {e(app['title'])}, {e(app['company'])}. Further changes start from it.")
    if a.base_resume not in resumes():
        raise Unclear(f"Which of your resumes does {a.attachment} replace: {', '.join(resumes())}? Or which job is it for?")
    if not ok:
        raise Unclear(f"I couldn't read {a.attachment} as a resume, so nothing was replaced.")
    cur = documents.base_file(a.base_resume)
    keep = ROOT / "resumes" / "versions" / f"{cur.stem}_until_{datetime.now(TZ):%Y-%m-%d_%H%M%S}.docx"
    keep.parent.mkdir(parents=True, exist_ok=True)
    keep.write_bytes(cur.read_bytes())
    # earlier tailored versions were built on the old file: point them at the kept copy
    conn.execute("UPDATE documents SET base_path = %s WHERE base_path = %s", (str(keep.relative_to(ROOT)), str(cur.relative_to(ROOT))))
    cur.write_bytes((ROOT / path).read_bytes())
    return p_(f"Your {e(a.base_resume)} resume is replaced with {e(a.attachment)}. The old one is kept. "
              "New jobs are scored with it from tonight's run on.")


def todo_list(rows):
    return ul([f"T{r['id']}: {r['text']}" for r in rows])


def entry_list(rows):
    return ul([f"B{r['id']}: {r['text']}" for r in rows])


def handle(conn, m, thread, w=None) -> tuple[str, list[str], float, list]:
    """(reply html, attachment paths, cost, actions)"""
    w = w or documents.Writer(conn)
    files = m["attachments"]
    rd = w.ask(READ + "\n\n" + context(conn, m, thread, [Path(f).name for f in files]), Reading, know=False)
    log.info("message %s: %s", m["id"], [a.type for a in rd.actions])
    top, body, attach, added, asks, n_docs = [], [], [], [], [], 0
    tasks, show = [], False
    # files and new facts first, so documents made for the same message use them
    order = {"file_received": 0, "bank_drop": 1, "bank_add": 2, "todo_add": 2, "todo_done": 2, "todo_drop": 2, "make_documents": 3, "log_status": 4}
    for a in sorted(rd.actions, key=lambda x: order.get(x.type, 5)):
        try:
            if a.type == "make_documents":
                n_docs += 1
                if n_docs > MAX_JOBS:
                    asks.append(f"That was more than {MAX_JOBS} jobs. Reply with the rest and I'll do those next.")
                    continue
                part, fs = do_documents(conn, w, a, m)
                body.append(part)
                attach += fs
            elif a.type == "log_status":
                line, extra = do_status(conn, w, a, m)
                top.append(line)
                body.append(extra)
            elif a.type == "bank_add" and a.bank_text:
                added.append(banks.add(conn, a.bank_kind or "fact", a.bank_text, m["id"], holds=[h.model_dump() for h in a.holds]))
                w.knowledge, w.bank_sha = banks.knowledge(conn)
            elif a.type == "bank_drop":
                rows = banks.drop(conn, a.bank_ids)
                w.knowledge, w.bank_sha = banks.knowledge(conn)
                top.append(p_("Dropped: " + (e(", ".join(f"B{r['id']}" for r in rows)) or "nothing matched") + "."))
            elif a.type == "todo_add" and a.todo_text:
                tasks.append(banks.add_todo(conn, a.todo_text, m["id"]))
            elif a.type in ("todo_done", "todo_drop"):
                rows = banks.close_todos(conn, a.bank_ids, "done" if a.type == "todo_done" else "dropped")
                if not rows:
                    raise Unclear("I couldn't find that on your resume to-do list. Which item is it? Its T-number works best.")
                left = len(banks.todos(conn))
                top.append(p_(("<b>Done:</b> " if a.type == "todo_done" else "<b>Taken off your list:</b> ")
                              + e("; ".join(r["text"] for r in rows)) + f". {left} left."))
            elif a.type == "show_todo":
                show = True
            elif a.type == "show_bank":
                rows = banks.entries(conn, "active")
                body.append(f'<div style="{CSS_H2}">What you\'ve added</div>' + (entry_list(rows) if rows else p_("Nothing yet.")))
            elif a.type == "file_received":
                top.append(do_file(conn, a, m, files))
                w.knowledge, w.bank_sha = banks.knowledge(conn)
            elif a.type == "answer":
                x = w.ask("Answer the candidate's question about his job search. Be direct and short, address him as 'you', and say so if the "
                          f"information isn't here.\n\nQuestion: {a.question}\n\n" + context(conn, m, thread, []), Answer)
                body.append("".join(p_(e(t)) for t in x.paragraphs))
        except Unclear as ex:
            asks.append(str(ex))
    if rd.unclear:
        asks.append(rd.unclear)
    if added:
        top.append(p_("Saved (reply \"drop B…\" if one is wrong):") + entry_list(added))
    if tasks:
        top.append(p_("On your resume to-do list:") + todo_list(tasks))
    if show:
        rows = banks.todos(conn)
        body.insert(0, f'<div style="{CSS_H2}">Your resume to-do list</div>'
                    + (todo_list(rows) + p_('Reply "done T…" when you finish one.') if rows else p_("Nothing on it.")))
    if asks:
        top.insert(0, "".join(p_(e(x)) for x in dict.fromkeys(asks)))
    out = "".join(top + body) or p_("I didn't find anything to act on. You can ask for documents by job number, log an "
                                    "application, add to your resume to-do list, add something about yourself, or ask a question.")
    return (f'<div style="max-width:720px;font:14px Arial,sans-serif;color:#1f2328">{out}</div>', attach, w.cost,
            [a.model_dump() for a in rd.actions])


# ── mailbox ──────────────────────────────────────────────────────────────────
def body_of(msg) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    text = part.get_content()
    if part.get_content_type() == "text/html":
        soup = BeautifulSoup(text, "html.parser")
        for q in soup.select(".gmail_quote, blockquote"):
            q.decompose()
        text = soup.get_text("\n")
    return strip_quotes(text)


def save_attachments(msg, gm_msgid) -> list[str]:
    out = []
    for part in msg.iter_attachments():
        name = re.sub(r"[^\w.() -]", "_", Path(part.get_filename() or "").name).lstrip(".")
        data = part.get_payload(decode=True)
        if not name or not data or len(data) > 10_000_000:
            continue
        f = INBOX_DIR / str(gm_msgid) / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        f.chmod(0o600)
        out.append(str(f.relative_to(ROOT)))
    return out


def collect(conn) -> int:
    """New messages of his in career-intel threads -> thread_messages. Learns threads from the system's own mail."""
    me = os.environ["GMAIL_ADDRESS"].lower()
    box = imaplib.IMAP4_SSL("imap.gmail.com", timeout=60)
    found = 0
    try:
        box.login(os.environ["GMAIL_ADDRESS"], os.environ["GMAIL_APP_PASSWORD"])
        box.select('"[Gmail]/Sent Mail"', readonly=True)
        validity = int(box.response("UIDVALIDITY")[1][0])
        st = conn.execute("SELECT * FROM mail_state").fetchone()
        if st and st["uidvalidity"] == validity:
            _, d = box.uid("search", None, f"UID {st['last_uid'] + 1}:*")
            uids = [int(u) for u in d[0].split() if int(u) > st["last_uid"]]
        else:  # first run (or Gmail renumbered): learn existing threads; known messages are skipped by their Gmail id
            _, d = box.uid("search", None, '(SINCE 1-Jan-2026 SUBJECT "Career intel")')
            uids = [int(u) for u in d[0].split()]
        last = max(uids, default=st["last_uid"] if st else 0)
        for uid in sorted(uids):
            _, d = box.uid("fetch", str(uid), f"(X-GM-THRID X-GM-MSGID BODY.PEEK[HEADER.FIELDS (SUBJECT FROM TO MESSAGE-ID {MARK})])")
            meta, raw = d[0][0].decode(), d[0][1]
            thrid, gmid = (int(re.search(rf"{k} (\d+)", meta)[1]) for k in ("X-GM-THRID", "X-GM-MSGID"))
            h = email.message_from_bytes(raw, policy=email.policy.default)
            subject = str(h["Subject"] or "")
            known = conn.execute("SELECT 1 FROM email_threads WHERE thrid = %s", (thrid,)).fetchone()
            if h[MARK] or str(h["From"]).startswith("Career Intel <"):
                if not known:
                    dg = conn.execute("SELECT id FROM digests WHERE message_id = %s OR (message_id IS NULL AND subject = %s) ORDER BY id DESC LIMIT 1",
                                      (str(h["Message-ID"]), subject)).fetchone()
                    conn.execute("INSERT INTO email_threads (thrid, digest_id, subject) VALUES (%s,%s,%s)",
                                 (thrid, dg and dg["id"], subject))
                continue
            if not known:
                if not (re.match(r"career intel\b", subject, re.I) and me in str(h["To"]).lower()):
                    continue
                conn.execute("INSERT INTO email_threads (thrid, subject) VALUES (%s,%s)", (thrid, subject))
            if conn.execute("SELECT 1 FROM thread_messages WHERE gm_msgid = %s", (gmid,)).fetchone():
                continue
            _, d = box.uid("fetch", str(uid), "(BODY.PEEK[])")
            msg = email.message_from_bytes(d[0][1], policy=email.policy.default)
            conn.execute("INSERT INTO thread_messages (thrid, direction, gm_msgid, message_id, subject, body, attachments, status) "
                         "VALUES (%s,'in',%s,%s,%s,%s,%s,'new')",
                         (thrid, gmid, str(msg["Message-ID"]), subject, body_of(msg), Jsonb(save_attachments(msg, gmid))))
            found += 1
        conn.execute("INSERT INTO mail_state (uidvalidity, last_uid) VALUES (%s,%s) ON CONFLICT (id) DO UPDATE SET "
                     "uidvalidity = EXCLUDED.uidvalidity, last_uid = EXCLUDED.last_uid, checked_at = now()", (validity, last))
        conn.commit()
    finally:
        try:
            box.logout()
        except Exception:  # noqa: BLE001 - closing only
            pass
    return found


def queue(conn, m, body, files, cost=0.0):
    subject = m["subject"] if m["subject"].lower().startswith("re:") else "Re: " + m["subject"]
    conn.execute("INSERT INTO thread_messages (thrid, direction, message_id, subject, body, attachments, answers, status, cost_usd) "
                 "VALUES (%s,'out',%s,%s,%s,%s,%s,'queued',%s)",
                 (m["thrid"], new_message_id(), subject, body, Jsonb(files), m["id"], round(cost, 5)))


def process(conn):
    for m in conn.execute("SELECT * FROM thread_messages WHERE direction = 'in' AND status = 'new' ORDER BY id").fetchall():
        thread = conn.execute("SELECT * FROM email_threads WHERE thrid = %s", (m["thrid"],)).fetchone()
        try:
            body, files, cost, actions = handle(conn, m, thread)
            queue(conn, m, body, files, cost)
            conn.execute("UPDATE thread_messages SET status = 'done', actions = %s, cost_usd = %s WHERE id = %s",
                         (Jsonb(actions), round(cost, 5), m["id"]))
        except Exception as ex:  # noqa: BLE001 - one bad message must not block the rest
            log.exception("message %s failed", m["id"])
            conn.rollback()
            gave_up = m["attempts"] + 1 >= MAX_TRIES
            conn.execute("UPDATE thread_messages SET attempts = attempts + 1, error = %s, status = %s WHERE id = %s",
                         (f"{type(ex).__name__}: {ex}"[:500], "failed" if gave_up else "new", m["id"]))
            if gave_up:
                queue(conn, m, p_("Something went wrong with this message and I stopped after three tries. Nothing in it was logged. "
                                  "Please send it again, or in smaller pieces."), [])
        conn.commit()


def flush(conn):
    for o in conn.execute("SELECT o.*, i.message_id AS parent FROM thread_messages o JOIN thread_messages i ON i.id = o.answers "
                          "WHERE o.status = 'queued' ORDER BY o.id").fetchall():
        try:
            send(o["subject"], o["body"], o["message_id"], o["parent"], [ROOT / f for f in o["attachments"]])
            conn.execute("UPDATE thread_messages SET status = 'sent' WHERE id = %s", (o["id"],))
            log.info("answered message %s", o["answers"])
        except Exception as ex:  # noqa: BLE001 - stays queued for the next pass
            log.exception("sending %s failed", o["id"])
            conn.execute("UPDATE thread_messages SET attempts = attempts + 1, error = %s WHERE id = %s", (f"{type(ex).__name__}: {ex}"[:500], o["id"]))
        conn.commit()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--try", nargs=2, metavar=("DIGEST_ID", "TEXT"), dest="attempt")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s")
    for name in ("httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)
    with connect() as conn:
        if a.attempt:
            conn.execute("INSERT INTO email_threads (thrid, digest_id, subject) VALUES (1, %s, 'try')", (int(a.attempt[0]),))
            m = conn.execute("INSERT INTO thread_messages (thrid, direction, subject, body, status) VALUES (1,'in','try',%s,'new') RETURNING *",
                             (a.attempt[1],)).fetchone()
            body, files, cost, actions = handle(conn, m, {"subject": "try", "digest_id": int(a.attempt[0])})
            conn.rollback()
            print(json.dumps(actions, indent=1), BeautifulSoup(body, "html.parser").get_text("\n", strip=True), files, f"${cost:.3f}", sep="\n")
            return
        collect(conn)
        process(conn)
        flush(conn)


if __name__ == "__main__":
    main()
