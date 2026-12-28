"""Ask Crossref whether cited works carry a retraction or concern notice.

Only DOIs are sent. Crossref records notices (including Retraction Watch's) on
the affected work under `updated-by`.
"""
from __future__ import annotations

import httpx

from .analyze import Manuscript
from .health import DOI_RE
from .. import config

API = "https://api.crossref.org/works"
SERIOUS = {"retraction": "Retracted", "withdrawal": "Withdrawn", "removal": "Removed",
           "expression_of_concern": "Expression of concern", "expression-of-concern": "Expression of concern"}
BATCH = 40


class LookupFailed(RuntimeError):
    pass


def reference_dois(ms: Manuscript) -> tuple[list[tuple[int, str]], int]:
    """(reference number, doi) pairs, and how many entries have no DOI."""
    found, without = [], 0
    for number, p in enumerate((p for p in ms.references if not p.is_heading), 1):
        match = DOI_RE.search(p.text)
        doi = match.group(0).rstrip(".,;:)]}").lower() if match else ""
        if doi and "," not in doi:  # a comma would break Crossref's filter syntax
            found.append((number, doi))
        else:
            without += 1
    return found[:400], without + max(0, len(found) - 400)


def fetch_records(dois: list[str]) -> dict[str, dict]:
    records: dict[str, dict] = {}
    agent = "SubmitReady/1.0" + (f" (mailto:{config.SUPPORT_EMAIL})" if config.SUPPORT_EMAIL else "")
    try:
        with httpx.Client(timeout=20, headers={"User-Agent": agent}) as client:
            for start in range(0, len(dois), BATCH):
                chunk = dois[start:start + BATCH]
                response = client.get(API, params={"filter": ",".join(f"doi:{d}" for d in chunk), "rows": len(chunk)})
                response.raise_for_status()
                for item in response.json()["message"]["items"]:
                    records[item["DOI"].lower()] = item
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise LookupFailed("The Crossref database could not be reached. Please try again shortly.") from exc
    return records


def check(ms: Manuscript, fetch=None) -> dict:
    pairs, without = reference_dois(ms)
    records = (fetch or fetch_records)([d for _, d in pairs]) if pairs else {}
    flagged, unknown = [], []
    for number, doi in pairs:
        record = records.get(doi)
        if record is None:
            unknown.append(number)
            continue
        kinds = {SERIOUS[u.get("type", "").lower()] for u in record.get("updated-by") or []
                 if u.get("type", "").lower() in SERIOUS}
        if kinds:
            flagged.append({"number": number, "doi": doi, "kind": ", ".join(sorted(kinds))})
    return {"flagged": flagged, "checked": len(pairs) - len(unknown), "unknown": unknown, "without_doi": without}
