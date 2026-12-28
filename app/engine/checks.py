"""Compare a manuscript against a journal profile. Read-only."""
from __future__ import annotations

from docx.oxml.ns import qn

from .analyze import Manuscript, count_words
from .profile import LIMIT_FIELDS


def _item(status: str, title: str, detail: str) -> dict:
    return {"status": status, "title": title, "detail": detail}


def _limit(items, label, actual, maximum, unit):
    if actual <= maximum:
        items.append(_item("pass", label, f"{actual:,} {unit} (limit {maximum:,})."))
    else:
        items.append(_item("fix", label, f"{actual:,} {unit}; the limit is {maximum:,}. Reduce by {actual - maximum:,}."))


def run_checks(doc, ms: Manuscript, profile: dict) -> list[dict]:
    limits = profile["limits"]
    items: list[dict] = []

    if "title_words" in limits and ms.title:
        _limit(items, "Title length", count_words(ms.title), limits["title_words"], "words")
    if "title_chars" in limits and ms.title:
        _limit(items, "Title length", len(ms.title), limits["title_chars"], "characters")
    for key, measure, unit in (("running_title_chars", len, "characters"), ("running_title_words", count_words, "words")):
        if key in limits:
            if ms.running_title:
                _limit(items, "Running title", measure(ms.running_title), limits[key], unit)
            else:
                items.append(_item("review", "Running title", f"We found no line starting “Running title:”. This journal limits it to {limits[key]} {unit}."))
    if "abstract_words" in limits:
        if ms.abstract:
            _limit(items, "Abstract length", count_words(ms.abstract), limits["abstract_words"], "words")
        else:
            items.append(_item("review", "Abstract length", "We could not find a section headed “Abstract”, so it was not counted."))
    if profile.get("abstract_structured") is not None and ms.abstract:
        structured = ms.abstract_labels >= 2
        if structured == profile["abstract_structured"]:
            items.append(_item("pass", "Abstract structure", "Matches the journal’s format."))
        else:
            want = "subheadings (for example Background, Methods, Results, Conclusions)" if profile["abstract_structured"] else "a single paragraph without subheadings"
            items.append(_item("fix", "Abstract structure", f"This journal asks for {want}."))
    if "main_words" in limits:
        if ms.main_words_reliable:
            without = profile.get("main_excludes_methods")
            _limit(items, "Main text length (excluding Methods)" if without else "Main text length",
                   ms.main_words - (ms.methods_words if without else 0), limits["main_words"], "words")
        else:
            items.append(_item("review", "Main text length", f"We could not tell where the main text starts. The limit is {limits['main_words']:,} words."))
    if "keywords_min" in limits or "keywords_max" in limits:
        n = len(ms.keywords)
        lo, hi = limits.get("keywords_min", 0), limits.get("keywords_max", 99)
        wanted = f"{lo}–{hi}" if "keywords_min" in limits and "keywords_max" in limits else (f"at least {lo}" if lo else f"at most {hi}")
        if not n:
            items.append(_item("fix" if lo else "review", "Keywords", f"No keyword line found. The journal asks for {wanted}."))
        elif lo <= n <= hi:
            items.append(_item("pass", "Keywords", f"{n} keywords (journal asks for {wanted})."))
        else:
            items.append(_item("fix", "Keywords", f"{n} keywords; the journal asks for {wanted}."))
    if "references_max" in limits:
        if ms.references:
            _limit(items, "Number of references", len(ms.references), limits["references_max"], "references")
        else:
            items.append(_item("review", "Number of references", f"No reference list was detected. The limit is {limits['references_max']}."))
    if "figures_tables_max" in limits:
        _limit(items, "Figures and tables", ms.figures + ms.tables, limits["figures_tables_max"], "figures and tables")

    for name in profile.get("required_sections", []):
        if name in ms.sections:
            items.append(_item("pass", f"Section: {name}", "Present."))
        else:
            items.append(_item("fix", f"Section: {name}", "Not found. Add it, or check that it has its own heading."))

    body = doc.element.body
    if next(body.iter(qn("w:ins"), qn("w:del")), None) is not None:
        items.append(_item("fix", "Tracked changes", "The file still contains tracked changes. Accept or reject them before submitting."))
    if next(body.iter(qn("w:commentRangeStart"), qn("w:commentReference")), None) is not None:
        items.append(_item("fix", "Comments", "The file still contains margin comments. Delete them before submitting."))
    instructions = " ".join(t.text or "" for t in body.iter(qn("w:instrText")))
    if any(marker in instructions for marker in ("ZOTERO", "EN.CITE", "Mendeley", "CSL_CITATION")):
        items.append(_item("review", "Citation manager", "Your citations are linked to a reference manager. Change the citation style there; we leave these fields untouched."))
    elif profile.get("reference_style") not in (None, "any") and ms.references:
        names = {"vancouver": "Vancouver", "apa": "APA", "nature": "Nature"}
        items.append(_item("review", "Reference style", f"Check that citations and references follow {names[profile['reference_style']]} style."))
    return items
