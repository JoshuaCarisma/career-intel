"""Write settings/REVIEW.md: what the program now believes, laid out to check against the source files.

    .venv/bin/python -m career_intel.review
"""
from career_intel.db import connect
from career_intel.sources import SETTINGS_DIR, load_settings


def build() -> str:
    w, c = load_settings("watch"), load_settings("candidate")
    with connect(read_only=True) as conn:
        versions = conn.execute(
            "SELECT DISTINCT ON (source) source, file_name, loaded_at, model FROM source_versions "
            "WHERE ok ORDER BY source, loaded_at DESC").fetchall()
        terms = conn.execute("SELECT * FROM standard_terms ORDER BY kind, name").fetchall()
        emps = conn.execute("SELECT * FROM employers ORDER BY status DESC, source, name").fetchall()

    L = ["# Settings review", "",
         "Check each section against WatchTracks.md and CandidateProfile.md. "
         "Anything wrong: fix the source file (or settings/aliases.json for spellings) and rerun.", ""]
    for v in versions:
        L.append(f"- **{v['source']}** from `{v['file_name']}`, converted {v['loaded_at'].astimezone():%Y-%m-%d %H:%M %Z} by {v['model']}")

    L += ["", "## Scope", "",
          f"- Locations, in order: {'; '.join(w.scope.locations_in_priority_order)}",
          f"- Industries, in order: {'; '.join(w.scope.industries_in_priority_order)}",
          f"- Excluded licenses: {', '.join(w.scope.clinical_licenses_excluded)}",
          f"- Below-level examples excluded: {', '.join(w.scope.below_level_examples_excluded)}",
          f"- Good fit = score {w.good_fit_min_score}+ of 10. Exploration share {w.exploration_share:.0%}: "
          f"{', '.join(w.exploration_example_terms)}"]

    L += ["", "## Tracks"]
    for t in w.tracks:
        L += ["", f"### {t.number}. {t.name} ({t.type})", "",
              f"**Search titles ({len(t.title_keywords)}):** {'; '.join(t.title_keywords)}", "",
              f"**Skip titles containing:** {', '.join(t.exclude_title_terms) or '(none)'}", ""]
        for s in t.signposts:
            L.append(f"- Signpost: {s.text} → {s.action}" + (f" _(window {s.window_weeks} wk)_" if s.window_weeks else ""))
        for n in t.notes:
            L.append(f"- Note: {n}")

    L += ["", "## Degree buckets", ""]
    L += [f"- {d.name}: {', '.join(d.examples)}" for d in w.degree_buckets]

    L += ["", "## Discovery rules", ""]
    L += [f"- {d.kind}: {d.min_count or '—'} in {d.window_days} days"
          f"{' (good fits only)' if d.among_good_fits_only else ''}. {d.text}" for d in w.discovery_rules]

    L += ["", "## Standard names (certifications, degrees, tools)", "",
          "Held comes from CandidateProfile.md. Spellings come from settings/aliases.json.", "",
          "| Name | Kind | Held | On watch list | Matches |", "|---|---|---|---|---|"]
    L += [f"| {t['name']} | {t['kind']} | {t['held']} | {'yes' if t['on_watch_list'] else ''} | "
          f"{', '.join(t['aliases'])} |" for t in terms]

    L += ["", "## Candidate profile", "",
          f"- Certifications held: {'; '.join(c.certifications_held)}",
          f"- Other credentials: {'; '.join(c.other_credentials_held)}",
          f"- **Never claim:** {'; '.join(c.credentials_never_to_claim)}",
          f"- Tools (partial): {', '.join(x.name for x in c.tools if x.level == 'partial')}",
          f"- Tools (yes): {', '.join(x.name for x in c.tools if x.level == 'yes')}",
          f"- Education: {'; '.join(c.education)}",
          f"- Locations: {', '.join(c.locations_acceptable)}",
          f"- Verified metrics: {len(c.verified_metrics)}"]

    L += ["", f"## Employers ({len(emps)})", "",
          "| Employer | Status | Category | Also matches |", "|---|---|---|---|"]
    for e in emps:
        other = [a for a in e["aliases"] if a != e["name"].lower()]
        draft = " (expanded)" if e["source"] == "aliases_file" else ""
        L.append(f"| {e['name']}{draft} | {e['status']} | {e['category']} | {', '.join(other)} |")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    out = SETTINGS_DIR / "REVIEW.md"
    out.write_text(build())
    print(out)
