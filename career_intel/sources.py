"""Turn the source files into settings, only when a file has changed.

    .venv/bin/python -m career_intel.sources          # check both files, convert what changed
    .venv/bin/python -m career_intel.sources --force  # convert both even if unchanged

Each source is sources/<Name>.md or sources/<Name>.docx (a Word export of the Claude Doc);
the newer of the two wins. A changed file goes through one Claude call that fills a fixed
schema; the result is checked, compared with the last good settings, and saved to
settings/<source>.json. If anything fails, the last good settings stay in force and the
failure is recorded, so the daily email can report it.
"""
import hashlib
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

import anthropic
from psycopg.types.json import Jsonb

from career_intel.config import ROOT, SOURCES_DIR, anthropic_api_key
from career_intel.db import connect
from career_intel.docx_md import docx_to_markdown
from career_intel.schemas import WATCH_PARTS, CandidateSettings, HeldTool, WatchSettings

SETTINGS_DIR = ROOT / "settings"
MODEL = "claude-opus-5-5"  # rare call (only when a file changes); accuracy matters more than cost

SOURCES = {
    "watch": ("WatchTracks", WatchSettings),
    "candidate": ("CandidateProfile", CandidateSettings),
}

SYSTEM = """You convert one of the candidate's planning documents into structured settings for his \
career intelligence scan. Fill the schema strictly from the document:
- Copy names, titles, statuses and numbers as the document gives them. Never add an item the \
document does not state, and never drop one it does.
- Expand shorthand title lists into one title per entry, as the field descriptions say.
- Where the document is silent on a field, use an empty list, an empty string or null.
- Do not add aliases, abbreviations or employers from your own knowledge."""


@dataclass
class Result:
    source: str
    status: str  # 'unchanged' | 'updated' | 'failed' | 'missing'
    file: str = ""
    changes: list[str] = field(default_factory=list)
    error: str = ""


def find_source(stem: str) -> Path | None:
    candidates = [p for p in (SOURCES_DIR / f"{stem}.md", SOURCES_DIR / f"{stem}.docx") if p.exists()]
    return max(candidates, key=lambda p: p.stat().st_mtime) if candidates else None


def read_source(path: Path) -> str:
    return docx_to_markdown(path) if path.suffix == ".docx" else path.read_text()


def last_good(conn, source: str) -> dict | None:
    return conn.execute(
        "SELECT sha256, settings FROM source_versions WHERE source = %s AND ok "
        "ORDER BY loaded_at DESC LIMIT 1", (source,)).fetchone()


def convert(text: str, model_cls):
    """Fill model_cls from the document. WatchSettings is filled in parts and assembled."""
    if model_cls is WatchSettings:
        merged: dict = {}
        for part in WATCH_PARTS:
            merged.update(_convert_one(text, part).model_dump())
        return WatchSettings.model_validate(merged)
    return _convert_one(text, model_cls)


def _convert_one(text: str, model_cls):
    client = anthropic.Anthropic(api_key=anthropic_api_key())
    response = client.messages.parse(
        model=MODEL,
        max_tokens=16000,  # non-streaming ceiling; the settings are a few thousand tokens
        output_config={"effort": "high"},
        system=SYSTEM,
        messages=[{"role": "user", "content": f"<document>\n{text}\n</document>"}],
        output_format=model_cls,
    )
    if response.stop_reason != "end_turn" or response.parsed_output is None:
        raise RuntimeError(f"Claude stopped with '{response.stop_reason}' before finishing the settings")
    return response.parsed_output


def sanity_check(source: str, s) -> None:
    """Checks the schema can't express; raise on anything suspicious."""
    if source == "watch":
        ids = [t.id for t in s.tracks]
        assert s.tracks, "no tracks found"
        assert len(ids) == len(set(ids)), f"duplicate track ids: {ids}"
        for t in s.tracks:
            assert t.title_keywords, f"track '{t.name}' has no title keywords"
        names = [e.name for e in s.employers]
        assert len(names) == len(set(names)), "duplicate employer names"
        assert 1 <= s.good_fit_min_score <= 10, "good-fit score outside 1-10"
        assert 0 <= s.exploration_share <= 0.5, "exploration share out of range"
    else:
        assert s.certifications_held, "no held certifications found"


def summarize_changes(source: str, old: dict | None, new: dict) -> list[str]:
    if old is None:
        if source == "watch":
            return [f"first load: {len(new['tracks'])} tracks, "
                    f"{sum(len(t['title_keywords']) for t in new['tracks'])} title keywords, "
                    f"{len(new['employers'])} employers, {len(new['certifications_to_log'])} certifications to log"]
        return [f"first load: {len(new['certifications_held'])} certifications held, {len(new['tools'])} tools"]
    out = []
    if source == "watch":
        old_t = {t["id"]: t for t in old["tracks"]}
        new_t = {t["id"]: t for t in new["tracks"]}
        for tid in new_t.keys() - old_t.keys():
            out.append(f"track added: {new_t[tid]['name']}")
        for tid in old_t.keys() - new_t.keys():
            out.append(f"track removed: {old_t[tid]['name']}")
        for tid in new_t.keys() & old_t.keys():
            for fld in ("title_keywords", "exclude_title_terms"):
                a, b = set(old_t[tid][fld]), set(new_t[tid][fld])
                if b - a:
                    out.append(f"{new_t[tid]['name']}: {fld.replace('_', ' ')} added: {', '.join(sorted(b - a))}")
                if a - b:
                    out.append(f"{new_t[tid]['name']}: {fld.replace('_', ' ')} removed: {', '.join(sorted(a - b))}")
        old_e = {e["name"]: e["status"] for e in old["employers"]}
        new_e = {e["name"]: e["status"] for e in new["employers"]}
        for n in sorted(new_e.keys() - old_e.keys()):
            out.append(f"employer added: {n} ({new_e[n]})")
        for n in sorted(old_e.keys() - new_e.keys()):
            out.append(f"employer removed: {n}")
        for n in sorted(new_e.keys() & old_e.keys()):
            if new_e[n] != old_e[n]:
                out.append(f"employer {n}: {old_e[n]} -> {new_e[n]}")
    else:
        for fld in ("certifications_held", "credentials_never_to_claim"):
            a, b = set(old[fld]), set(new[fld])
            if b - a:
                out.append(f"{fld.replace('_', ' ')} added: {', '.join(sorted(b - a))}")
            if a - b:
                out.append(f"{fld.replace('_', ' ')} removed: {', '.join(sorted(a - b))}")
        a = {t["name"]: t["level"] for t in old["tools"]}
        b = {t["name"]: t["level"] for t in new["tools"]}
        for n in sorted(b.keys() - a.keys()):
            out.append(f"tool added: {n} ({b[n]})")
        for n in sorted(a.keys() - b.keys()):
            out.append(f"tool removed: {n}")
        for n in sorted(a.keys() & b.keys()):
            if a[n] != b[n]:
                out.append(f"tool {n}: {a[n]} -> {b[n]}")
    return out or ["file changed, but the settings came out the same"]


def refresh(source: str, force: bool = False) -> Result:
    stem, model_cls = SOURCES[source]
    path = find_source(stem)
    if path is None:
        return Result(source, "missing", error=f"no {stem}.md or {stem}.docx in {SOURCES_DIR}")
    text = read_source(path)
    digest = hashlib.sha256(text.encode()).hexdigest()
    out_file = SETTINGS_DIR / f"{source}.json"

    with connect() as conn:
        prev = last_good(conn, source)
        if prev and prev["sha256"] == digest and out_file.exists() and not force:
            return Result(source, "unchanged", path.name)
        try:
            settings = convert(text, model_cls)
            sanity_check(source, settings)
            new = settings.model_dump()
            changes = summarize_changes(source, prev["settings"] if prev else None, new)
        except Exception as e:  # noqa: BLE001 - any failure keeps the last good settings
            conn.execute(
                "INSERT INTO source_versions (source, file_name, sha256, ok, model, error) "
                "VALUES (%s, %s, %s, false, %s, %s)",
                (source, path.name, digest, MODEL, f"{type(e).__name__}: {e}"))
            return Result(source, "failed", path.name, error=f"{type(e).__name__}: {e}")

        SETTINGS_DIR.mkdir(exist_ok=True)
        tmp = out_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(new, indent=2, ensure_ascii=False) + "\n")
        tmp.replace(out_file)
        conn.execute(
            "INSERT INTO source_versions (source, file_name, sha256, ok, model, settings, change_summary) "
            "VALUES (%s, %s, %s, true, %s, %s, %s)",
            (source, path.name, digest, MODEL, Jsonb(new), changes))
        return Result(source, "updated", path.name, changes)


PROFILE_ADDITIONS = SETTINGS_DIR / "profile_additions.json"


def emailed() -> tuple[list[str], list[dict], list[dict]]:
    """What the candidate has told the system by email: (facts, tools and licenses they name, the same for entries he dropped)."""
    with connect() as conn:
        rows = conn.execute("SELECT text, holds, status FROM bank_entries WHERE status IN ('active', 'dropped') AND kind IN ('fact', 'story') "
                            "ORDER BY id").fetchall()
    live, gone = ([r for r in rows if r["status"] == s] for s in ("active", "dropped"))
    return [r["text"] for r in live], [h for r in live for h in r["holds"]], [h for r in gone for h in r["holds"]]


def load_settings(source: str):
    """The last good settings, as the typed model. Used by the rest of the program.
    The candidate settings also take the hand-kept tools in settings/profile_additions.json and the
    tools he has confirmed by email, which win over the files."""
    stem, model_cls = SOURCES[source]
    settings = model_cls.model_validate_json((SETTINGS_DIR / f"{source}.json").read_text())
    if source == "candidate" and PROFILE_ADDITIONS.exists():
        have = {t.name.lower() for t in settings.tools}
        extra = json.loads(PROFILE_ADDITIONS.read_text()).get("tools", [])
        settings.tools += [HeldTool(**t) for t in extra if t["name"].lower() not in have]
    if source == "candidate":
        new = {h["name"].lower(): HeldTool(name=h["name"], level=h["level"], note="told the system by email")
               for h in emailed()[1] if h["kind"] == "tool"}
        settings.tools = [t for t in settings.tools if t.name.lower() not in new] + list(new.values())
    return settings


if __name__ == "__main__":
    force = "--force" in sys.argv
    failed = False
    for src in SOURCES:
        r = refresh(src, force=force)
        print(f"{src:9} {r.status:9} {r.file}")
        for c in r.changes:
            print(f"          - {c}")
        if r.error:
            failed = True
            print(f"          ! {r.error}")
    sys.exit(1 if failed else 0)
