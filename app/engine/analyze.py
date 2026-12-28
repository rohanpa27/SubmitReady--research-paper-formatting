"""Find the parts of a manuscript (title, abstract, sections, references)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from docx.oxml.ns import qn

from .docx_io import body_paragraphs, paragraph_text
from .profile import SECTION_ALIASES

_ALIAS_TO_NAME: dict[str, list[str]] = {}
for _name, _aliases in SECTION_ALIASES.items():
    for _a in _aliases:
        _ALIAS_TO_NAME.setdefault(_a, []).append(_name)

END_OF_MAIN = {"References", "Acknowledgements", "Funding", "Competing interests",
               "Data availability", "Author contributions", "Ethics statement"}
CAPTION_RE = re.compile(r"^\s*(figure|fig\.|table)\s*S?(\d+)\b", re.I)
SUPPLEMENT_RE = re.compile(r"^\s*(supplementary|supplemental|(figure|fig\.|table)\s*S\d)", re.I)
WORD_RE = re.compile(r"\S*\w\S*")


def count_words(text: str) -> int:
    return len(WORD_RE.findall(text))


@dataclass
class Para:
    element: object
    text: str
    in_table: bool
    is_heading: bool = False
    level: int = 0
    names: list[str] = field(default_factory=list)


@dataclass
class Manuscript:
    paragraphs: list[Para]
    title: str = ""
    running_title: str = ""
    abstract: str = ""
    abstract_labels: int = 0
    keywords: list[str] = field(default_factory=list)
    main_words: int = 0
    main_words_reliable: bool = False
    methods_words: int = 0
    sections: set[str] = field(default_factory=set)
    references: list[Para] = field(default_factory=list)
    figures: int = 0
    tables: int = 0


def _style_names(doc) -> dict[str, str]:
    names = {}
    for style in doc.styles:
        try:
            names[style.style_id] = style.name or ""
        except (AttributeError, KeyError):
            continue
    return names


def _classify(element, text: str, style_name: str) -> tuple[bool, int, list[str]]:
    stripped = text.strip()
    norm = re.sub(r"^\s*(\d+(\.\d+)*\.?|[IVX]+\.)\s*", "", stripped).rstrip(":.").strip().lower()
    names = _ALIAS_TO_NAME.get(norm, [])
    match = re.match(r"heading\s*(\d)", style_name, re.I)
    if match:
        return True, int(match.group(1)), names
    if names and len(stripped) <= 60:
        return True, 1, names
    runs = [r for r in element.iter(qn("w:r")) if "".join(t.text or "" for t in r.iter(qn("w:t"))).strip()]
    all_bold = bool(runs) and all(
        r.find(qn("w:rPr")) is not None and r.find(qn("w:rPr")).find(qn("w:b")) is not None for r in runs)
    if all_bold and len(stripped) <= 80 and not stripped.endswith("."):
        return True, 2, []
    return False, 0, []


def analyze(doc) -> Manuscript:
    styles = _style_names(doc)
    paras = []
    for element, in_table in body_paragraphs(doc):
        text = paragraph_text(element)
        ppr = element.find(qn("w:pPr"))
        style = ppr.find(qn("w:pStyle")) if ppr is not None else None
        style_name = styles.get(style.get(qn("w:val")), "") if style is not None else ""
        para = Para(element, text, in_table)
        if text.strip() and not in_table:
            para.is_heading, para.level, para.names = _classify(element, text, style_name)
            if style_name.lower() == "title":
                para.is_heading, para.names = False, ["Title"]
        paras.append(para)

    ms = Manuscript(paragraphs=paras)
    nonempty = [p for p in paras if p.text.strip() and not p.in_table]
    title = next((p for p in nonempty if "Title" in p.names), None)
    if title is None:
        title = next((p for p in nonempty if not p.names), None)
    ms.title = title.text.strip() if title else ""

    current: list[str] = []
    current_level = 0
    abstract_parts: list[str] = []
    seen_intro = False
    main_words = 0
    main_open = False
    for p in nonempty:
        text = p.text.strip()
        inline = re.match(r"^(running (?:title|head)|short title)\s*[:\-–]\s*(.+)$", text, re.I)
        if inline:
            ms.running_title = inline.group(2).strip()
            continue
        inline = re.match(r"^key\s?words?\s*[:\-–—]\s*(.+)$", text, re.I)
        if inline:
            ms.keywords = [k.strip() for k in re.split(r"[;,•|·]", inline.group(1).rstrip(".")) if k.strip()]
            ms.sections.add("Keywords")
            current = []
            continue
        inline = re.match(r"^abstract\s*[:\-–—.]\s*(.{40,})$", text, re.I)
        if inline:
            abstract_parts.append(inline.group(1))
            ms.sections.add("Abstract")
            current = ["Abstract"]
            current_level = 1
            continue
        if p.is_heading:
            inside_abstract = "Abstract" in current and (p.level > current_level or (
                p.level >= 2 and p.names and p.names[0] in ("Introduction", "Methods", "Results", "Discussion", "Conclusions")))
            if inside_abstract:
                ms.abstract_labels += 1
                continue
            if p.names:
                ms.sections.update(p.names)
                current, current_level = p.names, p.level
                if "Introduction" in p.names:
                    seen_intro, main_open = True, True
                elif set(p.names) & END_OF_MAIN:
                    main_open = False
                elif set(p.names) & {"Methods", "Results", "Discussion", "Conclusions"}:
                    main_open = True
            elif "References" in current and p.level <= max(current_level, 1):
                current = []  # an appendix or other part after the reference list
            elif p.level <= current_level:
                # an unrecognised heading closes the abstract and belongs to the main text
                if "Abstract" in current or "Keywords" in current:
                    current = []
                    main_open = True
            continue
        if "Abstract" in current:
            abstract_parts.append(text)
            if re.match(r"^(background|objectives?|aims?|methods?|results?|conclusions?|design|setting|purpose)\s*:", text, re.I):
                ms.abstract_labels += 1
        elif "References" in current:
            ms.references.append(p)
        elif "Keywords" in current and not ms.keywords:
            ms.keywords = [k.strip() for k in re.split(r"[;,•|·]", text.rstrip(".")) if k.strip()]
        elif main_open and not CAPTION_RE.match(text):
            main_words += count_words(text)
            if "Methods" in current:
                ms.methods_words += count_words(text)

    ms.abstract = "\n".join(abstract_parts)
    ms.main_words = main_words
    ms.main_words_reliable = seen_intro and main_words > 0

    captions = {"fig": set(), "table": set()}
    for p in nonempty:
        match = CAPTION_RE.match(p.text)
        if match and not SUPPLEMENT_RE.match(p.text):
            captions["table" if match.group(1).lower() == "table" else "fig"].add(int(match.group(2)))
    body = doc.element.body
    drawings = sum(1 for _ in body.iter(qn("w:drawing"), qn("w:pict")))
    ms.figures = len(captions["fig"]) or drawings
    ms.tables = max(len(captions["table"]), sum(1 for t in body.iter(qn("w:tbl")) if not any(a.tag == qn("w:tbl") for a in t.iterancestors())))
    return ms
