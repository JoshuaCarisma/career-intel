"""Settings the program reads, produced from the two source files.

WatchTracks.md -> WatchSettings   (settings/watch.json)
CandidateProfile.md -> CandidateSettings   (settings/candidate.json)

These are the shapes Claude must fill. They capture only what the files say;
matching knowledge (aliases such as "LSSGB" or "Optum") lives in settings/aliases.json.
"""
from typing import Literal, Optional

from pydantic import BaseModel, Field


# ── WatchTracks.md ────────────────────────────────────────────────────────────
class Signpost(BaseModel):
    text: str = Field(description="The signpost rule, close to the file's own words")
    window_weeks: Optional[int] = Field(description="Time window in weeks if the rule names one (3 months = 13, 1 month = 4, 8 weeks = 8), else null")
    action: str = Field(description="What the file says to do when the rule is met")


class Track(BaseModel):
    id: str = Field(description="Short lowercase slug, e.g. 'analyst', 'quality', 'coordination_pm', 'ai_automation', 'informatics'")
    number: int
    name: str
    type: Literal["core", "exploratory", "signpost"]
    main_outputs: list[str]
    why_watching: str
    title_keywords: list[str] = Field(description="Every job title the file lists for this track, one title per entry. Expand shorthand: 'Quality Improvement Analyst, Quality Analyst' -> two entries; 'Process Improvement Analyst or Specialist' -> 'Process Improvement Analyst' and 'Process Improvement Specialist'. Spell out acronyms only if the file does.")
    exclude_title_terms: list[str] = Field(description="Words that disqualify a title for this track (from 'Skip if the title contains')")
    signposts: list[Signpost]
    notes: list[str] = Field(description="Other track-specific instructions, e.g. a keyword kept only when no clinical license is required, or a title that also signals another track")


class DegreeBucket(BaseModel):
    id: str
    name: str
    examples: list[str] = Field(description="Degree names or abbreviations the file gives for this bucket")


class CertificationToLog(BaseModel):
    id: str
    name: str
    abbreviations: list[str] = Field(description="Abbreviations the file itself uses, e.g. CPHQ")
    issuers_to_note: list[str] = Field(description="Issuers the scan should distinguish, e.g. IASSC and ASQ for Green Belt; empty if none")
    log_required_vs_preferred: bool
    note: str = Field(description="Anything else the file says, e.g. 'held' or 'certification or listed as a skill'; empty string if nothing")


class Employer(BaseModel):
    name: str
    category: str
    status: Literal["Priority", "Watching", "Candidate", "Dismissed"]
    why_it_fits: str
    date_added: str


class Scope(BaseModel):
    locations_in_priority_order: list[str]
    industries_in_priority_order: list[str]
    clinical_licenses_excluded: list[str] = Field(description="License names or abbreviations that exclude a role, e.g. RN")
    below_level_examples_excluded: list[str] = Field(description="Examples of roles below coordinator level, e.g. receptionist")


class DiscoveryRule(BaseModel):
    kind: Literal["new_title", "new_certification_or_tool", "new_company", "new_track"]
    min_count: Optional[int]
    window_days: int = Field(description="Window in days: a month = 30, 60 days = 60, 2 months = 60")
    among_good_fits_only: bool
    text: str


# The full schema is too large for one structured-output grammar, so the conversion
# fills these three parts in separate calls and assembles WatchSettings from them.
class WatchTracksPart(BaseModel):
    tracks: list[Track]


class WatchEmployersPart(BaseModel):
    employers: list[Employer]


class WatchGeneralPart(BaseModel):
    scope: Scope
    degree_buckets: list[DegreeBucket]
    certifications_to_log: list[CertificationToLog]
    good_fit_min_score: int = Field(description="Fit score that counts as a good fit, on the 1-10 scale")
    discovery_rules: list[DiscoveryRule]
    exploration_share: float = Field(description="Share of searches that use broad exploration terms, e.g. 0.1 for 'about 1 in 10'")
    exploration_example_terms: list[str]
    monthly_review: str = Field(description="How the monthly review works, in one or two sentences")


class WatchSettings(WatchGeneralPart):
    tracks: list[Track]
    employers: list[Employer]


WATCH_PARTS = (WatchTracksPart, WatchEmployersPart, WatchGeneralPart)


# ── CandidateProfile.md ──────────────────────────────────────────────────────
class HeldTool(BaseModel):
    name: str
    level: Literal["yes", "partial"] = Field(description="'partial' only where the file qualifies the skill, e.g. studied but not used in paid work")
    note: str


class Metric(BaseModel):
    value: str
    measures: str


class CandidateSettings(BaseModel):
    certifications_held: list[str] = Field(description="Exactly the certifications listed as held, in resume order")
    other_credentials_held: list[str] = Field(description="Other held credentials, with any use restriction in brackets")
    credentials_never_to_claim: list[str] = Field(description="From the standing accuracy rules: things that must never be listed as held or in progress")
    tools: list[HeldTool] = Field(description="Every tool and system named in 'Systems and tools'. One entry per tool under the name people search for ('Excel', never 'MS Office Suite: Excel'; 'Google Sheets', never 'Sheets'), plus one for each suite named ('MS Office Suite', 'Microsoft 365', 'Google Workspace'). Employers go in the note, not the name")
    education: list[str]
    years_experience_summary: str
    locations_acceptable: list[str]
    do_not_apply: list[str]
    career_direction: str
    pay_minimum: int | None = Field(None, description="Lowest yearly pay he wants, in dollars, if the file states one")
    pay_much_better: int | None = Field(None, description="Yearly pay the file calls much better, in dollars, if stated")
    verified_metrics: list[Metric]
