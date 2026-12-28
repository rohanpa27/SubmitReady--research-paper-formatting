# SubmitReady

Check a manuscript against a journal's author guidelines and get a correctly laid-out
Word file back, without any change to the wording.

## Run it

    python3 -m venv .venv && . .venv/bin/activate
    pip install -r requirements-dev.txt
    uvicorn app.main:app --reload        # http://localhost:8000
    python -m pytest -q
    python -m scripts.make_sample sample.docx   # a fictional paper to try it with

## What works

- Readiness report: title, running title, abstract, main text, keywords, references,
  figures and tables, required sections, tracked changes and comments.
- Layout: font, size, spacing, margins, page size, line numbers, page numbers, single column.
- Content check: no file is delivered if text, figures, tables or emphasis differ.
- Journal library: add from a web address or pasted text; every extracted rule needs a quote
  found in the source. Public-page profiles are shared; pasted ones stay private.
- Accounts, free quota, Stripe subscription, admin page, one-hour file deletion.
- Manuscript health check (free): uncited or missing references, citation order, duplicates,
  figure and table call-outs, abbreviations.
- "Where else does it fit?" (free): one paper against every journal in the library.
- Author statement builder (free, runs in the browser).
- LaTeX (.tex) files can be checked (limits, sections, manuscript health); they are never rewritten.
- Cover letter builder from the author's own words (free, runs in the browser).
- Retracted-reference check against Crossref (Pro, no key or fee; sends DOIs only).
- Missing-DOI finder (Pro, no key or fee; sends the entries without a DOI to Crossref).
- Users can record that they checked a journal's rules; editing the rules resets the count.
- Anonymized copy for double-blind review (Pro).
- Optional reference restyling (Pro, needs an AI key).
- Daily database snapshot, seven kept, on the same disk.

## What does not (yet)

- **The seeded journal rules are unverified.** They come from search summaries because journal
  sites were unreachable while building. See `docs/LAUNCH.md`, step 1.
- The Claude, Stripe and Crossref integrations are tested against local stand-ins, never the live services.
- Health checks are pattern matching and will sometimes miss or over-report.
- Word only: no LaTeX or PDF. No in-text citation conversion, heading restyling or title-page rework.
- No email verification, so free limits can be dodged with new accounts.
- Privacy policy and terms are drafts.
- Word counts are estimates. Rendering was checked in LibreOffice, not Microsoft Word.

## Layout

    app/engine/   profile, analysis, checks, formatting, content check, extraction, references
    app/main.py   web routes
    app/templates, app/static
    scripts/      seed builder, journal verifier, sample paper, make_admin
    docs/         launch checklist, marketing kit

Settings are environment variables; see `.env.example`. Run a single server process.
