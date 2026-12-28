"""Suggest DOIs for reference entries that have none, using Crossref's free search.

Suggestions only: the manuscript is never edited, and a match is offered only
when the found title and year both appear in the user's own entry.
"""
from __future__ import annotations

import html
import re
import time

import httpx

from .analyze import Manuscript
from .health import DOI_RE
from .retractions import API, LookupFailed
from .. import config

MAX_LOOKUPS = 30
TIME_BUDGET = 30.0


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", html.unescape(re.sub(r"<[^>]+>", " ", text)).lower())


def matches(entry: str, item: dict) -> bool:
    title = _words(" ".join(item.get("title") or [])[:400])
    parts = (item.get("issued") or {}).get("date-parts") or [[None]]
    year = str(parts[0][0] or "")
    if len(title) < 4 or not year:
        return False
    # the whole title, in order, as whole words
    return f" {' '.join(title)} " in f" {' '.join(_words(entry))} " and year in _words(entry)


def search_crossref(entry: str) -> dict | None:
    agent = "SubmitReady/1.0" + (f" (mailto:{config.SUPPORT_EMAIL})" if config.SUPPORT_EMAIL else "")
    try:
        response = httpx.get(API, params={"query.bibliographic": entry[:500], "rows": 3, "select": "DOI,title,issued"},
                             headers={"User-Agent": agent}, timeout=10)
        response.raise_for_status()
        items = response.json()["message"]["items"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise LookupFailed("The Crossref database could not be reached. Please try again shortly.") from exc
    return next((i for i in items if matches(entry, i)), None)


def suggest(ms: Manuscript, search=None) -> dict:
    missing = [(n, p.text) for n, p in enumerate((p for p in ms.references if not p.is_heading), 1)
               if not DOI_RE.search(p.text) and len(_words(p.text)) >= 6]
    found, searched, deadline = [], 0, time.monotonic() + TIME_BUDGET
    for number, text in missing[:MAX_LOOKUPS]:
        if time.monotonic() > deadline:
            break
        item = (search or search_crossref)(text)
        searched += 1
        if item and re.fullmatch(r"10\.\d{4,9}/\S{1,200}", item.get("DOI", "")):
            found.append({"number": number, "doi": item["DOI"], "entry": text[:300]})
    return {"found": found, "searched": searched, "skipped": len(missing) - searched}
