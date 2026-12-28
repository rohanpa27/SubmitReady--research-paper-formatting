"""Upload → check → (optionally) a formatted copy with an integrity proof."""
from __future__ import annotations

from . import checks, health, integrity, references
from .analyze import analyze
from .docx_io import load
from .format import apply_layout, save

COMMON_LAYOUT = {"line_spacing": 2.0, "line_numbers": "continuous", "page_numbers": True, "margin_in": 1.0}


class IntegrityError(RuntimeError):
    pass


def summarize(ms) -> dict:
    from .analyze import count_words
    return {"title": ms.title[:300], "abstract_words": count_words(ms.abstract), "main_words": ms.main_words,
            "references": len(ms.references), "figures": ms.figures, "tables": ms.tables, "keywords": len(ms.keywords)}


def check(data: bytes, profile: dict) -> dict:
    doc = load(data)
    ms = analyze(doc)
    return {"items": checks.run_checks(doc, ms, profile) + health.run_health(ms), "summary": summarize(ms)}


def format_document(data: bytes, profile: dict, extra_layout: dict | None = None,
                    restyle_references: bool = False, parser=references.parse) -> tuple[bytes, dict]:
    doc = load(data)
    ms = analyze(doc)
    reference_report, rewritten = [], set()
    style = profile.get("reference_style")
    if restyle_references and style in references.STYLES:
        managed = any(i["title"] == "Citation manager" for i in checks.run_checks(doc, ms, profile))
        wanted = "author-date" if style == "apa" else "numbered"
        if not managed and references.citation_scheme(ms) == wanted:
            reference_report, rewritten = references.restyle(ms, style, parser)
    # baseline is taken after reference restyling and excludes those entries, which were verified one by one
    before = integrity.fingerprint(doc, skip=rewritten)
    # the journal's rules win over the user's optional extras
    layout = {**(extra_layout or {}), **profile["layout"]}
    changes = apply_layout(doc, layout)
    if restyle_references and style in references.STYLES and not reference_report:
        changes.append("References were not restyled: your in-text citations don’t match this style, or a reference manager controls them.")
    output = save(doc)

    result = load(output)
    result_ms = analyze(result)
    skip_texts = {r["after"] for r in reference_report if r["after"]}
    skip = {p.element for p in result_ms.paragraphs if p.text in skip_texts}
    after = integrity.fingerprint(result, skip=skip)
    if before != after:
        raise IntegrityError("Formatting would have changed the content, so no file was produced.")
    restyled = sum(1 for r in reference_report if r["after"])
    if restyled:
        changes.append(f"Restyled {restyled} of {len(reference_report)} references. Please review each one below.")
    report = {
        "items": checks.run_checks(result, result_ms, profile) + health.run_health(result_ms),
        "summary": summarize(result_ms),
        "changes": changes,
        "references": reference_report,
        "fingerprint": integrity.digest(after),
    }
    return output, report


def compare(data: bytes, journals: list[dict]) -> list[dict]:
    """How close one manuscript is to each journal's measurable rules."""
    doc = load(data)
    ms = analyze(doc)
    rows = []
    for journal in journals:
        profile = journal["profile"]
        if not (profile["limits"] or profile["required_sections"]):
            continue
        items = [i for i in checks.run_checks(doc, ms, profile)
                 if i["title"] not in ("Tracked changes", "Comments", "Citation manager", "Reference style")]
        rows.append({"slug": journal["slug"], "name": journal["name"], "status": journal["status"],
                     "met": sum(i["status"] == "pass" for i in items), "total": len(items),
                     "fixes": [f"{i['title']}: {i['detail']}" for i in items if i["status"] == "fix"]})
    return sorted(rows, key=lambda r: (len(r["fixes"]), -r["met"], r["name"].lower()))
