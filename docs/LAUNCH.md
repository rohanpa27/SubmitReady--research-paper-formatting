# Launch checklist

Steps marked **you** need your money, identity or judgement.

## 1. Verify the journal library (before anyone sees it) — you
On a computer with normal internet access and `ANTHROPIC_API_KEY` set:

    python -m scripts.verify_journals

For each journal, open the official page, correct the rules (sign up, run
`python -m scripts.make_admin you@...`, then Journals → Edit rules → tick "verified").
Delete or keep "unverified" anything you cannot confirm. Aim for 20–30 verified journals
in one field rather than a few in many.

## 2. Test with real papers — you
Also run a retraction check on a reference list containing a known retracted DOI, to confirm the
live Crossref reply matches what the app expects. Run 5–10 real manuscripts (yours or colleagues', with permission) and open each result in
**Microsoft Word**. Include Zotero/EndNote citations, equations, landscape tables and
tracked changes.

## 3. Name and domain — you
A web search found no product called SubmitReady. That is not a trademark search, and
domain availability was **not** checked. Check `submitready.com`, `.app`, `.io` or
`getsubmitready.com` at a registrar, and search the USPTO database. The name is set by `SITE_NAME`.

## 4. Deploy
- Render: New → Blueprint → this repository (`render.yaml`). Add the environment values.
  Check current pricing; a persistent disk needs a paid instance.
- Add your domain in Render, set the DNS records it shows, set `BASE_URL`.
- Sign up on the live site, then run `make_admin` in the Render shell.
- The app snapshots the database daily into `/data/backups` on the same disk; also turn on your
  host's disk snapshots.

## 5. Accounts to create — you
| Service | For | Notes |
|---|---|---|
| Anthropic API | reading guidelines | set a monthly spend limit |
| Stripe | subscriptions | create a $10/month price (and, if wanted, a yearly one for `STRIPE_PRICE_ID_ANNUAL`); webhook `/stripe/webhook` with `checkout.session.completed` and `customer.subscription.*`; enable the customer portal; test in test mode first |
| Email (SMTP) | email confirmation, password reset, support | once set, new users must confirm their email before downloading |

## 6. Legal — you
Have the privacy policy and terms reviewed; add your legal name and address. If you will
sell to the EU or UK, add what GDPR requires. Check whether your university or employer has
any claim on the project.

## Costs (estimates from list prices; measure after launch)
- Reading a new journal: about $0.10–0.25, once, then shared.
- Checking and formatting: server time only.
- Reference restyling: about $0.25 for a 100-entry list, so at most about $2.50 per subscriber a
  month with the cap of 10. Every other Pro feature costs only server time.
- On a $10 charge Stripe takes about $0.60 (card fee plus billing); check current rates.
- Hosting about $7–10 a month, domain about $10–40 a year, Stripe fees per charge.

## Next product steps
See `USE_CASES.md`.
