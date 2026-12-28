"""Make a copy for double-blind review by removing paragraphs the author picks."""
from __future__ import annotations

import io
import re

from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml.ns import qn

from . import integrity
from .analyze import analyze
from .docx_io import load, paragraph_text
from .format import house_style

IDENTIFYING_SECTIONS = {"Acknowledgements", "Funding", "Author contributions", "Competing interests"}
CONTACT = re.compile(r"@[\w-]+\.\w+|orcid\.org|\bORCID\b|correspond(ing|ence)", re.I)
REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


class CannotAnonymize(ValueError):
    pass


def candidates(data: bytes) -> list[dict]:
    """Paragraphs that usually identify authors, as {index, text, why}."""
    ms = analyze(load(data))
    out: dict[int, str] = {}
    paragraphs = ms.paragraphs
    title = next((i for i, p in enumerate(paragraphs) if p.text.strip() and p.text.strip() == ms.title), None)
    first_section = next((i for i, p in enumerate(paragraphs) if title is not None and i > title and
                          (set(p.names) & {"Abstract", "Introduction", "Keywords"} or re.match(r"^\s*abstract\b", p.text, re.I))), None)
    if title is not None and first_section is not None and first_section - title <= 25:
        for i in range(title + 1, first_section):
            if paragraphs[i].text.strip() and not re.match(r"^\s*(running|short)\s", paragraphs[i].text, re.I):
                out[i] = "Author block under the title"
    current = ""
    for i, p in enumerate(paragraphs):
        if p.is_heading:
            matched = set(p.names) & IDENTIFYING_SECTIONS
            current = sorted(matched)[0] if matched else ""
        if current and p.text.strip():
            out[i] = f"{current} section"
        elif CONTACT.search(p.text) and p not in ms.references:
            out.setdefault(i, "Contact details")
    return [{"index": i, "text": paragraphs[i].text.strip(), "why": why} for i, why in sorted(out.items())]


def _surnames(texts: list[str]) -> set[str]:
    names = set()
    for text in texts:
        if CONTACT.search(text) or re.search(r"universit|department|institut|hospital|school|college|centre|center", text, re.I):
            continue
        for person in re.split(r",|;|\band\b|&", text):
            words = re.findall(r"[^\W\d_][\w'’-]+", person)
            if 2 <= len(words) <= 4:
                names.add(words[-1])
    return names


def _drop_identifying_parts(doc) -> None:
    core = doc.core_properties
    for field in ("author", "last_modified_by", "comments", "title", "subject", "keywords", "category", "identifier"):
        setattr(core, field, "")
    package = doc.part.package
    for rels in (package.rels, doc.part.rels):
        for key, rel in list(rels.items()):
            kind = rel.reltype.lower()
            if kind.endswith(("/thumbnail", "/custom-properties", "/extended-properties", "/people", "/comments",
                              "/commentsextended", "/commentsids", "/commentsextensible", "/customxml")):
                del rels[key]
    for tag in ("w:commentRangeStart", "w:commentRangeEnd", "w:commentReference"):
        for node in list(doc.element.body.iter(qn(tag))):
            node.getparent().remove(node)


def anonymize(data: bytes, indexes: set[int]) -> tuple[bytes, dict]:
    doc = load(data)
    ms = analyze(doc)
    if next(doc.element.body.iter(qn("w:ins"), qn("w:del"), qn("w:rPrChange"), qn("w:pPrChange")), None) is not None:
        raise CannotAnonymize("This file has tracked changes, which keep names and deleted text. Accept or reject them in Word first.")
    chosen = [p for i, p in enumerate(ms.paragraphs) if i in indexes]
    skip = {p.element for p in chosen}
    before = integrity.fingerprint(doc, skip=skip)
    removed_texts = [p.text for p in chosen]
    for p in chosen:
        element = p.element
        properties = element.find(qn("w:pPr"))
        holds_section = properties is not None and properties.find(qn("w:sectPr")) is not None
        cell = element.getparent()
        only_in_cell = cell.tag == qn("w:tc") and len(cell.findall(qn("w:p"))) == 1
        if holds_section or only_in_cell:  # the paragraph must stay; empty it
            for child in list(element):
                if child.tag != qn("w:pPr"):
                    element.remove(child)
        else:
            element.getparent().remove(element)
    _drop_identifying_parts(doc)
    house_style(doc)
    # links (for example mailto:) live outside the text and would survive removal
    used = {v for node in doc.element.body.iter() for k, v in node.attrib.items() if k.startswith(REL_NS)}
    for key, rel in list(doc.part.rels.items()):
        if rel.is_external and rel.reltype == RT.HYPERLINK and key not in used:
            del doc.part.rels[key]
    buffer = io.BytesIO()
    doc.save(buffer)
    output = buffer.getvalue()

    result = load(output)
    if integrity.fingerprint(result) != before:
        raise CannotAnonymize("The copy would have differed beyond the lines you chose, so no file was produced.")
    elsewhere = [paragraph_text(p) for p in result.element.body.iter(qn("w:p"))]
    for rel in result.part.rels.values():
        if not rel.is_external and rel.reltype.endswith(("/header", "/footer", "/footnotes", "/endnotes")):
            from lxml import etree
            root = etree.fromstring(rel.target_part.blob, etree.XMLParser(resolve_entities=False, no_network=True))
            elsewhere += [paragraph_text(p) for p in root.iter(qn("w:p"))]
    warnings = []
    for name in sorted(_surnames(removed_texts)):
        for line in elsewhere:
            found = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", line)
            if found:
                warnings.append(f"“{name}” still appears: …{line[max(0, found.start() - 40):found.end() + 40]}…")
                break
    return output, {"removed": len(chosen), "warnings": warnings[:15]}
