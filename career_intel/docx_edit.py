"""Edit a resume .docx in place: same fonts, spacing and structure, new words only where allowed.

A resume is read as numbered paragraphs. Each has a locked part (section names, employer, title, dates,
certifications, education, contact line) and possibly an editable part. Letters are built from the same file's
header and styles, so both documents match.
"""
import copy
import re
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = "{%s}" % W_NS
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
ET.register_namespace("w", W_NS)
ET.register_namespace("r", "http://schemas.openxmlformats.org/officeDocument/2006/relationships")

LOCKED_SECTIONS = ("CERTIFICATIONS", "EDUCATION")


@dataclass
class Para:
    n: int
    el: ET.Element
    bullet: bool
    locked: str      # text that never changes (may be "")
    lead: str        # bold label the model may reword ("" if none)
    text: str        # editable text ("" when the paragraph is locked)
    runs: list       # editable runs, in order

    @property
    def editable(self):
        return bool(self.runs)

    @property
    def full(self):
        return self.locked + self.lead + self.text


def _run_text(r):
    return "".join("\t" if c.tag == W + "tab" else (c.text or "") for c in r if c.tag in (W + "t", W + "tab"))


def _on(r, tag):
    rp = r.find(W + "rPr")
    x = rp.find(W + tag) if rp is not None else None
    return x is not None and x.get(W + "val") not in ("false", "0")


def _set(r, text):
    for c in list(r):
        if c.tag in (W + "t", W + "tab"):
            r.remove(c)
    t = ET.SubElement(r, W + "t")
    t.text = text
    t.set(XML_SPACE, "preserve")


class Resume:
    def __init__(self, path: Path):
        self.path = Path(path)
        with zipfile.ZipFile(self.path) as z:
            self.root = ET.fromstring(z.read("word/document.xml"))
        self.root.attrib.pop(MC + "Ignorable", None)  # it names prefixes ElementTree drops when unused
        self.body = self.root.find(W + "body")
        self.paras = self._read()

    def _read(self):
        out, section = [], ""
        for n, el in enumerate(self.body.findall(W + "p")):
            runs = [r for r in el.findall(W + "r") if _run_text(r)]
            text = "".join(_run_text(r) for r in runs)
            bullet = el.find(f"{W}pPr/{W}numPr") is not None
            plain = [r for r in runs if not _on(r, "b") and not _on(r, "i")]
            p = Para(n, el, bullet, text, "", "", [])
            heading = bool(runs) and not plain and not bullet
            if heading and text.isupper():
                section = text
            elif n < 2 or heading or not plain:
                pass
            elif bullet:
                lead = runs[0] if _on(runs[0], "b") and len(runs) > 1 else None
                p.locked, p.lead = "", _run_text(lead) if lead is not None else ""
                p.runs = runs
                p.text = text[len(p.lead):]
            elif any(_on(r, "i") for r in runs):         # "Employer — Title (dates). text"
                last_i = max(i for i, r in enumerate(runs) if _on(r, "i"))
                tail = runs[last_i + 1:]
                if tail:
                    p.locked = "".join(_run_text(r) for r in runs[:last_i + 1])
                    p.text, p.runs = text[len(p.locked):], tail
            elif text.startswith("Certifications:") or (section.startswith(LOCKED_SECTIONS) and not _on(runs[0], "b")) \
                    or section.startswith("EDUCATION"):
                pass
            elif _on(runs[0], "b"):                      # "Skills & Tools: a • b"
                p.locked = _run_text(runs[0])
                p.text, p.runs = text[len(p.locked):], runs[1:]
            else:                                        # summary
                p.locked, p.text, p.runs = "", text, runs
            out.append(p)
        return out

    def outline(self) -> str:
        """What the model sees: number, what may change, text."""
        lines = []
        for p in self.paras:
            if not p.full:
                continue
            if not p.editable:
                lines.append(f"[{p.n}] LOCKED: {p.full}")
            elif p.bullet:
                lines.append(f"[{p.n}] BULLET: " + (f"<lead>{p.lead}</lead> " if p.lead else "") + p.text)
            else:
                lines.append(f"[{p.n}] EDITABLE: " + (f"<locked>{p.locked}</locked> " if p.locked else "") + p.text)
        return "\n".join(lines)

    def text(self) -> str:
        return "\n".join(p.full for p in self.paras if p.full)

    def apply(self, edits: list[dict]) -> "Resume":
        """edits: {n, action: replace|drop|insert_after, lead, text}. Raises ValueError on a forbidden edit."""
        by = {p.n: p for p in self.paras}
        inserted: dict[int, ET.Element] = {}
        for ed in edits:
            p = by.get(ed["n"])
            if p is None or not p.editable:
                raise ValueError(f"paragraph {ed['n']} can't be changed")
            if ed["action"] in ("drop", "insert_after") and not p.bullet:
                raise ValueError(f"paragraph {ed['n']} is not a bullet; it can only be reworded")
            if ed["action"] == "drop":
                p.drop = True
                continue
            new, lead = ed["text"].strip(), ed.get("lead", "").strip()
            if not new:
                raise ValueError(f"empty text for paragraph {ed['n']}")
            if ed["action"] == "insert_after":
                el = copy.deepcopy(p.el)
                self._write(el, [r for r in el.findall(W + "r")], p.lead, lead, new)
                anchor = inserted.get(p.n, p.el)
                self.body.insert(list(self.body).index(anchor) + 1, el)
                inserted[p.n] = el
            else:
                self._write(p.el, p.runs, p.lead, lead, new, space=p.text[:1] == " ")
        for p in self.paras:
            if getattr(p, "drop", False):
                self.body.remove(p.el)
        self.paras = self._read()
        return self

    @staticmethod
    def _write(el, runs, old_lead, lead, text, space=False):
        if old_lead:
            _set(runs[0], (lead or old_lead).rstrip(": ") + ": ")
            runs = runs[1:]
        _set(runs[0], (" " if space else "") + text)
        for r in runs[1:]:
            el.remove(r)

    def save(self, out: Path) -> Path:
        out.parent.mkdir(parents=True, exist_ok=True)
        xml = b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + ET.tostring(self.root, encoding="utf-8")
        with zipfile.ZipFile(self.path) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
            for i in src.infolist():
                if not i.is_dir():
                    dst.writestr(i.filename, xml if i.filename == "word/document.xml" else src.read(i.filename))
        out.chmod(0o600)
        return out


def build_letter(template: Path, out: Path, date: str, company: str, letter: dict) -> Path:
    """Cover letter with the resume's own header and font."""
    r = Resume(template)
    header = [copy.deepcopy(p.el) for p in r.paras[:2]]
    normal = next(p for p in r.paras if p.editable and not p.bullet and not p.locked)
    bullet = next(p for p in r.paras if p.bullet)
    sect = r.body.find(W + "sectPr")
    for el in list(r.body):
        if el is not sect:
            r.body.remove(el)
    mar = sect.find(W + "pgMar")
    for side in ("top", "bottom", "left", "right"):
        mar.set(W + side, "1080")

    def para(src, text, after, bold=False):
        el = copy.deepcopy(src.el)
        rs = el.findall(W + "r")
        plain = next(x for x in rs if not _on(x, "b"))
        for x in rs:
            if x is not plain:
                el.remove(x)
        _set(plain, text)
        rp = plain.find(W + "rPr")
        for tag in ("sz", "szCs"):
            x = rp.find(W + tag)
            if x is not None:
                x.set(W + "val", "22")
        if bold:
            rp.insert(1, ET.Element(W + "b"))
        sp = el.find(f"{W}pPr/{W}spacing")
        sp.set(W + "before", "0")
        sp.set(W + "after", str(after))
        return el

    addressee = letter["hiring_manager"].strip() or "Hiring Team"
    blocks = header + [para(normal, "", 60), para(normal, date, 160), para(normal, addressee, 0), para(normal, company, 160),
                       para(normal, f"Dear {addressee},", 140)]
    blocks += [para(normal, letter[k], 140) for k in ("opening", "current_role", "before_this", "blend")]
    blocks += [para(normal, letter["evidence_intro"], 60)]
    blocks += [para(bullet, b, 40) for b in letter["evidence_bullets"]]
    blocks += [para(normal, "", 0), para(normal, letter["closing"], 140), para(normal, "Best regards,", 200),
               para(normal, PERSON["signature"], 0, bold=True)]
    for i, el in enumerate(blocks):
        r.body.insert(i, el)
    return r.save(out)


def slug(s: str, limit=40) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", s).strip("_")[:limit].strip("_")
