import hashlib
import hmac
import json
import time

import pytest
from fastapi.testclient import TestClient
from app import billing, config, db
from app.main import app

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PASSWORD = "a-long-test-password"


def token(client):
    return client.cookies.get("sr_csrf")


def upload(client, sample, journal="standard-review-manuscript"):
    return client.post("/check", data={"csrf": token(client), "journal": journal},
                       files={"manuscript": ("My paper.docx", sample, DOCX)})


def signup(client, email="researcher@example.org"):
    return client.post("/signup", data={"csrf": token(client), "email": email, "password": PASSWORD})


def format_job(client, url):
    return client.post(f"{url}/format", data={"csrf": token(client), "extras": "1"})


def test_public_pages(client):
    for path in ("/", "/journals", "/journals/plos-one", "/journals?q=plos", "/pricing", "/how-it-works",
                 "/privacy", "/terms", "/signup", "/login", "/forgot", "/healthz", "/sitemap.xml", "/robots.txt"):
        assert client.get(path).status_code == 200, path
    assert client.get("/journals/nope").status_code == 404
    assert "not yet checked" in client.get("/journals/plos-one").text
    assert "default-src 'self'" in client.get("/").headers["content-security-policy"]


def test_anonymous_check_then_signup_then_download(client, sample):
    page = upload(client, sample)
    assert page.status_code == 200 and "Readiness report" in page.text and "Create free account" in page.text
    job_url = page.url.path
    page = signup(client)
    assert page.url.path == job_url and "3 formatted downloads left" in page.text
    page = format_job(client, job_url)
    assert "Your formatted copy is ready" in page.text
    download = client.get(f"{job_url}/download")
    assert download.status_code == 200 and download.content.startswith(b"PK")
    assert "My paper - standard-review-manuscript.docx" in download.headers["content-disposition"].replace("%20", " ")
    format_job(client, job_url)
    assert "2 of 3" not in client.get("/account").text and "1 of 3" in client.get("/account").text


def test_free_quota_is_enforced(client, sample):
    signup(client)
    for _ in range(3):
        assert format_job(client, upload(client, sample).url.path).status_code == 200
    blocked = format_job(client, upload(client, sample).url.path)
    assert blocked.status_code == 402 and "used all 3" in blocked.text


def test_failed_formatting_is_not_charged(client, sample, monkeypatch):
    from app.engine import pipeline
    signup(client)
    url = upload(client, sample).url.path
    monkeypatch.setattr(pipeline, "apply_layout", lambda doc, layout: (doc.add_paragraph("extra"), [])[1])
    response = format_job(client, url)
    assert "not charged" in response.text
    assert db.one("SELECT COUNT(*) FROM usage")[0] == 0


def test_other_visitors_cannot_read_a_report(client, sample):
    url = upload(client, sample).url.path
    client.cookies.clear()
    client.get("/")
    assert client.get(url).status_code == 404
    assert client.get(f"{url}/download").status_code == 404


def test_delete_removes_files(client, sample):
    url = upload(client, sample).url.path
    job_id = url.rsplit("/", 1)[1]
    client.post(f"{url}/delete", data={"csrf": token(client)})
    assert not (config.DATA_DIR / "jobs" / job_id).exists()
    assert client.get(url).status_code == 404


def test_expired_files_are_purged(client, sample):
    from app import jobs
    job_id = upload(client, sample).url.path.rsplit("/", 1)[1]
    db.run("UPDATE jobs SET created=?", time.time() - 7200)
    jobs.purge_expired()
    assert not (config.DATA_DIR / "jobs" / job_id).exists()


def test_bad_uploads_and_forged_forms(client, sample):
    assert "This is a PDF" in upload(client, b"%PDF").text
    assert client.post("/check", data={"journal": "plos-one"}).status_code == 403
    big = client.post("/check", content=b"x", headers={"content-length": str(50 * 1024 * 1024)})
    assert big.status_code == 413
    assert signup(client, "bad").status_code == 400


def test_add_journal_from_pasted_text_is_private_and_editable(client):
    assert client.get("/journals/new").url.path == "/journals/new"
    signup(client)
    text = ("Submissions must be double-spaced. The abstract should not exceed 250 words. "
            "Include continuous line numbers in every manuscript you send. ") * 3
    page = client.post("/journals/new", data={"csrf": token(client), "name": "Journal of Tests", "text": text})
    assert page.url.path == "/journals/journal-of-tests" and "double" in page.text.lower()
    saved = client.post("/journals/journal-of-tests/edit", data={"csrf": token(client), "abstract_words": "300", "line_spacing": "2"})
    assert "300" in saved.text
    profile = db.one("SELECT profile FROM journals WHERE slug='journal-of-tests'")["profile"]
    assert "abstract_words" not in json.loads(profile)["evidence"]
    assert client.get("/journals/plos-one/edit").status_code == 404
    client.cookies.clear()
    client.get("/")
    assert client.get("/journals/journal-of-tests").status_code == 404
    assert "journal-of-tests" not in client.get("/sitemap.xml").text


def test_login_logout_and_account_deletion(client):
    signup(client)
    client.post("/logout", data={"csrf": token(client)})
    assert client.get("/account").url.path == "/login"
    bad = client.post("/login", data={"csrf": token(client), "email": "researcher@example.org", "password": "wrong"})
    assert bad.status_code == 401
    client.post("/login", data={"csrf": token(client), "email": "Researcher@Example.org", "password": PASSWORD})
    client.post("/account/delete", data={"csrf": token(client), "password": PASSWORD})
    assert db.one("SELECT COUNT(*) FROM users")[0] == 0


def test_stripe_webhook_upgrades_only_when_signed(client, monkeypatch):
    monkeypatch.setattr(config, "STRIPE_SECRET_KEY", "sk_test_x")
    monkeypatch.setattr(config, "STRIPE_PRICE_ID", "price_x")
    monkeypatch.setattr(config, "STRIPE_WEBHOOK_SECRET", "whsec_test")
    monkeypatch.setattr(billing, "subscription_status", lambda customer: "pro")
    signup(client)
    user_id = db.one("SELECT id FROM users")["id"]
    payload = json.dumps({"id": "evt_1", "object": "event", "type": "checkout.session.completed",
                          "data": {"object": {"client_reference_id": str(user_id), "customer": "cus_1"}}})
    stamp = int(time.time())
    signature = hmac.new(b"whsec_test", f"{stamp}.{payload}".encode(), hashlib.sha256).hexdigest()
    forged = client.post("/stripe/webhook", content=payload, headers={"stripe-signature": f"t={stamp},v1=bad"})
    assert forged.status_code == 400 and db.one("SELECT plan FROM users")["plan"] == "free"
    good = client.post("/stripe/webhook", content=payload, headers={"stripe-signature": f"t={stamp},v1={signature}"})
    assert good.status_code == 200 and db.one("SELECT plan FROM users")["plan"] == "pro"


def test_admin_pages_need_the_admin_flag(client):
    assert client.get("/admin").url.path == "/login"
    signup(client)
    assert client.get("/admin").status_code == 404
    db.run("UPDATE users SET is_admin=1")
    assert client.get("/admin").status_code == 200


def test_shared_journal_must_be_named_on_its_page(client, monkeypatch):
    from app import main
    signup(client)
    page = "Journal of Real Things. The abstract should not exceed 250 words and be double-spaced. " * 5
    monkeypatch.setattr(main, "fetch_text", lambda url: page)
    for name, url in (("Journal of Real Things", "https://a.example/g"), ("Famous Other Journal", "https://b.example/g")):
        client.post("/journals/new", data={"csrf": token(client), "name": name, "url": url})
    shared = {r["name"]: r["shared"] for r in db.many("SELECT name,shared FROM journals WHERE status='community'")}
    assert shared == {"Journal of Real Things": 1, "Famous Other Journal": 0}


def test_email_must_be_confirmed_when_mail_is_set_up(client, sample, monkeypatch):
    from app import mail
    sent = []
    monkeypatch.setattr(mail, "enabled", lambda: True)
    monkeypatch.setattr(mail, "send", lambda to, subject, body: sent.append(body))
    url = upload(client, sample).url.path
    signup(client)
    assert "confirm your email" in format_job(client, url).text.lower()
    link = sent[0].split(config.BASE_URL)[1].strip()
    assert "Email confirmed" in client.get(link).text
    assert "Your formatted copy is ready" in format_job(client, url).text
    assert client.get(link).status_code == 400  # single use


def test_rule_confirmations_count_once_and_reset_on_edit(client):
    signup(client)
    for _ in range(2):
        client.post("/journals/plos-one/confirm", data={"csrf": token(client)})
    assert "1 researcher reported" in client.get("/journals/plos-one").text
    db.run("UPDATE users SET is_admin=1")
    client.post("/journals/plos-one/edit", data={"csrf": token(client), "abstract_words": "250"})
    assert "reported checking" not in client.get("/journals/plos-one").text


def test_yearly_checkout_uses_the_yearly_price(client, monkeypatch):
    seen = []
    for name, value in (("STRIPE_SECRET_KEY", "sk"), ("STRIPE_WEBHOOK_SECRET", "wh"), ("STRIPE_PRICE_ID", "month"), ("STRIPE_PRICE_ID_ANNUAL", "year")):
        monkeypatch.setattr(config, name, value)
    monkeypatch.setattr(billing.stripe.checkout.Session, "create",
                        lambda **kw: seen.append(kw["line_items"][0]["price"]) or type("S", (), {"url": "https://checkout.stripe.com/x"})())
    signup(client)
    assert "Subscribe yearly, $84" in client.get("/pricing").text
    for period in ("", "annual"):
        client.post("/billing/checkout", data={"csrf": token(client), "period": period}, follow_redirects=False)
    assert seen == ["month", "year"]


def test_an_older_database_is_upgraded_in_place(client):
    import sqlite3
    path = config.DATA_DIR / "app.db"
    with sqlite3.connect(path) as con:
        con.execute("ALTER TABLE users DROP COLUMN verified")
        con.execute("ALTER TABLE usage DROP COLUMN kind")
    db.init()
    db.init()  # running again is harmless
    signup(client)
    assert client.get("/account").status_code == 200


def test_uploads_stop_before_the_disk_fills(client, sample, monkeypatch):
    monkeypatch.setattr(config, "MIN_FREE_BYTES", 10**18)
    assert upload(client, sample).status_code == 503


def test_deleting_and_re_registering_does_not_reset_the_limit(client, sample):
    signup(client)
    url = upload(client, sample).url.path
    assert "Your formatted copy is ready" in format_job(client, url).text
    client.post("/account/delete", data={"csrf": token(client), "password": PASSWORD})
    assert db.one("SELECT COUNT(*) FROM users")[0] == 0
    signup(client)
    assert db.usage_since(db.one("SELECT id FROM users")[0]) == 1
    assert db.one("SELECT COUNT(*) FROM former")[0] == 0


def test_no_second_subscription_while_a_webhook_is_late(client, monkeypatch):
    for name in ("STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET", "STRIPE_PRICE_ID"):
        monkeypatch.setattr(config, name, "x")
    monkeypatch.setattr(billing, "subscription_status", lambda customer: "pro")
    monkeypatch.setattr(billing, "checkout_url", lambda *a: pytest.fail("charged twice"))
    signup(client)
    db.run("UPDATE users SET stripe_customer='cus_1'")
    client.post("/billing/checkout", data={"csrf": token(client)}, follow_redirects=False)
    assert db.one("SELECT plan FROM users")[0] == "pro"


def test_preview_link_hides_the_site(client, monkeypatch):
    monkeypatch.setattr(config, "PREVIEW_KEY", "long-random-preview-key")
    for path in ("/", "/pricing", "/static/style.css", "/robots.txt", "/?key=wrong", "/?key=%C3%A9"):
        assert client.get(path).status_code == 404, path
    assert client.get("/healthz").status_code == 200
    opened = client.get("/?key=long-random-preview-key", follow_redirects=False)
    assert opened.status_code == 303 and opened.headers["location"] == "/"
    page = client.get("/")
    assert page.status_code == 200 and "noindex" in page.headers["x-robots-tag"]


GUIDE = "Manuscripts must be double-spaced. The abstract should not exceed 250 words. Include continuous line numbers. " * 4


def check_with_new_journal(client, sample, **extra):
    fields = {"csrf": token(client), "source": "new", "new_name": "Journal of Visitors", "new_text": GUIDE, **extra}
    return client.post("/check", data=fields, files={"manuscript": ("p.docx", sample)})


def test_visitor_adds_a_journal_while_checking_and_keeps_it(client, sample):
    page = check_with_new_journal(client, sample)
    assert "Readiness report" in page.text and "Journal of Visitors" in page.text
    assert "Journal of Visitors" in client.get("/journals").text
    stranger = TestClient(app)
    assert "Journal of Visitors" not in stranger.get("/journals").text
    assert stranger.get("/journals/journal-of-visitors").status_code == 404
    signup(client)
    assert db.one("SELECT owner_id FROM journals WHERE slug='journal-of-visitors'")[0] == db.one("SELECT id FROM users")[0]
    assert "Your formatted copy is ready" in format_job(client, page.url.path).text


def test_visitor_additions_are_limited_and_expire(client, sample):
    from app import jobs
    assert check_with_new_journal(client, sample, new_name="J0", new_text="too short").status_code == 400
    assert check_with_new_journal(client, sample, new_name="J1").status_code == 200  # the failed try was not counted
    page = check_with_new_journal(client, sample, new_name="J2")
    assert page.status_code == 429 and "one journal a day" in page.text
    db.run("UPDATE journals SET created=0 WHERE name LIKE 'J_'")
    jobs.purge_expired()
    assert db.one("SELECT COUNT(*) FROM journals WHERE owner_id<-1")[0] == 0


def test_missing_file_does_not_use_up_an_addition(client):
    page = client.post("/check", data={"csrf": token(client), "source": "new", "new_name": "X", "new_text": GUIDE})
    assert page.status_code == 400
    assert db.one("SELECT COUNT(*) FROM journals WHERE name='X'")[0] == 0


def test_visitor_can_add_from_the_library_page_and_see_it(client):
    page = client.post("/journals/new", data={"csrf": token(client), "name": "Journal of Library", "text": GUIDE})
    assert page.status_code == 200 and "Journal of Library formatting requirements" in page.text


def test_visitor_tries_are_capped_and_accounts_are_not_held_to_one(client, sample):
    for _ in range(3):
        assert check_with_new_journal(client, sample, new_text="too short").status_code == 400
    assert check_with_new_journal(client, sample).status_code == 429
    signup(client)
    for name in ("Journal A", "Journal B"):
        assert check_with_new_journal(client, sample, new_name=name).status_code == 200
