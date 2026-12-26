"""Fill in LinkedIn descriptions slowly, after the searches.

Fetching descriptions during a LinkedIn search sends many requests in a burst and
LinkedIn answers 429 (blocked). Here they are fetched one at a time with pauses, and
the step stops early if LinkedIn starts refusing. Uses JobSpy's own page reader.
"""
import logging
import random
import time

from jobspy.linkedin import LinkedIn
from jobspy.linkedin.constant import headers
from jobspy.model import DescriptionFormat, ScraperInput
from jobspy.util import RequestsRotating, create_session

log = logging.getLogger("scan")


def _reader() -> LinkedIn:
    li = LinkedIn()
    li.scraper_input = ScraperInput(fetch_description=True, description_format=DescriptionFormat.MARKDOWN)
    li.session = create_session(RequestsRotating(None, clear_cookies=True), li.scraper_input, headers)
    return li


def backfill(conn, run_id: int, on_filled, limit: int = 120, pause=(6, 12), give_up_after: int = 3) -> dict:
    """Fetch missing descriptions for LinkedIn postings seen in the last 7 days (newest first),
    so postings LinkedIn refused today are retried on later runs.
    on_filled(posting_id, description) is called for each one found."""
    rows = conn.execute(
        "SELECT DISTINCT p.id, p.job_url FROM postings p JOIN sightings g ON g.posting_id = p.id "
        "JOIN searches s ON s.id = g.search_id JOIN runs r ON r.id = s.run_id "
        "WHERE r.started_at > now() - interval '7 days' AND (p.filter_status = 'kept' "
        "OR p.filter_reason = 'not remote and not Local area') "
        "AND coalesce(p.description, '') = '' AND p.job_url LIKE '%%linkedin.com/jobs/view/%%' "
        "ORDER BY p.id DESC LIMIT %s", (limit,)).fetchall()
    li, filled, failed_in_row, tried = _reader(), 0, 0, 0
    for r in rows:
        tried += 1
        details = li._fetch_details(r["job_url"].rstrip("/").split("/")[-1].split("?")[0])
        desc = details.get("description")
        if desc:
            on_filled(r["id"], desc)
            filled += 1
            failed_in_row = 0
        else:
            failed_in_row += 1
            if failed_in_row >= give_up_after:
                log.warning("LinkedIn refused %d in a row; stopping description fill", failed_in_row)
                break
        time.sleep(random.uniform(*pause))
    return {"missing": len(rows), "tried": tried, "filled": filled}
