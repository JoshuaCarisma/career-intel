"""The candidate's base resumes: Classic or Functional format, each with a Technical and a Leadership emphasis."""
import re

from .config import ROOT
from .docx_md import docx_to_markdown

RESUME_DIR = ROOT / "resumes" / "inbox"


def resumes() -> dict[str, str]:
    """Variant name ('Classic Technical') -> resume text."""
    out = {}
    for p in sorted(RESUME_DIR.glob("*.docx")):
        name = re.sub(r"^.*?Resume_", "", p.stem).replace("_", " ")
        out[name] = docx_to_markdown(p)
    return out
