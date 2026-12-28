"""Journal profile: the structured form of a journal's author guidelines.

A profile only states what a journal asks for. Anything left as None is not
touched and not checked, so a missing rule can never damage a manuscript.
"""
from __future__ import annotations

# field -> (label, type, min, max)
LAYOUT_FIELDS = {
    "font_name": ("Font", str, None, None),
    "font_size_pt": ("Font size (pt)", float, 8, 16),
    "line_spacing": ("Line spacing", float, 1, 3),
    "margin_in": ("Margins (inches)", float, 0.5, 2),
    "page_size": ("Page size", str, None, None),
    "line_numbers": ("Line numbers", str, None, None),
    "page_numbers": ("Page numbers", bool, None, None),
    "single_column": ("Single column", bool, None, None),
}
LIMIT_FIELDS = {
    "title_words": ("Title (words, max)", 3, 100),
    "title_chars": ("Title (characters, max)", 20, 500),
    "running_title_words": ("Running title (words, max)", 1, 30),
    "running_title_chars": ("Running title (characters, max)", 10, 150),
    "abstract_words": ("Abstract (words, max)", 50, 1000),
    "main_words": ("Main text (words, max)", 500, 50000),
    "keywords_min": ("Keywords (minimum)", 1, 20),
    "keywords_max": ("Keywords (maximum)", 1, 30),
    "references_max": ("References (maximum)", 5, 500),
    "figures_tables_max": ("Figures + tables (maximum)", 1, 100),
}
REFERENCE_STYLES = ("vancouver", "apa", "nature", "any")
ALLOWED_FONTS = ("Times New Roman", "Arial", "Calibri", "Helvetica", "Cambria", "Georgia")
SECTION_ALIASES = {
    "Abstract": ["abstract", "summary"],
    "Keywords": ["keywords", "key words"],
    "Introduction": ["introduction", "background"],
    "Methods": ["methods", "materials and methods", "methodology", "patients and methods", "materials & methods"],
    "Results": ["results", "results and discussion", "findings"],
    "Discussion": ["discussion", "results and discussion"],
    "Conclusions": ["conclusion", "conclusions"],
    "Data availability": ["data availability", "data availability statement", "availability of data and materials", "data sharing statement"],
    "Funding": ["funding", "funding statement", "funding information"],
    "Competing interests": ["competing interests", "conflict of interest", "conflicts of interest",
                            "declaration of competing interest", "conflict of interest statement"],
    "Ethics statement": ["ethics statement", "ethics approval", "ethics", "ethical approval",
                         "ethics approval and consent to participate"],
    "Author contributions": ["author contributions", "authors' contributions", "contributors"],
    "Acknowledgements": ["acknowledgements", "acknowledgments", "acknowledgement", "acknowledgment"],
    "References": ["references", "bibliography", "literature cited"],
    "Strengths and limitations": ["strengths and limitations of this study", "strengths and limitations"],
    "Key points": ["key points"],
}


def empty_profile(name: str = "") -> dict:
    return {
        "name": name, "publisher": "", "article_type": "Research article", "source_url": "",
        "layout": {}, "limits": {}, "abstract_structured": None, "main_excludes_methods": False, "required_sections": [],
        "reference_style": None, "evidence": {}, "notes": [],
    }


def clean_value(field: str, value):
    """Return a safe value for a profile field, or None if it is unusable."""
    if value is None:
        return None
    if field in LIMIT_FIELDS:
        _, lo, hi = LIMIT_FIELDS[field]
        try:
            number = int(value)
        except (TypeError, ValueError):
            return None
        return number if lo <= number <= hi else None
    if field in LAYOUT_FIELDS:
        _, kind, lo, hi = LAYOUT_FIELDS[field]
        if kind is bool:
            return value if isinstance(value, bool) else None
        if kind is float:
            try:
                number = float(value)
            except (TypeError, ValueError):
                return None
            return number if lo <= number <= hi else None
        text = str(value).strip()
        if field == "font_name":
            return next((f for f in ALLOWED_FONTS if f.lower() == text.lower()), None)
        if field == "page_size":
            return text.lower() if text.lower() in ("a4", "letter") else None
        if field == "line_numbers":
            return text.lower() if text.lower() in ("continuous", "per_page") else None
    if field == "reference_style":
        text = str(value).lower()
        return text if text in REFERENCE_STYLES else None
    if field == "abstract_structured":
        return value if isinstance(value, bool) else None
    return None


def sanitize(profile: dict) -> dict:
    out = empty_profile(str(profile.get("name", "")).strip()[:150])
    for key in ("publisher", "article_type", "source_url"):
        out[key] = str(profile.get(key) or out[key])[:500]
    for group, fields in (("layout", LAYOUT_FIELDS), ("limits", LIMIT_FIELDS)):
        for field in fields:
            value = clean_value(field, (profile.get(group) or {}).get(field))
            if value is not None:
                out[group][field] = value
    for field in ("abstract_structured", "reference_style"):
        out[field] = clean_value(field, profile.get(field))
    out["main_excludes_methods"] = profile.get("main_excludes_methods") is True
    out["required_sections"] = [s for s in profile.get("required_sections") or [] if s in SECTION_ALIASES]
    out["evidence"] = dict(profile.get("evidence") or {})
    out["notes"] = [str(n)[:500] for n in (profile.get("notes") or [])][:10]
    return out


def rule_rows(profile: dict) -> list[dict]:
    """Flatten a profile into display rows with their evidence."""
    rows = []
    evidence = profile.get("evidence", {})

    def add(field, label, value):
        rows.append({"field": field, "label": label, "value": value, "evidence": evidence.get(field)})

    for field, (label, *_rest) in LAYOUT_FIELDS.items():
        if field in profile["layout"]:
            value = profile["layout"][field]
            if isinstance(value, bool):
                value = "Required" if value else "Not required"
            elif isinstance(value, float):
                value = f"{value:g}"
            add(field, label, str(value).replace("_", " "))
    for field, (label, *_rest) in LIMIT_FIELDS.items():
        if field in profile["limits"]:
            add(field, label, f"{profile['limits'][field]:,}")
    if profile.get("abstract_structured") is not None:
        add("abstract_structured", "Abstract", "Structured (with subheadings)" if profile["abstract_structured"] else "Single unstructured paragraph")
    if profile.get("reference_style"):
        add("reference_style", "Reference style",
            {"vancouver": "Vancouver (numbered)", "apa": "APA (author–date)", "nature": "Nature (numbered)", "any": "Any consistent style"}[profile["reference_style"]])
    if profile.get("required_sections"):
        add("required_sections", "Required sections", ", ".join(profile["required_sections"]))
    return rows
