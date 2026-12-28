"""Passwords, sessions, CSRF and rate limits."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque

from . import db

SESSION_DAYS = 30


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"{salt.hex()}${key.hex()}"


def verify_password(password: str, stored: str) -> bool:
    salt, key = stored.split("$")
    found = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
    return hmac.compare_digest(found.hex(), key)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    db.run("INSERT INTO sessions (token,user_id,expires) VALUES (?,?,?)",
           token_hash(token), user_id, time.time() + SESSION_DAYS * 86400)
    return token


def session_user(token: str | None):
    if not token:
        return None
    return db.one("""SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id
                     WHERE s.token=? AND s.expires>?""", token_hash(token), time.time())


class RateLimiter:
    def __init__(self) -> None:
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, key: str, limit: int, window: int) -> bool:
        now = time.time()
        with self.lock:
            if len(self.hits) > 20_000:
                self.hits.clear()
            queue = self.hits[key]
            while queue and queue[0] <= now - window:
                queue.popleft()
            if len(queue) >= limit:
                return False
            queue.append(now)
            return True

    def release(self, key: str) -> None:
        """Give back the most recent hit, for work that did not happen."""
        with self.lock:
            if self.hits.get(key):
                self.hits[key].pop()


limiter = RateLimiter()
