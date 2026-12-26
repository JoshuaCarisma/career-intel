"""Find the employer's application page for jobs saved before the scan kept it.

    .venv/bin/python -m career_intel.apply_links      # Indeed jobs at fit 6+ from the last 14 days

Each job is searched for again on Indeed by title and employer, and matched by its Indeed job key, so a link is
only saved for exactly the same posting. A job with no result keeps its job-board link.
"""
import logging
import re
from concurrent.futures import ThreadPoolExecutor

from career_intel.db import connect


def web(url) -> str | None:
    """Only ordinary web addresses go into the email."""
    return url if isinstance(url, str) and re.match(r"https?://[^\s<>\"']+$", url) else None


def _key(url):
    m = re.search(r"[?&]jk=(\w+)", url or "")
    return m and m.group(1)


def _look(r):
    from jobspy import scrape_jobs
    try:
        df = scrape_jobs(site_name=["indeed"], search_term=f'{r["title"]} {r["company"] or ""}', results_wanted=15,
                         country_indeed="USA", verbose=0)
    except Exception as x:  # noqa: BLE001 - one failed search must not stop the rest
        return r["id"], None, f"{type(x).__name__}"
    for _, row in df.iterrows():
        if _key(row.get("job_url")) == _key(r["job_url"]):
            return r["id"], web(row.get("job_url_direct")), "found"
    return r["id"], None, "not listed"


def backfill(min_fit=6, days=14) -> dict:
    with connect() as conn:
        rows = conn.execute("""SELECT p.id, p.title, p.company, p.job_url FROM postings p JOIN posting_scores s ON s.posting_id = p.id
                               WHERE p.filter_status = 'kept' AND p.apply_url IS NULL AND p.job_url LIKE '%%indeed.com/viewjob%%'
                                 AND s.fit >= %s AND p.first_seen >= now() - make_interval(days => %s)
                               ORDER BY s.fit DESC, p.id DESC""", (min_fit, days)).fetchall()
    with ThreadPoolExecutor(4) as ex:
        got = list(ex.map(_look, rows))
    with connect() as conn:
        for pid, url, _ in got:
            if url:
                conn.execute("UPDATE postings SET apply_url = %s WHERE id = %s", (url, pid))
    out = {"jobs": len(rows), "saved": sum(bool(u) for _, u, _ in got)}
    for _, u, why in got:
        if not u:
            out["apply on Indeed" if why == "found" else why] = out.get("apply on Indeed" if why == "found" else why, 0) + 1
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(backfill())
