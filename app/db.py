"""SQLite storage. One file, no separate database server to run."""
from __future__ import annotations

import json
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from . import config
from .engine.profile import sanitize

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, password TEXT NOT NULL,
  plan TEXT NOT NULL DEFAULT 'free', is_admin INTEGER NOT NULL DEFAULT 0, verified INTEGER NOT NULL DEFAULT 0, stripe_customer TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS resets (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS verifications (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS confirmations (slug TEXT NOT NULL, user_id INTEGER NOT NULL, created REAL NOT NULL, PRIMARY KEY (slug, user_id));
CREATE TABLE IF NOT EXISTS usage (id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, job_id TEXT,
  kind TEXT NOT NULL DEFAULT 'format', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS former (email_hash TEXT NOT NULL, kind TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS journals (
  slug TEXT PRIMARY KEY, name TEXT NOT NULL, profile TEXT NOT NULL, status TEXT NOT NULL,
  owner_id INTEGER, shared INTEGER NOT NULL, uses INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS flags (id INTEGER PRIMARY KEY, slug TEXT NOT NULL, message TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, slug TEXT NOT NULL, filename TEXT NOT NULL,
  report TEXT NOT NULL, formatted INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL);
"""
# columns added after the first release: (table, column, definition)
MIGRATIONS = (("users", "is_admin", "INTEGER NOT NULL DEFAULT 0"), ("users", "verified", "INTEGER NOT NULL DEFAULT 0"),
              ("usage", "kind", "TEXT NOT NULL DEFAULT 'format'"))
SEED_PATH = Path(__file__).parent / "journals_seed.json"


@contextmanager
def connect():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DATA_DIR / "app.db", timeout=15, isolation_level=None)
    con.row_factory = sqlite3.Row
    try:
        yield con
    finally:
        con.close()


def one(sql: str, *args):
    with connect() as con:
        return con.execute(sql, args).fetchone()


def many(sql: str, *args):
    with connect() as con:
        return con.execute(sql, args).fetchall()


def run(sql: str, *args) -> int:
    with connect() as con:
        return con.execute(sql, args).lastrowid


def init() -> None:
    with connect() as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
        for table, column, definition in MIGRATIONS:  # upgrades a database made by an older version
            if column not in {row["name"] for row in con.execute(f"PRAGMA table_info({table})")}:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    for seed in json.loads(SEED_PATH.read_text()):
        profile = sanitize(seed)
        # seeds are refreshed on each deploy unless an admin has since verified them
        run("""INSERT INTO journals (slug,name,profile,status,owner_id,shared,created) VALUES (?,?,?,?,NULL,1,?)
               ON CONFLICT(slug) DO UPDATE SET name=excluded.name, profile=excluded.profile, status=excluded.status
               WHERE journals.status != 'verified' AND journals.owner_id IS NULL""",
            seed["slug"], profile["name"], json.dumps(profile), seed["status"], time.time())


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60] or "journal"


def add_journal(profile: dict, owner_id: int, shared: bool) -> str:
    base = slugify(profile["name"])
    slug = base
    while one("SELECT 1 FROM journals WHERE slug=?", slug) or slug == "new":
        slug = f"{base}-{secrets.token_hex(2)}"
    run("INSERT INTO journals (slug,name,profile,status,owner_id,shared,created) VALUES (?,?,?,?,?,?,?)",
        slug, profile["name"], json.dumps(profile), "community", owner_id, int(shared), time.time())
    return slug


def get_journal(slug: str, user_id: int | None = None) -> dict | None:
    row = one("SELECT * FROM journals WHERE slug=? AND (shared=1 OR owner_id=?)", slug, user_id)
    return {**dict(row), "profile": json.loads(row["profile"])} if row else None


def list_journals(user_id: int | None = None, query: str = "") -> list:
    like = "%" + query.replace("%", "").replace("_", "") + "%"
    return many("""SELECT slug,name,status,uses,shared,owner_id, json_extract(profile,'$.publisher') AS publisher,
                   json_extract(profile,'$.source_url') AS source_url
                   FROM journals WHERE (shared=1 OR owner_id=?) AND name LIKE ?
                   ORDER BY status='preset' DESC, name COLLATE NOCASE LIMIT 500""", user_id, like)


def usage_since(user_id: int, kind: str = "format") -> int:
    return one("SELECT COUNT(*) FROM usage WHERE user_id=? AND kind=? AND created>?",
               user_id, kind, time.time() - config.PERIOD_DAYS * 86400)[0]


def reserve_credit(user_id: int, job_id: str, limit: int, kind: str = "format") -> int | None:
    """Atomically take one credit; returns its id, or None if the quota is used up."""
    with connect() as con:
        con.execute("BEGIN IMMEDIATE")
        charged = con.execute("SELECT id FROM usage WHERE job_id=? AND kind=?", (job_id, kind)).fetchone()
        if charged:
            con.execute("ROLLBACK")
            return 0
        used = con.execute("SELECT COUNT(*) FROM usage WHERE user_id=? AND kind=? AND created>?",
                           (user_id, kind, time.time() - config.PERIOD_DAYS * 86400)).fetchone()[0]
        if used >= limit:
            con.execute("ROLLBACK")
            return None
        row = con.execute("INSERT INTO usage (user_id,job_id,kind,created) VALUES (?,?,?,?)",
                          (user_id, job_id, kind, time.time())).lastrowid
        con.execute("COMMIT")
        return row


def backup(keep: int = 7) -> None:
    """One database snapshot a day, so a bad write is recoverable without anyone on call."""
    folder = config.DATA_DIR / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"app-{time.strftime('%Y%m%d', time.gmtime())}.db"
    if target.exists():
        return
    partial = target.with_suffix(".partial")
    with connect() as con:
        copy = sqlite3.connect(partial)
        try:
            con.backup(copy)
        finally:
            copy.close()
    partial.replace(target)
    for old in sorted(folder.glob("app-*.db"))[:-keep]:
        old.unlink()
