"""Consistency checks reviewers notice: citations, figure call-outs, abbreviations.

All are plain pattern matching: instant, free to run, and nothing leaves the server.
Because patterns can be wrong, findings are phrased as things to look at.
"""
from __future__ import annotations

import re

from docx.oxml.ns import qn

from .analyze import CAPTION_RE, Manuscript

DOI_RE = re.compile(r"\b10\.\d{4,9}/[^\s\"<>]+")
_PREFIX = re.compile(r"^\s*(\[\d+\]|\(\d+\)|\d+[.)])\s*")
_BRACKETS = re.compile(r"\[(\d{1,3}(?:\s*[,;–-]\s*\d{1,3})*)\]")
COMMON = set("""DNA RNA USA UK EU US CI SD SE OR HR RR PCR HIV AIDS BMI ANOVA WHO MRI CT ECG EEG PDF DOI URL ORCID
SARS COVID COVID-19 SARS-CoV-2 ID CO NO CO2 NHS II III IV VI VII VIII IX XI XII NIH FDA IRB IQR SEM AM PM OK PhD MD BSc MSc AI IT""".split())


MONTHS = {"January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December", "Since", "In", "Until"}


def _item(title, detail, status="review"):
    return {"status": status, "title": title, "detail": detail, "group": "health"}


def _some(values, limit=8) -> str:
    values = [str(v) for v in values]
    return ", ".join(values[:limit]) + (f" and {len(values) - limit} more" if len(values) > limit else "")


def expand(numbers: str) -> list[int]:
    out: list[int] = []
    for part in re.split(r"[,;]", numbers):
        ends = [int(x) for x in re.split(r"[–-]", part) if x.strip()]
        if len(ends) == 2 and 0 <= ends[1] - ends[0] < 100:
            out.extend(range(ends[0], ends[1] + 1))
        else:
            out.extend(ends)
    return out


def _text_paragraphs(ms: Manuscript) -> list:
    reference_ids = {id(p) for p in ms.references}
    return [p for p in ms.paragraphs if id(p) not in reference_ids and p.text.strip()]


def _bracket_citations(text: str) -> list[int]:
    cited: list[int] = []
    for match in _BRACKETS.finditer(text):
        # "95% CI [1, 3]" and "x in [0, 1]" are intervals, not citations
        if re.search(r"(\bCI|\bIQR|\brange|\bscale[ds]?(?:\s+to)?|\binterval|∈)\s*[,:=]?\s*$", text[:match.start()], re.I):
            continue
        numbers = expand(match.group(1))
        if 0 not in numbers:
            cited.extend(numbers)
    return cited


def _superscript_citations(paragraphs) -> list[int]:
    found: list[int] = []
    for p in paragraphs:
        for v in p.element.iter(qn("w:vertAlign")):
            if v.get(qn("w:val")) != "superscript":
                continue
            run = v.getparent().getparent()
            text = "".join(t.text or "" for t in run.findall(qn("w:t"))).strip()
            if re.fullmatch(r"\d{1,3}(?:\s*[,–-]\s*\d{1,3})*", text):
                before = run.getprevious()
                previous = "".join(t.text or "" for t in before.findall(qn("w:t"))) if before is not None else ""
                # "m2" or "10 6" is an exponent or unit, not a citation
                if not re.search(r"(\d|\b[cmkµ]?m)$", previous):
                    found.extend(expand(text))
    return found


def citation_checks(ms: Manuscript) -> list[dict]:
    references = [p for p in ms.references if not p.is_heading]
    if not references:
        return []
    text = _text_paragraphs(ms)
    cited: list[int] = []
    for p in text:
        cited.extend(_bracket_citations(p.text))
    if not cited:
        raised = _superscript_citations(text)
        if len(set(raised)) >= 3:
            cited = raised
    items = []
    total = len(references)
    if cited:
        unique = list(dict.fromkeys(cited))
        uncited = [n for n in range(1, total + 1) if n not in set(unique)]
        missing = sorted({n for n in unique if n > total})
        if uncited:
            items.append(_item("References never cited", f"We found no citation for reference {_some(uncited)}.", "fix"))
        if missing:
            items.append(_item("Citations without a reference", f"The text cites {_some(missing)}, but the list has {total} entries.", "fix"))
        first = [n for n in unique if 1 <= n <= total]
        late = next((b for a, b in zip(first, first[1:]) if b < a), None)
        if late:
            items.append(_item("Citation order", f"Numbered styles cite in order of first appearance. Reference {late} first appears after a higher number."))
        if not items:
            said = "Your one reference is cited." if total == 1 else f"All {total} references are cited and in order."
            items.append(_item("Citations and references", said, "pass"))
        return items

    body = re.sub(r"['’]s\b", "", "\n".join(p.text for p in text))
    year = r"((?:19|20)\d\d[a-z]?)"
    mentions = set()
    for group in re.findall(r"\(([^()]*(?:19|20)\d\d[a-z]?[^()]*)\)", body):
        for part in group.split(";"):
            found = re.search(rf"([A-Z][\w'’-]+)(?:\s+(?:et al\.?|(?:and|&)\s+[A-Z][\w'’-]+))?,?\s+{year}", part)
            if found:
                mentions.add((found.group(1), found.group(2)))
    mentions |= set(re.findall(rf"([A-Z][\w'’-]+)(?:\s+(?:et al\.?|(?:and|&)\s+[A-Z][\w'’-]+))?\s+\({year}(?:,\s*pp?\.[^()]*)?\)", body))
    mentions = {(n, y) for n, y in mentions if n not in MONTHS}
    if not mentions:
        return []
    listed = [_PREFIX.sub("", p.text) for p in references]
    orphans = sorted(f"{name} {y}" for name, y in mentions if not any(name in r and y[:4] in r for r in listed))
    unused = []
    for entry in listed:
        surname = re.match(r"\s*([A-Z][\w'’-]+)", entry)
        published = re.search(year, entry)
        authors = entry[:published.start()] if published else ""
        if surname and published and not any(
                (n == surname.group(1) or re.search(rf"(?<!\w){re.escape(n)}(?!\w)", authors)) and y[:4] == published.group(1)[:4]
                for n, y in mentions):
            unused.append(f"{surname.group(1)} {published.group(1)}")
    if orphans:
        items.append(_item("Citations without a reference", f"No matching entry found for: {_some(orphans)}.", "fix"))
    if unused:
        items.append(_item("References that may not be cited", f"We found no citation for: {_some(unused)}."))
    if not items:
        items.append(_item("Citations and references", "Author–year citations match the reference list.", "pass"))
    return items


def duplicate_references(ms: Manuscript) -> list[dict]:
    seen: dict[str, int] = {}
    pairs = []
    for number, p in enumerate((p for p in ms.references if not p.is_heading), 1):
        doi = DOI_RE.search(p.text)
        key = doi.group(0).rstrip(".,;)").lower() if doi else re.sub(r"\W+", "", _PREFIX.sub("", p.text)).lower()
        if key and key in seen:
            pairs.append(f"{seen[key]} and {number}")
        else:
            seen[key] = number
    return [_item("Possible duplicate references", f"These entries look the same: {_some(pairs)}.", "fix")] if pairs else []


def callout_checks(ms: Manuscript) -> list[dict]:
    items = []
    for kind, word in (("Figure", r"fig(?:ure|\.)?s?\.?"), ("Table", r"tables?")):
        captions, mentions = [], []
        for p in ms.paragraphs:
            caption = CAPTION_RE.match(p.text)
            if caption and caption.group(1).lower().startswith(kind[:3].lower()) and not re.match(r"^\s*\w+\.?\s*\d+[a-z]?\s+(shows|presents|illustrates|summari|lists|displays)", p.text, re.I):
                if not re.match(r"^\s*\w+\.?\s*S\d", p.text, re.I):  # supplementary items are numbered separately
                    captions.append(int(caption.group(2)))
                continue
            for match in re.finditer(rf"\b{word}\s*(\d+[A-Za-z]?(?:\s*[–-]\s*[A-Za-z]\b)?(?:\s*(?:,|and|&|–|-|to)\s*\d+[A-Za-z]?(?:\s*[–-]\s*[A-Za-z]\b)?)*)", p.text, re.I):
                numbers = re.sub(r"(?<=\d)[A-Za-z](?:\s*[–-]\s*[A-Za-z]\b)?", "", match.group(1))
                mentions.extend(expand(re.sub(r"\s*(and|&|to)\s*", lambda m: "-" if m.group(1) == "to" else ",", numbers)))
        if not captions:
            continue
        order = list(dict.fromkeys(mentions))
        uncited = sorted(set(captions) - set(order))
        unknown = sorted(set(order) - set(captions))
        if uncited:
            items.append(_item(f"{kind}s not mentioned in the text", f"{kind} {_some(uncited)} has a caption but is never referred to.", "fix"))
        if unknown:
            items.append(_item(f"{kind}s mentioned but missing", f"The text refers to {kind} {_some(unknown)}, but we found no caption."))
        known = [n for n in order if n in captions]
        if known != sorted(known):
            items.append(_item(f"{kind} order", f"{kind}s are first mentioned in the order {_some(known)}."))
    return items


def abbreviation_checks(ms: Manuscript) -> list[dict]:
    text = _text_paragraphs(ms)
    start = next((i for i, p in enumerate(text) if p.is_heading and "Introduction" in p.names), None)
    if start is None:
        return []
    end = next((i for i, p in enumerate(text) if i > start and p.is_heading and set(p.names) &
                {"References", "Acknowledgements", "Funding", "Author contributions", "Competing interests"}), len(text))
    body = "\n".join(p.text for p in text[start:end] if not p.is_heading)
    defined: dict[str, int] = {}
    repeated = []
    for match in re.finditer(r"\(([A-Z][A-Za-z0-9-]{1,9}?)(s?)\)", body):
        short = match.group(1)
        if sum(c.isupper() for c in short) < 2:
            continue
        if short in defined:
            repeated.append(short)
        else:
            defined[short] = match.start(1)
    early, unused, unexplained = [], [], []
    for short, position in defined.items():
        uses = [m.start() for m in re.finditer(rf"(?<![\w-]){re.escape(short)}s?(?![\w-])", body)]
        if uses and uses[0] < position and short not in COMMON:
            early.append(short)
        if len(uses) <= 1:
            unused.append(short)
    counts: dict[str, int] = {}
    for token in re.findall(r"(?<![\w-])([A-Z]{2,6})s?(?![\w-])", body):
        counts[token] = counts.get(token, 0) + 1
    unexplained = [t for t, n in counts.items() if n >= 2 and t not in defined and t not in COMMON]
    items = []
    if unexplained:
        items.append(_item("Abbreviations never defined", f"Used in the main text without a definition there: {_some(unexplained)}."))
    if early:
        items.append(_item("Abbreviations used before definition", _some(early) + "."))
    if unused:
        items.append(_item("Defined but not used again", f"{_some(unused)}. Consider writing these in full."))
    if repeated:
        items.append(_item("Defined more than once", _some(dict.fromkeys(repeated)) + "."))
    return items


def run_health(ms: Manuscript) -> list[dict]:
    return citation_checks(ms) + duplicate_references(ms) + callout_checks(ms) + abbreviation_checks(ms)
