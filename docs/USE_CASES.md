# Use cases and roadmap

Filter: useful, fast, costs little to run, needs little attention from the owner.

## Built
| Use | Who | Tier | Running cost |
|---|---|---|---|
| Format and check for a journal | every submission | Free 3 / Pro 100 | server only |
| Health check: citations, figures, abbreviations | any draft, theses | Free | none |
| Where else does it fit | after a rejection | Free | none |
| Statement builder | every submission, search traffic | Free | none (browser) |
| Retracted-reference check | reviews, clinical papers, supervisors | Pro | none (public API) |
| Anonymized copy | double-blind journals, conferences | Pro | server only |
| Add thesis, conference or grant guidelines | students, grant writers | Free | about $0.10–0.25 once each with AI |

## Worth building next, in order
1. **Email verification.** Protects the free limit. Needs only the SMTP already supported.
2. **Annual plan ($80–90).** A Stripe price and a button; less churn between papers.
3. **"Rules confirmed by users" badge.** Lets users verify the library instead of you.
4. **Lab or department plan.** One invoice, several seats. Build when a lab asks.
5. **Missing-DOI finder** through Crossref, so the retraction check covers more references.
6. **LaTeX checks** (health checks and limits only, no rewriting).

## Deliberately left out
- Writing, paraphrasing, summarising or cover-letter generation: breaks the "not AI writing" promise
  and adds cost per use.
- Plagiarism checking and journal recommendation by topic: need paid data and ongoing support.
- PDF input: unreliable to parse, which creates support work.

## Honest note on subscriptions
Researchers submit a few times a year, so many will subscribe for a month and cancel. Watch
retention; an annual plan, a one-off "submission pass" or lab plans may fit better than monthly.
