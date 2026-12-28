"""SubmitReady web application."""
from __future__ import annotations

import contextlib
import io
import logging
import re
import secrets
import shutil
import threading
import time
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException

from . import billing, config, db, jobs, mail, security
from .engine import anonymize, dois, latex, package, pipeline, retractions
from .engine.analyze import analyze
from .engine.docx_io import BadDocument, load
from .engine.extract import extract_profile
from .engine.fetch import FetchError, fetch_text
from .engine.llm import LLMError
from .engine.profile import (ALLOWED_FONTS, LIMIT_FIELDS, REFERENCE_STYLES, SECTION_ALIASES, rule_rows, sanitize)
from .engine.references import STYLES

log = logging.getLogger("submitready")
ROOT = Path(__file__).parent
templates = Jinja2Templates(directory=ROOT / "templates")
templates.env.filters["host"] = lambda url: urlparse(url or "").hostname or ""
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _janitor() -> None:
    while True:
        try:
            jobs.purge_expired()
            db.backup()
        except Exception:
            log.exception("cleanup failed")
        time.sleep(300)


@asynccontextmanager
async def lifespan(_app):
    db.init()
    threading.Thread(target=_janitor, daemon=True).start()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


class Flash(Exception):
    """A problem to show the user in plain language."""

    def __init__(self, message: str, status: int = 400):
        self.message, self.status = message, status


def client_ip(request: Request) -> str:
    if config.CLIENT_IP_HEADER:
        # the last value is the one our own proxy added; earlier ones can be forged
        value = request.headers.get(config.CLIENT_IP_HEADER, "").split(",")[-1].strip()
        if value:
            return value
    return request.client.host if request.client else "?"


def render(request: Request, name: str, status: int = 200, **context) -> HTMLResponse:
    context.update(pro=is_pro(request.state.user), user=request.state.user, csrf=request.state.csrf, site=config.SITE_NAME, config=config)
    return templates.TemplateResponse(request, name, context, status_code=status)


def preview_gate(request: Request) -> Response | None:
    """For a private preview: only people who were given the link get in."""
    if not config.PREVIEW_KEY or request.url.path in ("/healthz", "/stripe/webhook"):
        return None
    expected = security.token_hash("preview:" + config.PREVIEW_KEY)
    if secrets.compare_digest(request.cookies.get("sr_preview", "").encode(), expected.encode()):
        return None
    if secrets.compare_digest(request.query_params.get("key", "").encode(), config.PREVIEW_KEY.encode()):
        response = RedirectResponse(request.url.path, status_code=303)  # takes the key out of the address bar
        set_cookie(response, "sr_preview", expected, 30 * 86400)
        return response
    return PlainTextResponse("Not found.", status_code=404)


@app.middleware("http")
async def context(request: Request, call_next):
    if (blocked := preview_gate(request)) is not None:
        return blocked
    length = request.headers.get("content-length", "" if request.method == "POST" else "0")
    if not length:
        return PlainTextResponse("Length required.", status_code=411)
    if not length.isdigit() or int(length) > config.MAX_UPLOAD_BYTES + 1_000_000:
        return PlainTextResponse("That file is too large (15 MB maximum).", status_code=413)
    request.state.user = security.session_user(request.cookies.get("sr_session"))
    csrf = request.cookies.get("sr_csrf") or secrets.token_urlsafe(24)
    request.state.csrf = csrf
    response = await call_next(request)
    if request.cookies.get("sr_csrf") != csrf:
        set_cookie(response, "sr_csrf", csrf, 365 * 86400)
    if getattr(request.state, "new_anon", None):
        set_cookie(response, "sr_anon", request.state.new_anon, 86400)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'self'; "
        "form-action 'self' https://checkout.stripe.com https://billing.stripe.com")
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if config.PREVIEW_KEY:
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
    if config.PRODUCTION:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


def set_cookie(response: Response, name: str, value: str, max_age: int) -> None:
    response.set_cookie(name, value, max_age=max_age, httponly=True, samesite="lax", secure=config.PRODUCTION)


@app.exception_handler(Flash)
async def on_flash(request: Request, exc: Flash):
    return render(request, "message.html", exc.status, heading="Something needs attention", message=exc.message)


@app.exception_handler(HTTPException)
async def on_http(request: Request, exc: HTTPException):
    if not hasattr(request.state, "user"):
        return PlainTextResponse(str(exc.detail), status_code=exc.status_code)
    message = "We couldn't find that page." if exc.status_code == 404 else str(exc.detail)
    return render(request, "message.html", exc.status_code, heading=str(exc.status_code), message=message)


def check_csrf(request: Request, token: str) -> None:
    if not secrets.compare_digest(token.encode(), request.cookies.get("sr_csrf", "").encode()) or not token:
        raise Flash("Your form expired. Go back, reload the page and try again.", 403)


# parsing documents is the memory-hungry part; cap it so a small server survives a busy moment
DOCUMENTS = threading.BoundedSemaphore(4)


def limit(request: Request, action: str, count: int, window: int, who: str = "") -> None:
    who = who or client_ip(request)
    if not security.limiter.allow(f"{action}:{who}", count, window):
        raise Flash("Too many attempts. Please wait a while and try again.", 429)


def require_user(request: Request):
    if not request.state.user:
        raise HTTPException(303, headers={"Location": "/login"})
    return request.state.user


@app.exception_handler(303)
async def on_redirect(_request, exc):
    return RedirectResponse(exc.headers["Location"], status_code=303)


def owners(request: Request) -> list[str]:
    keys = []
    if request.state.user:
        keys.append(f"u{request.state.user['id']}")
    if request.cookies.get("sr_anon"):
        keys.append("a" + security.token_hash(request.cookies["sr_anon"]))
    return keys


def uid(request: Request) -> int | None:
    return request.state.user["id"] if request.state.user else None


def anon_owner(token: str) -> int:
    """A visitor without an account owns their journals under a negative id (-1 means orphaned)."""
    return -(int(security.token_hash(token)[:13], 16) + 2)


def anon_token(request: Request) -> str:
    """The visitor's cookie value, issuing one if they have none yet."""
    token = request.cookies.get("sr_anon") or getattr(request.state, "new_anon", None)
    if not token:
        token = request.state.new_anon = secrets.token_urlsafe(24)
    return token


def viewer(request: Request) -> int | None:
    if request.state.user:
        return request.state.user["id"]
    token = request.cookies.get("sr_anon") or getattr(request.state, "new_anon", None)
    return anon_owner(token) if token else None


def is_pro(user) -> bool:
    return bool(user) and (user["plan"] == "pro" or bool(user["is_admin"]))


def quota(user) -> tuple[int, int]:
    maximum = config.PRO_LIMIT if is_pro(user) else config.FREE_LIMIT
    return db.usage_since(user["id"]), maximum


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


# ---------------------------------------------------------------- pages

@app.get("/", response_class=HTMLResponse)
def home(request: Request, journal: str = "", add: str = ""):
    return render(request, "home.html", journals=db.list_journals(viewer(request)), selected=journal, adding=bool(add))


@app.get("/how-it-works", response_class=HTMLResponse)
def how(request: Request):
    return render(request, "how.html")


@app.get("/privacy", response_class=HTMLResponse)
def privacy(request: Request):
    return render(request, "privacy.html")


@app.get("/terms", response_class=HTMLResponse)
def terms(request: Request):
    return render(request, "terms.html")


@app.get("/pricing", response_class=HTMLResponse)
def pricing(request: Request):
    return render(request, "pricing.html")


@app.get("/healthz")
def healthz():
    db.one("SELECT 1")
    return PlainTextResponse("ok")


@app.get("/robots.txt")
def robots():
    return PlainTextResponse(f"User-agent: *\nDisallow: /jobs/\nDisallow: /account\nSitemap: {config.BASE_URL}/sitemap.xml\n")


@app.get("/sitemap.xml")
def sitemap():
    paths = ["/", "/journals", "/pricing", "/how-it-works", "/statements"]
    paths += [f"/journals/{j['slug']}" for j in db.list_journals() if j["status"] != "community"]
    urls = "".join(f"<url><loc>{config.BASE_URL}{p}</loc></url>" for p in paths)
    return Response(f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>',
                    media_type="application/xml")


# ---------------------------------------------------------------- journals

@app.get("/journals", response_class=HTMLResponse)
def journal_list(request: Request, q: str = ""):
    return render(request, "journals.html", journals=db.list_journals(viewer(request), q[:100]), q=q[:100])


def create_journal(request: Request, name: str, url: str, text: str) -> str:
    """Read a journal's guidelines and save its profile. Returns the slug.

    A visitor without an account gets one added journal a day. A failed or unnecessary read
    does not use it up, but tries are capped because each one can cost an AI call.
    """
    name, url, text = name.strip()[:150], url.strip()[:500], text.strip()
    if not name:
        raise Flash("Please enter the journal’s name.")
    if request.state.user:
        limit(request, "extract", 10, 86400, f"u{request.state.user['id']}")
        owner = request.state.user["id"]
    else:
        key = f"extract-anon:{client_ip(request)}"
        if not security.limiter.allow(key, 1, 86400):
            raise Flash("Without an account you can add one journal a day. Create a free account to add more.", 429)
        owner = anon_owner(anon_token(request))
    saved = False
    try:
        if not request.state.user:
            limit(request, "extract-anon-try", 3, 86400)
        slug, saved = read_and_save(request, name, url, text, owner)
    finally:
        if not saved and not request.state.user:
            security.limiter.release(key)
    return slug


def read_and_save(request: Request, name: str, url: str, text: str, owner: int) -> tuple[str, bool]:
    """Returns (slug, whether a new journal was saved)."""
    limit(request, "extract-all", 300, 86400, "everyone")
    shared = False
    if url:
        existing = db.one("""SELECT slug FROM journals WHERE shared=1 AND status!='unverified'
                             AND json_extract(profile,'$.source_url')=?""", url)
        if existing:
            return existing['slug'], False
    try:
        if url and not text:
            text = fetch_text(url)
            # read by our server from a public page that names the journal, so others can benefit
            shared = " ".join(name.lower().split()) in " ".join(text.lower().split())
        if len(text) < 300:
            raise Flash("Paste more of the author guidelines (at least a few paragraphs), or give the page’s web address.")
        source = url if url.startswith(("https://", "http://")) else ""
        profile = sanitize(extract_profile(text, source, name))
    except (FetchError, LLMError) as exc:
        raise Flash(str(exc))
    if not (profile["layout"] or profile["limits"] or profile["required_sections"] or profile["reference_style"]):
        raise Flash("We could not find any formatting rules in that text. Check that it is the author guidelines page.")
    return db.add_journal(profile, owner, shared), True


@app.get("/journals/new", response_class=HTMLResponse)
def journal_new(request: Request):
    return render(request, "journal_new.html")


@app.post("/journals/new")
def journal_create(request: Request, csrf: str = Form(""), name: str = Form(""), url: str = Form(""), text: str = Form("")):
    check_csrf(request, csrf)
    response = redirect(f"/journals/{create_journal(request, name, url, text)}")
    if getattr(request.state, "new_anon", None):
        set_cookie(response, "sr_anon", request.state.new_anon, 86400)
    return response


@app.get("/journals/{slug}", response_class=HTMLResponse)
def journal_page(request: Request, slug: str):
    journal = db.get_journal(slug, viewer(request))
    if not journal:
        raise HTTPException(404)
    can_edit = journal["owner_id"] is not None and journal["owner_id"] == uid(request) and not journal["shared"]
    is_admin = bool(request.state.user and request.state.user["is_admin"])
    return render(request, "journal.html", journal=journal, profile=journal["profile"], rows=rule_rows(journal["profile"]),
                  can_edit=can_edit or is_admin, is_admin=is_admin,
                  host=urlparse(journal["profile"]["source_url"]).hostname,
                  confirmed=db.one("SELECT COUNT(*) FROM confirmations WHERE slug=?", slug)[0],
                  mine=bool(uid(request) and db.one("SELECT 1 FROM confirmations WHERE slug=? AND user_id=?", slug, uid(request))))


def editable(request: Request, slug: str) -> tuple[dict, bool]:
    user = require_user(request)
    journal = db.get_journal(slug, user["id"])
    is_admin = bool(user["is_admin"])
    if not journal or not (is_admin or (journal["owner_id"] == user["id"] and not journal["shared"])):
        raise HTTPException(404)
    return journal, is_admin


@app.get("/journals/{slug}/edit", response_class=HTMLResponse)
def journal_edit(request: Request, slug: str):
    journal, is_admin = editable(request, slug)
    return render(request, "journal_edit.html", journal=journal, profile=journal["profile"], limit_fields=LIMIT_FIELDS,
                  fonts=ALLOWED_FONTS, styles=REFERENCE_STYLES, sections=SECTION_ALIASES, is_admin=is_admin)


@app.post("/journals/{slug}/edit")
async def journal_save(request: Request, slug: str):
    form = await request.form()
    check_csrf(request, str(form.get("csrf", "")))
    journal, is_admin = editable(request, slug)
    old = journal["profile"]
    new = dict(old)
    new["layout"] = {k: form.get(k) or None for k in
                     ("font_name", "font_size_pt", "line_spacing", "margin_in", "page_size", "line_numbers")}
    for key in ("page_numbers", "single_column"):
        new["layout"][key] = True if form.get(key) else None
    new["limits"] = {k: form.get(k) or None for k in LIMIT_FIELDS}
    new["reference_style"] = form.get("reference_style") or None
    new["abstract_structured"] = {"yes": True, "no": False}.get(str(form.get("abstract_structured")))
    new["required_sections"] = form.getlist("required_sections")
    new = sanitize(new)
    # evidence only stays for values that were not changed
    for group in ("layout", "limits"):
        for key in list(new["evidence"]):
            if key in old[group] and old[group][key] != new[group].get(key):
                del new["evidence"][key]
    status = "verified" if is_admin and form.get("verified") else journal["status"]
    import json
    db.run("UPDATE journals SET profile=?, status=? WHERE slug=?", json.dumps(new), status, slug)
    if new != old:
        db.run("DELETE FROM confirmations WHERE slug=?", slug)
    return redirect(f"/journals/{slug}")


@app.post("/journals/{slug}/confirm")
def journal_confirm(request: Request, slug: str, csrf: str = Form("")):
    check_csrf(request, csrf)
    user = require_user(request)
    limit(request, "confirm", 20, 3600, f"u{user['id']}")
    if needs_verification(user):
        raise Flash("Please confirm your email first.", 403)
    if not db.get_journal(slug, user["id"]):
        raise HTTPException(404)
    db.run("INSERT OR IGNORE INTO confirmations (slug,user_id,created) VALUES (?,?,?)", slug, user["id"], time.time())
    return redirect(f"/journals/{slug}")


@app.post("/journals/{slug}/flag")
def journal_flag(request: Request, slug: str, csrf: str = Form(""), message: str = Form("")):
    check_csrf(request, csrf)
    limit(request, "flag", 10, 3600)
    if not db.get_journal(slug, viewer(request)) or not message.strip():
        raise Flash("Tell us what looks wrong.")
    db.run("INSERT INTO flags (slug,message,created) VALUES (?,?,?)", slug, message.strip()[:1000], time.time())
    return render(request, "message.html", heading="Thank you", message="Your report was saved. Corrections help every researcher who targets this journal.")


# ---------------------------------------------------------------- checking and formatting

def safe_name(filename: str) -> str:
    stem = re.sub(r"[^\w .-]+", "", Path(filename or "manuscript.docx").stem).strip()[:80] or "manuscript"
    return stem + ".docx"


@app.post("/check")
def check_paper(request: Request, csrf: str = Form(""), journal: str = Form(""), manuscript: UploadFile = File(None),
                bib: UploadFile = File(None), source: str = Form(""), new_name: str = Form(""),
                new_url: str = Form(""), new_text: str = Form("")):
    check_csrf(request, csrf)
    limit(request, "check", 30, 3600)
    if shutil.disk_usage(config.DATA_DIR).free < config.MIN_FREE_BYTES:
        log.error("disk nearly full: refusing uploads")
        raise Flash("We are unusually busy and cannot take new files for a little while. Please try again soon.", 503)
    adding = source == "new" or (not journal and bool(new_name.strip()))
    record = None if adding else db.get_journal(journal, viewer(request))
    if not adding and not record:
        raise Flash("Choose a journal from the list, or add yours.")
    if manuscript is None or not manuscript.filename:
        raise Flash("Choose your manuscript file.")
    data = manuscript.file.read(config.MAX_UPLOAD_BYTES + 1)
    if len(data) > config.MAX_UPLOAD_BYTES:
        raise Flash("That file is over 15 MB. Compress the images in Word and try again.", 413)
    if adding:  # only after the file is known to be present, so a slip does not use up an addition
        journal = create_journal(request, new_name, new_url, new_text)
        record = db.get_journal(journal, viewer(request))
    try:
        notes = []
        with DOCUMENTS:
            if latex.is_latex(data, manuscript.filename):
                references = bib.file.read(latex.MAX_SOURCE + 1) if bib is not None and bib.filename else None
                data, notes = latex.to_docx(data, references)
            report = pipeline.check(data, record["profile"])
        if notes:
            report["latex"] = notes
    except BadDocument as exc:
        raise Flash(str(exc))
    except Exception:
        log.exception("check failed")
        raise Flash("We could not read the structure of this document. Nothing was saved.", 500)
    anon = anon_token(request)
    owner = f"u{uid(request)}" if uid(request) else "a" + security.token_hash(anon)
    name = safe_name(manuscript.filename)
    if notes:
        name = name.removesuffix(".docx") + ".tex"
    job_id = jobs.create(owner, journal, name, data, report)
    db.run("UPDATE journals SET uses=uses+1 WHERE slug=?", journal)
    response = redirect(f"/jobs/{job_id}")
    set_cookie(response, "sr_anon", anon, 86400)
    return response


def load_job(request: Request, job_id: str) -> dict:
    job = jobs.get(job_id, owners(request))
    if not job:
        raise Flash("This report has expired or was deleted. Uploads are removed after one hour; please upload again.", 404)
    return job


@app.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_page(request: Request, job_id: str):
    job = load_job(request, job_id)
    journal = db.get_journal(job["slug"], viewer(request))
    if not journal:
        raise Flash("That journal profile is no longer available.", 404)
    used, maximum = quota(request.state.user) if request.state.user else (0, config.FREE_LIMIT)
    items = sorted(job["report"]["items"], key=lambda i: {"fix": 0, "review": 1, "pass": 2}[i["status"]])
    can_restyle = (journal["profile"]["reference_style"] in STYLES and config.ai_enabled()
                   and is_pro(request.state.user)
                   and db.usage_since(request.state.user["id"], "restyle") < config.RESTYLE_LIMIT)
    return render(request, "job.html", job=job, journal=journal, report=job["report"], items=items,
                  counts={s: sum(i["status"] == s for i in items) for s in ("fix", "review", "pass")},
                  remaining=max(0, maximum - used), can_restyle=can_restyle)


@app.post("/jobs/{job_id}/format")
def job_format(request: Request, job_id: str, csrf: str = Form(""), extras: str = Form(""), restyle: str = Form("")):
    check_csrf(request, csrf)
    user = require_user(request)
    job = load_job(request, job_id)
    journal = db.get_journal(job["slug"], user["id"])
    if not journal:
        raise Flash("That journal profile is no longer available.", 404)
    if needs_verification(user):
        raise Flash("Please confirm your email first: we sent you a link. You can send another from your Account page.", 403)
    if job["report"].get("latex"):
        raise Flash("Formatted copies are made from Word files. For LaTeX, use the journal’s class file.")
    credit = None
    if not job["formatted"]:  # re-running the same upload is free
        maximum = quota(user)[1]
        credit = db.reserve_credit(user["id"], job_id, maximum)
        if credit is None:
            raise Flash(f"You’ve used all {maximum} formatted downloads for the last {config.PERIOD_DAYS} days. "
                        "See Pricing for more. Readiness checks stay free.", 402)
    restyle_credit = None
    if restyle and is_pro(user) and config.ai_enabled():
        restyle_credit = db.reserve_credit(user["id"], job_id, config.RESTYLE_LIMIT, "restyle")
    try:
        data = (jobs.folder(job_id) / "original.docx").read_bytes()
        # restyling waits on the AI service, so it must not hold one of the slots meanwhile
        with contextlib.nullcontext() if restyle_credit is not None else DOCUMENTS:
            output, report = pipeline.format_document(
                data, journal["profile"], pipeline.COMMON_LAYOUT if extras else None,
                restyle_references=restyle_credit is not None)
    except Exception as exc:
        for reserved in (credit, restyle_credit):
            if reserved:
                db.run("DELETE FROM usage WHERE id=?", reserved)
        if isinstance(exc, (pipeline.IntegrityError, BadDocument, LLMError)):
            raise Flash(str(exc) + " You were not charged a download.")
        log.exception("format failed")
        raise Flash("We couldn’t format this document. You were not charged a download.", 500)
    import json
    report = {**{k: v for k, v in job["report"].items() if k == "retractions"}, **report}
    (jobs.folder(job_id) / "formatted.docx").write_bytes(output)
    db.run("UPDATE jobs SET report=?, formatted=1, owner=? WHERE id=?", json.dumps(report), f"u{user['id']}", job_id)
    return redirect(f"/jobs/{job_id}")


def require_pro(request: Request):
    user = require_user(request)
    if not is_pro(user):
        raise Flash("This is a Pro feature. See Pricing to upgrade.", 402)
    return user


def original(job_id: str) -> bytes:
    return (jobs.folder(job_id) / "original.docx").read_bytes()


@app.get("/jobs/{job_id}/compare", response_class=HTMLResponse)
def job_compare(request: Request, job_id: str):
    job = load_job(request, job_id)
    limit(request, "compare", 30, 3600)
    records = [db.get_journal(j["slug"], viewer(request)) for j in db.list_journals(viewer(request)) if j["status"] != "preset"]
    rows = pipeline.compare(original(job_id), [r for r in records if r])
    return render(request, "compare.html", job=job, rows=rows)


@app.post("/jobs/{job_id}/retractions")
def job_retractions(request: Request, job_id: str, csrf: str = Form("")):
    check_csrf(request, csrf)
    user = require_pro(request)
    job = load_job(request, job_id)
    limit(request, "retractions", 30, 3600, f"u{user['id']}")
    try:
        result = retractions.check(analyze(load(original(job_id))))
    except retractions.LookupFailed as exc:
        raise Flash(str(exc), 502)
    import json
    job["report"]["retractions"] = result
    db.run("UPDATE jobs SET report=? WHERE id=?", json.dumps(job["report"]), job_id)
    return redirect(f"/jobs/{job_id}#retractions")


@app.post("/jobs/{job_id}/dois")
def job_dois(request: Request, job_id: str, csrf: str = Form("")):
    check_csrf(request, csrf)
    user = require_pro(request)
    job = load_job(request, job_id)
    limit(request, "dois", 10, 3600, f"u{user['id']}")
    try:
        result = dois.suggest(analyze(load(original(job_id))))
    except retractions.LookupFailed as exc:
        raise Flash(str(exc), 502)
    import json
    job["report"]["dois"] = result
    db.run("UPDATE jobs SET report=? WHERE id=?", json.dumps(job["report"]), job_id)
    return redirect(f"/jobs/{job_id}#dois")


@app.get("/jobs/{job_id}/anonymize", response_class=HTMLResponse)
def anonymize_page(request: Request, job_id: str):
    require_pro(request)
    job = load_job(request, job_id)
    if job["report"].get("latex"):
        raise Flash("Anonymized copies are made from Word files.")
    return render(request, "anonymize.html", job=job, candidates=anonymize.candidates(original(job_id)), result=None)


@app.post("/jobs/{job_id}/anonymize", response_class=HTMLResponse)
async def anonymize_run(request: Request, job_id: str):
    form = await request.form()
    check_csrf(request, str(form.get("csrf", "")))
    require_pro(request)
    job = load_job(request, job_id)
    if job["report"].get("latex"):
        raise Flash("Anonymized copies are made from Word files.")
    chosen = {int(v) for v in form.getlist("remove") if str(v).isdigit()}
    try:
        output, result = anonymize.anonymize(original(job_id), chosen)
    except (anonymize.CannotAnonymize, BadDocument) as exc:
        raise Flash(str(exc))
    (jobs.folder(job_id) / "anonymized.docx").write_bytes(output)
    return render(request, "anonymize.html", job=job, candidates=[], result=result)


@app.get("/jobs/{job_id}/anonymized")
def anonymize_download(request: Request, job_id: str):
    require_pro(request)
    load_job(request, job_id)
    path = jobs.folder(job_id) / "anonymized.docx"
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, media_type=DOCX_TYPE, filename="anonymized manuscript.docx")


def package_job(request: Request, job_id: str) -> dict:
    require_pro(request)
    job = load_job(request, job_id)
    if job["report"].get("latex"):
        raise Flash("Submission packages are made from Word files.")
    return job


@app.get("/jobs/{job_id}/package", response_class=HTMLResponse)
def package_page(request: Request, job_id: str):
    return render(request, "package.html", job=package_job(request, job_id), result=None)


@app.post("/jobs/{job_id}/package", response_class=HTMLResponse)
def package_run(request: Request, job_id: str, csrf: str = Form(""), extras: str = Form(""),
                review: str = Form(""), review_file: UploadFile = File(None)):
    check_csrf(request, csrf)
    job = package_job(request, job_id)
    user = request.state.user
    if needs_verification(user):
        raise Flash("Please confirm your email first: we sent you a link. You can send another from your Account page.", 403)
    journal = db.get_journal(job["slug"], viewer(request))
    if not journal:
        raise Flash("That journal profile no longer exists.")
    limit(request, "package", 30, 3600, f"u{user['id']}")
    if review_file is not None and review_file.filename:
        blob = review_file.file.read(2_000_001)
        if len(blob) > 2_000_000:
            raise Flash("The reviewer file is too large. Paste the comments instead.", 413)
        try:
            uploaded = ("\n".join(p.text for p in load(blob).paragraphs) if review_file.filename.lower().endswith(".docx")
                        else blob.decode("utf-8-sig", errors="replace"))
        except BadDocument as exc:
            raise Flash(str(exc))
        review = f"{review}\n\n{uploaded}"
    credit = None
    if not job["formatted"]:  # one manuscript is one download, however many files come out
        maximum = quota(user)[1]
        credit = db.reserve_credit(user["id"], job_id, maximum)
        if credit is None:
            raise Flash(f"You’ve used all {maximum} formatted downloads for the last {config.PERIOD_DAYS} days.", 402)
    try:
        with DOCUMENTS:
            output, result = package.build(original(job_id), journal["profile"], pipeline.COMMON_LAYOUT if extras else None,
                                           journal["profile"]["name"], review[:200_000])
    except Exception as exc:
        if credit:
            db.run("DELETE FROM usage WHERE id=?", credit)
        if isinstance(exc, (BadDocument, pipeline.IntegrityError)):
            raise Flash(str(exc) + " You were not charged a download.")
        log.exception("package failed")
        raise Flash("We couldn’t build the files for this document. You were not charged a download.", 500)
    (jobs.folder(job_id) / "package.zip").write_bytes(output)
    # the formatted manuscript can also be downloaded from the report on its own
    with zipfile.ZipFile(io.BytesIO(output)) as archive:
        (jobs.folder(job_id) / "formatted.docx").write_bytes(archive.read("Manuscript.docx"))
    import json
    kept = {k: v for k, v in job["report"].items() if k in ("retractions", "dois")}
    db.run("UPDATE jobs SET report=?, formatted=1, owner=? WHERE id=?",
           json.dumps({**kept, **result["report"]}), f"u{user['id']}", job_id)
    return render(request, "package.html", job=job, result=result)


@app.get("/jobs/{job_id}/package.zip")
def package_download(request: Request, job_id: str):
    job = package_job(request, job_id)
    path = jobs.folder(job_id) / "package.zip"
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, media_type="application/zip", filename=f"{Path(job['filename']).stem} - submission.zip")


@app.get("/statements", response_class=HTMLResponse)
def statements(request: Request):
    return render(request, "statements.html")


@app.get("/jobs/{job_id}/download")
def job_download(request: Request, job_id: str):
    job = load_job(request, job_id)
    path = jobs.folder(job_id) / "formatted.docx"
    if not job["formatted"] or not path.exists():
        raise HTTPException(404)
    name = f"{Path(job['filename']).stem} - {job['slug']}.docx"
    return FileResponse(path, media_type=DOCX_TYPE, filename=name)


@app.post("/jobs/{job_id}/delete")
def job_delete(request: Request, job_id: str, csrf: str = Form("")):
    check_csrf(request, csrf)
    load_job(request, job_id)
    jobs.delete(job_id)
    return render(request, "message.html", heading="Deleted", message="Your manuscript and its report have been removed from our server.")


# ---------------------------------------------------------------- accounts

def signed_in(user_id: int, target: str = "/account") -> RedirectResponse:
    response = redirect(target)
    set_cookie(response, "sr_session", security.create_session(user_id), security.SESSION_DAYS * 86400)
    return response


def needs_verification(user) -> bool:
    """Only enforced when the site can actually send the email."""
    return mail.enabled() and not user["verified"]


def send_verification(user_id: int, email: str) -> None:
    if not mail.enabled():
        return
    token = secrets.token_urlsafe(32)
    db.run("INSERT INTO verifications (token,user_id,expires) VALUES (?,?,?)",
           security.token_hash(token), user_id, time.time() + 3 * 86400)
    try:
        mail.send(email, f"Confirm your {config.SITE_NAME} email",
                  f"Confirm your address to download formatted papers:\n{config.BASE_URL}/verify?token={quote(token)}\n")
    except OSError:
        log.exception("could not send verification email")


@app.get("/verify", response_class=HTMLResponse)
def verify_email(request: Request, token: str = ""):
    limit(request, "verify", 20, 3600)
    row = db.one("SELECT user_id FROM verifications WHERE token=? AND expires>?", security.token_hash(token[:100]), time.time())
    if not row:
        raise Flash("That confirmation link has expired. Log in and send a new one from your account page.")
    db.run("UPDATE users SET verified=1 WHERE id=?", row["user_id"])
    db.run("DELETE FROM verifications WHERE user_id=?", row["user_id"])
    return render(request, "message.html", heading="Email confirmed", message="Thank you. Go back to your report and create your formatted copy.")


@app.post("/verify/resend")
def verify_resend(request: Request, csrf: str = Form("")):
    check_csrf(request, csrf)
    user = require_user(request)
    limit(request, "resend", 3, 3600, f"u{user['id']}")
    send_verification(user["id"], user["email"])
    return render(request, "message.html", heading="Check your email", message="We sent a new confirmation link.")


def claim_jobs(request: Request, user_id: int) -> str:
    """Keep the report a visitor made before signing up."""
    anon = request.cookies.get("sr_anon")
    if not anon:
        return "/account"
    owner = "a" + security.token_hash(anon)
    db.run("UPDATE journals SET owner_id=? WHERE owner_id=?", user_id, anon_owner(anon))
    latest = db.one("SELECT id FROM jobs WHERE owner=? ORDER BY created DESC", owner)
    db.run("UPDATE jobs SET owner=? WHERE owner=?", f"u{user_id}", owner)
    return f"/jobs/{latest['id']}" if latest else "/account"


@app.get("/signup", response_class=HTMLResponse)
def signup_page(request: Request):
    return render(request, "auth.html", mode="signup")


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return render(request, "auth.html", mode="login")


@app.post("/signup")
def signup(request: Request, csrf: str = Form(""), email: str = Form(""), password: str = Form("")):
    check_csrf(request, csrf)
    limit(request, "signup", 5, 3600)
    email = email.strip().lower()
    error = None
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 200:
        error = "Enter a valid email address."
    elif not 10 <= len(password) <= 200:
        error = "Use a password of at least 10 characters."
    elif db.one("SELECT 1 FROM users WHERE email=?", email):
        error = "That email already has an account. Log in instead."
    if error:
        return render(request, "auth.html", 400, mode="signup", error=error, email=email)
    user_id = db.run("INSERT INTO users (email,password,created) VALUES (?,?,?)",
                     email, security.hash_password(password), time.time())
    fingerprint = security.token_hash(email)
    db.run("INSERT INTO usage (user_id,kind,created) SELECT ?,kind,created FROM former WHERE email_hash=?", user_id, fingerprint)
    db.run("DELETE FROM former WHERE email_hash=?", fingerprint)
    send_verification(user_id, email)
    return signed_in(user_id, claim_jobs(request, user_id))


@app.post("/login")
def login(request: Request, csrf: str = Form(""), email: str = Form(""), password: str = Form("")):
    check_csrf(request, csrf)
    email = email.strip().lower()[:200]
    limit(request, "login", 10, 900)
    limit(request, "login-email", 10, 900, email)
    user = db.one("SELECT * FROM users WHERE email=?", email)
    if not user or not security.verify_password(password[:200], user["password"]):
        return render(request, "auth.html", 401, mode="login", error="Email or password is incorrect.", email=email)
    return signed_in(user["id"], claim_jobs(request, user["id"]))


@app.post("/logout")
def logout(request: Request, csrf: str = Form("")):
    check_csrf(request, csrf)
    db.run("DELETE FROM sessions WHERE token=?", security.token_hash(request.cookies.get("sr_session", "")))
    response = redirect("/")
    response.delete_cookie("sr_session")
    return response


@app.get("/forgot", response_class=HTMLResponse)
def forgot_page(request: Request):
    return render(request, "forgot.html", enabled=mail.enabled())


@app.post("/forgot")
def forgot(request: Request, csrf: str = Form(""), email: str = Form("")):
    check_csrf(request, csrf)
    limit(request, "forgot", 5, 3600)
    user = db.one("SELECT id,email FROM users WHERE email=?", email.strip().lower())
    if user and mail.enabled():
        token = secrets.token_urlsafe(32)
        db.run("INSERT INTO resets (token,user_id,expires) VALUES (?,?,?)",
               security.token_hash(token), user["id"], time.time() + 3600)
        try:
            mail.send(user["email"], f"Reset your {config.SITE_NAME} password",
                      f"Choose a new password here (valid for one hour):\n{config.BASE_URL}/reset?token={quote(token)}\n")
        except OSError:
            log.exception("could not send reset email")
    return render(request, "message.html", heading="Check your email", message="If that address has an account, a reset link is on its way.")


@app.get("/reset", response_class=HTMLResponse)
def reset_page(request: Request, token: str = ""):
    return render(request, "reset.html", token=token[:100])


@app.post("/reset")
def reset(request: Request, csrf: str = Form(""), token: str = Form(""), password: str = Form("")):
    check_csrf(request, csrf)
    limit(request, "reset", 10, 3600)
    row = db.one("SELECT user_id FROM resets WHERE token=? AND expires>?", security.token_hash(token), time.time())
    if not row or not 10 <= len(password) <= 200:
        raise Flash("That link has expired, or the password is shorter than 10 characters.")
    db.run("UPDATE users SET password=?, verified=1 WHERE id=?", security.hash_password(password), row["user_id"])
    db.run("DELETE FROM resets WHERE user_id=?", row["user_id"])
    db.run("DELETE FROM sessions WHERE user_id=?", row["user_id"])
    return signed_in(row["user_id"])


@app.get("/account", response_class=HTMLResponse)
def account(request: Request, upgraded: str = ""):
    user = require_user(request)
    used, maximum = quota(user)
    mine = db.many("SELECT slug,name,shared FROM journals WHERE owner_id=? ORDER BY created DESC", user["id"])
    return render(request, "account.html", unverified=needs_verification(user), used=used, maximum=maximum, mine=mine, upgraded=upgraded)


@app.post("/account/delete")
def account_delete(request: Request, csrf: str = Form(""), password: str = Form("")):
    check_csrf(request, csrf)
    user = require_user(request)
    if not security.verify_password(password[:200], user["password"]):
        raise Flash("That password is incorrect.")
    if user["plan"] == "pro":
        raise Flash("Cancel your subscription first (Account → Manage billing).")
    for row in db.many("SELECT id FROM jobs WHERE owner=?", f"u{user['id']}"):
        jobs.delete(row["id"])
    db.run("DELETE FROM journals WHERE owner_id=? AND shared=0", user["id"])
    db.run("UPDATE journals SET owner_id=-1 WHERE owner_id=?", user["id"])
    # remember recent downloads by a fingerprint, so deleting and re-registering does not reset the free limit
    db.run("INSERT INTO former (email_hash,kind,created) SELECT ?,kind,created FROM usage WHERE user_id=? AND created>?",
           security.token_hash(user["email"]), user["id"], time.time() - config.PERIOD_DAYS * 86400)
    for table in ("sessions", "resets", "usage", "verifications", "confirmations"):
        db.run(f"DELETE FROM {table} WHERE user_id=?", user["id"])
    db.run("DELETE FROM users WHERE id=?", user["id"])
    response = render(request, "message.html", heading="Account deleted", message="Your account and private data have been removed.")
    response.delete_cookie("sr_session")
    return response


# ---------------------------------------------------------------- billing

def stripe_page(make_url, user) -> str:
    try:
        return make_url(user)
    except billing.stripe.StripeError:
        log.exception("stripe request failed")
        raise Flash("The payment service is unavailable just now. Please try again shortly.", 502)


@app.post("/billing/checkout")
def billing_checkout(request: Request, csrf: str = Form(""), period: str = Form("")):
    check_csrf(request, csrf)
    user = require_user(request)
    if not config.billing_enabled():
        raise Flash("Paid plans are not open yet.")
    if user["plan"] == "pro":
        return redirect("/account")
    # if they paid and the webhook has not arrived yet, do not sell them a second subscription
    if user["stripe_customer"] and stripe_page(lambda u: billing.subscription_status(u["stripe_customer"]), user) == "pro":
        db.run("UPDATE users SET plan='pro' WHERE id=?", user["id"])
        return redirect("/account")
    return redirect(stripe_page(lambda u: billing.checkout_url(u, period == "annual"), user))


@app.post("/billing/portal")
def billing_portal(request: Request, csrf: str = Form("")):
    check_csrf(request, csrf)
    user = require_user(request)
    if not config.billing_enabled() or not user["stripe_customer"]:
        raise Flash("There is no billing account yet.")
    return redirect(stripe_page(billing.portal_url, user))


@app.post("/stripe/webhook")
async def stripe_webhook(request: Request):
    if not config.billing_enabled():
        raise HTTPException(404)
    try:
        billing.handle_webhook(await request.body(), request.headers.get("stripe-signature", ""))
    except (ValueError, billing.stripe.SignatureVerificationError):
        return PlainTextResponse("invalid", status_code=400)
    return PlainTextResponse("ok")


# ---------------------------------------------------------------- admin

def require_admin(request: Request):
    user = require_user(request)
    if not user["is_admin"]:
        raise HTTPException(404)
    return user


@app.get("/admin", response_class=HTMLResponse)
def admin(request: Request):
    require_admin(request)
    flags = db.many("SELECT * FROM flags ORDER BY created DESC LIMIT 200")
    community = db.many("SELECT slug,name FROM journals WHERE status='community' AND shared=1 ORDER BY created DESC LIMIT 200")
    return render(request, "admin.html", flags=flags, community=community,
                  users=db.one("SELECT COUNT(*) FROM users")[0], pro=db.one("SELECT COUNT(*) FROM users WHERE plan='pro'")[0],
                  downloads=db.one("SELECT COUNT(*) FROM usage")[0], checks=db.one("SELECT SUM(uses) FROM journals")[0] or 0)


@app.post("/admin/delete-journal")
def admin_delete(request: Request, csrf: str = Form(""), slug: str = Form("")):
    check_csrf(request, csrf)
    require_admin(request)
    db.run("DELETE FROM journals WHERE slug=?", slug)
    db.run("DELETE FROM confirmations WHERE slug=?", slug)
    return redirect("/admin")
