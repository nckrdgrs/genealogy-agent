"""Passwords and sessions."""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets as tokens
import time
from collections import deque
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Request, Response

from .db import Database, now

SESSION_DAYS = 30

log = logging.getLogger(__name__)


def hash_password(password: str) -> str:
    salt = tokens.token_bytes(16)
    return salt.hex() + ":" + hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=2**26).hex()


def check_password(password: str, stored: str) -> bool:
    salt, digest = stored.split(":")
    found = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=1, maxmem=2**26)
    return hmac.compare_digest(found.hex(), digest)


class SignIn:
    """Who is signed in, and the check on passwords."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.failures: deque[float] = deque(maxlen=10)

    def signed_in(self, request: Request) -> bool:
        token = request.cookies.get("session", "")
        if not token:
            return False
        digest = hashlib.sha256(token.encode()).hexdigest()
        return self.db.value("SELECT 1 FROM session WHERE token_hash = ? AND expires_at > ?", digest, now()) is not None

    def login(self, request: Request) -> None:
        if not self.signed_in(request):
            raise HTTPException(401, "Sign in first.")

    def new_session(self, response: Response, request: Request) -> None:
        token = tokens.token_urlsafe(32)
        expires = (datetime.now(UTC) + timedelta(days=SESSION_DAYS)).isoformat(timespec="seconds")
        with self.db.tx() as conn:
            conn.execute("DELETE FROM session WHERE expires_at < ?", (now(),))
            conn.execute("INSERT INTO session VALUES (?, ?)", (hashlib.sha256(token.encode()).hexdigest(), expires))
        log.info("Signed in from %s", request.client.host if request.client else "an unknown address")
        response.set_cookie("session", token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https")

    def require_password(self, password: str, status: int, wrong: str) -> None:
        """Refuse a wrong password, and everything for a while after too many of them."""
        if len(self.failures) == self.failures.maxlen and time.monotonic() - self.failures[0] < 300:
            log.warning("Too many wrong passwords, so none is looked at for five minutes")
            raise HTTPException(429, "Too many attempts. Wait five minutes.")
        stored = self.db.get("password")
        if not stored or not check_password(password, stored):
            self.failures.append(time.monotonic())
            log.warning("A wrong password was entered")
            raise HTTPException(status, wrong)
        self.failures.clear()
