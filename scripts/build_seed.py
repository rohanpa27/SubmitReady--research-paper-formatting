"""Writes app/journals_seed.json.

These profiles were compiled from web search summaries, NOT read directly from the
journals' pages, so every one ships as "unverified". Run scripts/verify_journals.py
on a machine with open internet access, then correct and mark each one verified.
"""
import json
from pathlib import Path

OFFICIAL, SECONDARY = "official", "secondary"


def journal(slug, name, publisher, url, rules, sections=(), note="", excludes_methods=False):
    profile = {"slug": slug, "name": name, "publisher": publisher, "article_type": "Research article",
               "source_url": url, "layout": {}, "limits": {}, "abstract_structured": None,
               "main_excludes_methods": excludes_methods, "required_sections": list(sections),
               "reference_style": None, "evidence": {}, "notes": [note] if note else []}
    for group, field, value, level in rules:
        if group:
            profile[group][field] = value
        else:
            profile[field] = value
        profile["evidence"][field] = {"url": url, "level": level, "quote": ""}
    return profile


L, M, T = "layout", "limits", None
JOURNALS = [
    journal("plos-one", "PLOS ONE", "PLOS", "https://journals.plos.org/plosone/s/submission-guidelines", [
        (L, "line_spacing", 2.0, OFFICIAL), (L, "single_column", True, OFFICIAL), (L, "line_numbers", "continuous", SECONDARY),
        (M, "title_chars", 250, SECONDARY), (M, "running_title_chars", 100, SECONDARY), (M, "abstract_words", 300, SECONDARY),
        (T, "abstract_structured", False, SECONDARY), (T, "reference_style", "vancouver", OFFICIAL)]),
    journal("scientific-reports", "Scientific Reports", "Springer Nature",
            "https://www.nature.com/srep/author-instructions/submission-guidelines", [
                (M, "title_words", 20, OFFICIAL), (M, "main_words", 4500, OFFICIAL), (M, "abstract_words", 200, SECONDARY),
                (M, "figures_tables_max", 8, SECONDARY), (T, "abstract_structured", False, SECONDARY)],
            excludes_methods=True),
    journal("frontiers", "Frontiers (Original Research)", "Frontiers", "https://www.frontiersin.org/about/author-guidelines", [
        (M, "abstract_words", 350, OFFICIAL), (M, "main_words", 12000, OFFICIAL), (M, "figures_tables_max", 15, OFFICIAL),
        (M, "keywords_min", 5, OFFICIAL), (M, "keywords_max", 8, OFFICIAL), (M, "running_title_words", 5, OFFICIAL)],
            sections=["Abstract", "Introduction", "Methods", "Results", "Discussion", "Ethics statement"],
            note="Limits can differ between Frontiers journals. Check your journal's article types page."),
    journal("sensors-mdpi", "Sensors", "MDPI", "https://www.mdpi.com/journal/sensors/instructions", [
        (M, "abstract_words", 200, SECONDARY), (M, "keywords_min", 3, SECONDARY), (M, "keywords_max", 10, SECONDARY),
        (T, "reference_style", "any", OFFICIAL)],
            sections=["Abstract", "Keywords", "Introduction", "Methods", "Results", "Conclusions"]),
    journal("peerj", "PeerJ", "PeerJ", "https://peerj.com/about/author-instructions/", [
        (L, "page_size", "letter", OFFICIAL), (T, "reference_style", "any", OFFICIAL)]),
    journal("bmj-open", "BMJ Open", "BMJ", "https://bmjopen.bmj.com/pages/authors", [
        (T, "abstract_structured", True, SECONDARY), (T, "reference_style", "vancouver", SECONDARY)],
            sections=["Abstract", "Strengths and limitations"]),
    journal("jama-network-open", "JAMA Network Open", "American Medical Association",
            "https://jamanetwork.com/pages/jama-network-open-instructions-for-authors", [
                (M, "main_words", 3000, SECONDARY), (M, "figures_tables_max", 5, SECONDARY),
                (T, "abstract_structured", True, SECONDARY)], sections=["Abstract", "Key points"]),
]


def preset(slug, name, layout, reference_style, limits, note):
    return {"slug": slug, "name": name, "publisher": "Style preset", "article_type": "Any manuscript", "source_url": "",
            "layout": layout, "limits": limits, "abstract_structured": None, "main_excludes_methods": False,
            "required_sections": [], "reference_style": reference_style, "evidence": {}, "notes": [note], "status": "preset"}


PRESETS = [
    preset("standard-review-manuscript", "Standard peer-review manuscript",
           {"font_name": "Times New Roman", "font_size_pt": 12.0, "line_spacing": 2.0, "margin_in": 1.0,
            "line_numbers": "continuous", "page_numbers": True, "single_column": True}, None, {},
           "A widely used layout for peer review. Not tied to any one journal."),
    preset("apa-7-manuscript", "APA 7th edition manuscript",
           {"font_name": "Times New Roman", "font_size_pt": 12.0, "line_spacing": 2.0, "margin_in": 1.0,
            "page_size": "letter", "page_numbers": True}, "apa", {},
           "Core APA layout. It does not cover every APA rule, such as heading levels or table design."),
]

if __name__ == "__main__":
    for j in JOURNALS:
        j["status"] = "unverified"
    out = Path(__file__).resolve().parent.parent / "app" / "journals_seed.json"
    out.write_text(json.dumps(PRESETS + JOURNALS, indent=1) + "\n")
    print(f"wrote {len(PRESETS + JOURNALS)} profiles")
