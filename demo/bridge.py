"""Runs the real web app inside one Python interpreter with no server.

The static demo loads this in the browser (Pyodide). Each click or form post
becomes an in-process request to the same FastAPI app that production runs.
It also runs under ordinary Python, which is how it is tested.
"""
import asyncio
import hashlib
import json
import os
import sys
import time
import types

os.environ.setdefault("DATA_DIR", "/tmp/submitready-demo")
os.environ["SITE_NAME"] = "SubmitReady"
IN_BROWSER = sys.platform == "emscripten"

if IN_BROWSER:
    import anyio.to_thread

    async def _inline(func, *args, **_kwargs):  # browsers have no threads
        return func(*args)

    anyio.to_thread.run_sync = _inline
    if not hasattr(hashlib, "scrypt"):  # demo accounts only, never production
        hashlib.scrypt = lambda password, *, salt, n, r, p, dklen=64: hashlib.sha512(salt + password).digest()[:dklen]
    for name in ("stripe", "anthropic"):  # paid services are switched off in the demo
        sys.modules.setdefault(name, types.ModuleType(name))

from app import db, main, security  # noqa: E402
from app.engine import dois, fetch, retractions  # noqa: E402

cookies: dict[str, str] = {}


def _no_fetch(url):
    raise fetch.FetchError("The demo cannot load other websites. Copy the guidelines text and paste it below.")


def _browser_records(dois):
    """Crossref allows browser requests, so the retraction check is live in the demo."""
    from urllib.parse import quote

    from js import XMLHttpRequest
    records = {}
    for start in range(0, len(dois), retractions.BATCH):
        chunk = dois[start:start + retractions.BATCH]
        request = XMLHttpRequest.new()
        request.open("GET", f"{retractions.API}?rows={len(chunk)}&filter=" + quote(",".join(f"doi:{d}" for d in chunk)), False)
        try:
            request.send()
            for item in json.loads(request.responseText)["message"]["items"]:
                records[item["DOI"].lower()] = item
        except Exception as exc:
            raise retractions.LookupFailed("Crossref could not be reached from your browser.") from exc
    return records


def _browser_search(entry):
    from urllib.parse import quote

    from js import XMLHttpRequest
    request = XMLHttpRequest.new()
    request.open("GET", f"{retractions.API}?rows=3&select=DOI,title,issued&query.bibliographic={quote(entry[:500])}", False)
    try:
        request.send()
        items = json.loads(request.responseText)["message"]["items"]
    except Exception as exc:
        raise retractions.LookupFailed("Crossref could not be reached from your browser.") from exc
    return next((i for i in items if dois.matches(entry, i)), None)


def start():
    if IN_BROWSER:
        main.fetch_text = _no_fetch
        retractions.fetch_records = _browser_records
        dois.search_crossref = _browser_search
    db.init()


async def handle_async(method: str, url: str, body: bytes = b"", content_type: str = "") -> tuple[int, dict, bytes]:
    body = bytes(body)  # the browser hands over a memoryview, which the form parser cannot search
    path, _, query = url.partition("#")[0].partition("?")
    headers = [(b"host", b"demo.local"), (b"content-length", str(len(body)).encode())]
    if content_type:
        headers.append((b"content-type", content_type.encode()))
    if cookies:
        headers.append((b"cookie", "; ".join(f"{k}={v}" for k, v in cookies.items()).encode()))
    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"}, "http_version": "1.1", "method": method, "scheme": "https",
             "path": path, "raw_path": path.encode(), "query_string": query.encode(), "headers": headers,
             "client": ("127.0.0.1", 1), "server": ("demo.local", 443), "root_path": ""}
    sent = False
    status, out_headers, chunks = 500, {}, []

    async def receive():
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]
            for key, value in message["headers"]:
                key, value = key.decode().lower(), value.decode("latin-1")
                if key == "set-cookie":
                    name, _, rest = value.partition("=")
                    content = rest.split(";")[0].strip('"')
                    if content:
                        cookies[name] = content
                    else:
                        cookies.pop(name, None)
                else:
                    out_headers[key] = value
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    security.limiter.hits.clear()  # one visitor, their own computer
    await main.app(scope, receive, send)
    return status, out_headers, b"".join(chunks)


def handle(*args):
    """Synchronous form for tests; the browser awaits handle_async."""
    return asyncio.run(handle_async(*args))


def demo_account(role: str) -> None:
    """Skip sign-up and payment so every feature can be tried."""
    email = "demo@example.org"
    user = db.one("SELECT id FROM users WHERE email=?", email)
    user_id = user["id"] if user else db.run("INSERT INTO users (email,password,created) VALUES (?,?,?)",
                                              email, security.hash_password("demo-password"), time.time())
    db.run("UPDATE users SET plan=?, is_admin=? WHERE id=?",
           "pro" if role in ("pro", "admin") else "free", int(role == "admin"), user_id)
    if cookies.get("sr_anon"):
        db.run("UPDATE jobs SET owner=? WHERE owner=?", f"u{user_id}", "a" + security.token_hash(cookies["sr_anon"]))
    cookies["sr_session"] = security.create_session(user_id)


def sample_paper() -> bytes:
    from scripts.make_sample import build
    return build()
