"""Make the dated files for the claude.ai Job Search project: the facts, rules and resumes it works from.

    .venv/bin/python -m career_intel.project_kit [folder]

This system keeps the master copy; the project gets copies, uploaded by hand. Run it again after a fact, rule or
resume changes. Default folder: project_folder/ (never in git).
"""
import re
import shutil
import sys
from datetime import date
from pathlib import Path

from career_intel import banks
from career_intel.config import ROOT
from career_intel.db import connect
from career_intel.resumes import RESUME_DIR
from career_intel.sources import find_source, read_source

INSTRUCTIONS = "0 Project instructions (paste, do not upload).md"
COPIES = {"ResumeRules": "2 Resume rules.md", "CoverLetterVoice": "3 Cover letter voice.md",
          "BestLines": "4 Best lines and stories.md", "CareerCompass": "5 Career compass.md"}


def write(out: Path, resume_dir: Path = RESUME_DIR) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    day = f"{date.today():%B %-d, %Y}"
    stamp = f"> Copy made {day} from the career intelligence system, which keeps the master. Don't edit this copy.\n\n"
    with connect() as conn:
        learned = [r for r in banks.entries(conn, "active") if r["kind"] != "question"]
    facts = read_source(find_source("CandidateProfile")).strip()
    facts += ("\n## Told to the system by email since then\nThese are newer than everything above.\n"
              + "\n".join(f"- {r['text']}" for r in learned) + "\n") if learned else "\n"
    # job-scan notes that point at files the project won't have
    watch = re.sub(r"claude/(\w+)\.md", r"\1", read_source(find_source("WatchTracks")))
    files = {"1 Facts.md": facts, "6 Watch tracks.md": watch}
    files |= {name: p.read_text() for stem, name in COPIES.items() if (p := ROOT / "banks" / f"{stem}.md").exists()}
    done = []
    for name, text in files.items():
        (out / name).write_text(stamp + text)
        done.append(out / name)
    (out / INSTRUCTIONS).write_text((ROOT / "banks" / "ProjectInstructions.md").read_text())
    done.append(out / INSTRUCTIONS)
    for p in sorted(resume_dir.glob("*.docx")):
        done.append(Path(shutil.copyfile(p, out / p.name)))
    return done


if __name__ == "__main__":
    for f in write(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "project_folder"):
        print(f)
