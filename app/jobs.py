"""Short-lived storage for uploaded and formatted manuscripts."""
from __future__ import annotations

import json
import secrets
import shutil
import time

from . import config, db


def folder(job_id: str):
    return config.DATA_DIR / "jobs" / job_id


def create(owner: str, slug: str, filename: str, data: bytes, report: dict) -> str:
    job_id = secrets.token_urlsafe(16)
    path = folder(job_id)
    path.mkdir(parents=True)
    (path / "original.docx").write_bytes(data)
    db.run("INSERT INTO jobs (id,owner,slug,filename,report,created) VALUES (?,?,?,?,?,?)",
           job_id, owner, slug, filename[:150], json.dumps(report), time.time())
    return job_id


def get(job_id: str, owners: list[str]) -> dict | None:
    row = db.one("SELECT * FROM jobs WHERE id=?", job_id)
    if not row or row["owner"] not in owners or row["created"] < time.time() - config.FILE_TTL_SECONDS:
        return None
    return {**dict(row), "report": json.loads(row["report"])}


def delete(job_id: str) -> None:
    shutil.rmtree(folder(job_id), ignore_errors=True)
    db.run("DELETE FROM jobs WHERE id=?", job_id)


def purge_expired() -> None:
    for row in db.many("SELECT id FROM jobs WHERE created<?", time.time() - config.FILE_TTL_SECONDS):
        delete(row["id"])
    db.run("DELETE FROM sessions WHERE expires<?", time.time())
    db.run("DELETE FROM resets WHERE expires<?", time.time())
    db.run("DELETE FROM verifications WHERE expires<?", time.time())
    # private journals added without an account go when the visitor's cookie does
    db.run("DELETE FROM journals WHERE owner_id<-1 AND shared=0 AND created<?", time.time() - 86400)
    db.run("DELETE FROM former WHERE created<?", time.time() - config.PERIOD_DAYS * 86400)
