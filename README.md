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
- Optional reference restyling (Pro, needs an AI key).

## What does not (yet)

- **The seeded journal rules are unverified.** They come from search summaries because journal
  sites were unreachable while building. See `docs/LAUNCH.md`, step 1.
- The Claude and Stripe integrations are tested against local stand-ins, never the live services.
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
