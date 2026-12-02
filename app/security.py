"""Logins, sessions and role checks."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from datetime import timedelta

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import clock
from .errors import BusinessError
from .models import LoginSession, User

COOKIE = "farmco_session"
SESSION_HOURS = int(os.getenv("FARMCO_SESSION_HOURS", "12"))
MAX_FAILS, LOCK_SECONDS = 5, 300
_fails: dict[str, tuple[int, float]] = {}


def hash_pin(pin: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(pin.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_pin(pin: str, stored: str) -> bool:
    try:
        _, salt, digest = stored.split("$")
        check = hashlib.scrypt(pin.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1)
        return hmac.compare_digest(check.hex(), digest)
    except ValueError:
        return False


def check_pin_rules(pin: str) -> None:
    if len(pin) < 4 or len(pin) > 40:
        raise BusinessError("A PIN must be 4 to 40 characters.")


def _locked(username: str) -> bool:
    count, until = _fails.get(username, (0, 0.0))
    return count >= MAX_FAILS and time.time() < until


def authenticate(db: Session, username: str, pin: str) -> User:
    username = username.strip().lower()
    if _locked(username):
        raise BusinessError("Too many wrong attempts. Wait 5 minutes, or ask the owner to reset your PIN.", 429)
    user = db.scalar(select(User).where(User.username == username))
    ok = bool(user and user.active and verify_pin(pin, user.pin_hash))
    if not ok:
        count, _ = _fails.get(username, (0, 0.0))
        _fails[username] = (count + 1, time.time() + LOCK_SECONDS)
        raise BusinessError("Wrong username or PIN.", 401)
    _fails.pop(username, None)
    return user


def clear_lock(username: str) -> None:
    _fails.pop(username.strip().lower(), None)


def create_session(db: Session, user: User) -> str:
    token = secrets.token_urlsafe(32)
    now = clock.utcnow()
    db.add(
        LoginSession(
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            user_id=user.id,
            created_at=now,
            expires_at=now + timedelta(hours=SESSION_HOURS),
        )
    )
    db.commit()
    return token


def end_session(db: Session, token: str | None) -> None:
    if not token:
        return
    row = db.scalar(select(LoginSession).where(LoginSession.token_hash == hashlib.sha256(token.encode()).hexdigest()))
    if row:
        db.delete(row)
        db.commit()


def get_db(request: Request):
    db = request.app.state.SessionLocal()
    try:
        yield db
    finally:
        db.close()


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = request.cookies.get(COOKIE)
    if not token:
        raise BusinessError("Please sign in.", 401)
    row = db.scalar(select(LoginSession).where(LoginSession.token_hash == hashlib.sha256(token.encode()).hexdigest()))
    if not row or row.expires_at < clock.utcnow():
        raise BusinessError("Your session has ended. Please sign in again.", 401)
    user = db.get(User, row.user_id)
    if not user or not user.active:
        raise BusinessError("This account is switched off.", 401)
    return user


def require(*roles: str):
    def dep(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise BusinessError("You do not have permission to do this.", 403)
        return user

    return dep


require_manager = require("manager", "owner")
require_owner = require("owner")


def is_manager(user: User) -> bool:
    return user.role in ("manager", "owner")
