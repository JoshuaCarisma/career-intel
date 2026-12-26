"""Turn a Word export of a Claude Doc into Markdown, standard library only.

Handles what those exports contain: headings, paragraphs, bulleted and
numbered items, and tables (first row = header).
"""
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _text(el) -> str:
    return "".join(t.text or "" for t in el.iter(W + "t")).strip()


def _cell(tc) -> str:
    parts = [_text(p) for p in tc.iter(W + "p")]
    return " / ".join(p for p in parts if p).replace("|", "\\|")


def docx_to_markdown(path: Path) -> str:
    body = ET.fromstring(zipfile.ZipFile(path).read("word/document.xml")).find(W + "body")
    out: list[str] = []
    for el in body:
        if el.tag == W + "p":
            s = _text(el)
            if not s:
                continue
            style = el.find(f"{W}pPr/{W}pStyle")
            style = style.get(W + "val") if style is not None else ""
            if style == "Title":
                out.append(f"# {s}")
            elif style.lower().startswith("heading") and style[-1:].isdigit():
                out.append("#" * int(style[-1]) + " " + s)
            elif el.find(f"{W}pPr/{W}numPr") is not None:
                out.append(f"- {s}")
            else:
                out.append(s)
        elif el.tag == W + "tbl":
            rows = [[_cell(tc) for tc in tr.iter(W + "tc")] for tr in el.iter(W + "tr")]
            if not rows:
                continue
            out.append("")
            out.append("| " + " | ".join(rows[0]) + " |")
            out.append("|" + "---|" * len(rows[0]))
            out.extend("| " + " | ".join(r) + " |" for r in rows[1:])
            out.append("")
    return "\n".join(out).strip() + "\n"
