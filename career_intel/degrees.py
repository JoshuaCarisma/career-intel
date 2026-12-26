"""Read each distinct degree requirement once with Claude Haiku: level, field families, and whether
the candidate's degree qualifies. Results go in degree_reads, keyed by the wording, so a wording is never read twice.

    python -m career_intel.degrees            # read wordings not read yet
    python -m career_intel.degrees --limit 50
"""
import argparse
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Literal

import anthropic
from pydantic import BaseModel, Field

from . import db
from .config import PERSON, anthropic_api_key

log = logging.getLogger("degrees")
MODEL = "claude-haiku-5-5"
PER_CALL = 25

FAMILIES = Literal[
    "business_management", "healthcare_admin_public_health", "clinical_nursing_health_science",
    "computer_science_it_information_systems", "data_statistics_math", "engineering",
    "finance_accounting_economics", "communications_marketing", "social_behavioral_science",
    "hr_organizational_development", "education", "humanities_liberal_arts", "life_physical_science",
    "law_policy", "other"]


class DegreeRead(BaseModel):
    n: int = Field(description="The number of the wording in the list")
    level: Literal["high_school", "associate", "bachelor", "master", "doctorate", "other"] = Field(
        description="The LOWEST level that satisfies it (\"bachelor's or master's\" = bachelor)")
    fields: list[FAMILIES] = Field(description="Field families named; empty when no field is named")
    related_ok: bool = Field(description="True when it says 'or related field', 'or similar', 'or equivalent field'")
    equivalent_ok: bool = Field(description="True when equivalent experience is accepted instead of the degree")
    candidate: Literal["yes", "likely", "no"]
    candidate_reason: str = Field(description="Under 15 words")


class Reads(BaseModel):
    reads: list[DegreeRead]


SYSTEM = """You classify degree requirements from job postings. The candidate holds {degree} and no other degree.

For each wording return the lowest qualifying level, the field families it names, the two flags, and
whether the candidate's degree satisfies it:
- yes: the level is bachelor's or lower AND (no field is named, OR {field} is named, OR the fields
  are broad enough that {field} plainly fits, such as 'any discipline' or
  'organizational leadership').
- likely: bachelor's level, specific fields are named that don't include {field}, but the wording
  accepts a related field and his degree is a reasonable case (business, HR, organizational development,
  social science, liberal arts), OR equivalent experience is accepted.
- no: a master's or doctorate is required, or only technical, clinical, quantitative or other fields far
  from {field} are named with no equivalent-experience route.
Judge the REQUIRED part: when any bachelor's is required and a specific field is only preferred ("bachelor's
degree; computer science preferred"), answer yes. "Health-related field" alone with no related-field route is no.
Map fields: Health Information Management and Health Informatics -> healthcare_admin_public_health;
Information Systems/IT/Computer Science/Informatics (non-health) -> computer_science_it_information_systems;
Organizational Leadership/Industrial-Organizational Psychology -> hr_organizational_development; Psychology,
Sociology, Behavioral Science -> social_behavioral_science; Public Administration -> law_policy.""".replace("{degree}", PERSON["degree"]).replace("{field}", PERSON["degree_field_name"])


def read_batch(client, items: list[str]) -> list[dict]:
    listing = "\n".join(f"{i + 1}. {w}" for i, w in enumerate(items))
    msg = client.messages.parse(
        model=MODEL, max_tokens=8000,
        system=[{"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": f"Classify each of these {len(items)} wordings:\n\n{listing}"}],
        output_format=Reads)
    out = []
    for r in msg.parsed_output.reads:
        if 1 <= r.n <= len(items):
            out.append(dict(r.model_dump(), as_written=items[r.n - 1]))
    return out


def run(limit: int | None = None) -> dict:
    with db.connect() as conn:
        todo = [r["as_written"] for r in conn.execute(
            """SELECT DISTINCT r.as_written FROM posting_requirements r
               LEFT JOIN degree_reads d ON d.as_written = r.as_written
               WHERE r.kind = 'degree' AND r.as_written IS NOT NULL AND d.as_written IS NULL
               ORDER BY 1""")]
    todo = todo[:limit] if limit else todo
    if not todo:
        return {"read": 0, "missing": 0}
    client = anthropic.Anthropic(api_key=anthropic_api_key(), max_retries=3)
    chunks = [todo[i:i + PER_CALL] for i in range(0, len(todo), PER_CALL)]
    done = []
    with ThreadPoolExecutor(6) as ex:
        for rows in ex.map(lambda c: read_batch(client, c), chunks):
            done.extend(rows)
    with db.connect() as conn:
        for d in done:
            conn.execute("""INSERT INTO degree_reads (as_written, level, fields, related_ok, equivalent_ok,
                                                      candidate, candidate_reason, model)
                            VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (as_written) DO NOTHING""",
                         (d["as_written"], d["level"], d["fields"], d["related_ok"], d["equivalent_ok"],
                          d["candidate"], d["candidate_reason"], MODEL))
        conn.commit()
    return {"read": len(done), "missing": len(todo) - len(done)}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-8s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int)
    print(run(ap.parse_args().limit))
