"""Logins, sessions and role checks."""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import timedelta

from fastapi import Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import clock
from .errors import BusinessError
from .models import LoginSession, SecurityEvent, User

COOKIE = "farmco_session"
SESSION_HOURS = int(os.getenv("FARMCO_SESSION_HOURS", "12"))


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


STRICT = True            # tests switch this off so they can use short PINs
MIN_LENGTH = {"cashier": 6, "manager": 8, "owner": 10}
COMMON = {"1234", "0000", "1111", "2222", "3333", "4444", "5555", "6666", "7777", "8888", "9999", "123456", "654321", "111111", "000000", "12345678", "123456789",
          "1234567890", "password", "passw0rd", "qwerty", "qwertyuiop", "admin", "farmco", "farmco123", "letmein", "welcome", "abcd1234", "iloveyou", "0123456789"}
MAX_FAILS, WINDOW_MIN, IP_MAX_FAILS = 5, 15, 25
IDLE_MINUTES = int(os.getenv("FARMCO_IDLE_MINUTES", "60"))          # managers and owners are signed out after this long without use
IDLE_ROLES = ("manager", "owner")
FREE_WHEN_MUST_CHANGE = ("/api/auth/me", "/api/auth/logout", "/api/auth/change-pin", "/api/auth/status")
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"                    # no 0/O, 1/I/L: easy to read out loud


def _sequential(secret: str) -> bool:
    if len(secret) >= 4 and secret.isdigit():
        steps = {(int(b) - int(a)) % 10 for a, b in zip(secret, secret[1:])}
        if steps in ({1}, {9}):
            return True
    half = len(secret) // 2
    return len(secret) >= 4 and (secret == secret[:2] * (len(secret) // 2) or (half and secret == secret[:half] * 2))


def check_credential(secret: str, role: str = "cashier", username: str = "", full_name: str = "") -> None:
    """The rules for a PIN or password chosen by a person. Longer for people who can see money and change prices."""
    if len(secret) > 64:
        raise BusinessError("A PIN or password can be at most 64 characters.")
    if not STRICT:
        if len(secret) < 4:
            raise BusinessError("A PIN must be at least 4 characters.")
        return
    need = MIN_LENGTH.get(role, 6)
    if len(secret) < need:
        raise BusinessError(f"A {role}'s PIN or password must be at least {need} characters.")
    low = secret.lower()
    stem = low.rstrip("0123456789!@#$._-")
    if low in COMMON or stem in COMMON or len(set(secret)) == 1 or _sequential(secret):
        raise BusinessError("That is too easy to guess (like 1234, 111111 or password). Choose something others cannot guess.")
    if username and len(username) >= 3 and username.lower() in low:
        raise BusinessError("Your PIN or password cannot contain your username.")
    if role in ("manager", "owner") and len(set(secret)) < 4:
        raise BusinessError("Use at least four different characters.")


def check_pin_rules(pin: str) -> None:           # kept for older callers
    check_credential(pin)


def temporary_pin() -> str:
    """A one-time code for a new account or a reset. The person must replace it at their first sign-in."""
    raw = "".join(secrets.choice(_ALPHABET) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


def client_ip(request: Request) -> str:
    return (request.client.host if request.client else "") or ""


def log_event(db: Session, kind: str, username: str = "", ip: str = "", actor_id: int | None = None, detail: str = "") -> None:
    db.add(SecurityEvent(at=clock.utcnow(), kind=kind, username=username[:40], ip=ip[:64], actor_id=actor_id, detail=detail[:200]))
    db.flush()


def _throttle(db: Session, username: str, ip: str) -> None:
    """Wrong attempts slow people down for longer and longer, per username and address, so one stranger cannot lock the owner out of their own phone."""
    now = clock.utcnow()
    since = now - timedelta(minutes=WINDOW_MIN)
    last_ok = db.scalar(select(func.max(SecurityEvent.at)).where(SecurityEvent.kind == "login_ok", SecurityEvent.username == username, SecurityEvent.ip == ip))
    if last_ok and last_ok > since:
        since = last_ok
    fails = db.scalars(select(SecurityEvent.at).where(SecurityEvent.kind == "login_fail", SecurityEvent.username == username, SecurityEvent.ip == ip, SecurityEvent.at > since).order_by(SecurityEvent.at.desc())).all()
    if len(fails) >= MAX_FAILS:
        wait = min(900, 60 * 2 ** (len(fails) - MAX_FAILS))
        left = int((fails[0] + timedelta(seconds=wait) - now).total_seconds())
        if left > 0:
            raise BusinessError(f"Too many wrong attempts. Try again in {max(1, round(left / 60))} minute(s), or ask the owner to reset your PIN.", 429)
    ip_fails = db.scalar(select(func.count(SecurityEvent.id)).where(SecurityEvent.kind == "login_fail", SecurityEvent.ip == ip, SecurityEvent.at > now - timedelta(minutes=WINDOW_MIN)))
    if ip and ip_fails >= IP_MAX_FAILS:
        raise BusinessError("Too many wrong attempts from this device. Wait a few minutes.", 429)


_DUMMY = None


def authenticate(db: Session, username: str, pin: str, ip: str = "") -> User:
    global _DUMMY
    username = username.strip().lower()[:40]
    _throttle(db, username, ip)
    user = db.scalar(select(User).where(User.username == username))
    if user is None:
        _DUMMY = _DUMMY or hash_pin("not a real account")
        verify_pin(pin, _DUMMY)                     # take the same time whether or not the username exists
    ok = bool(user and user.active and verify_pin(pin, user.pin_hash))
    if not ok:
        log_event(db, "login_fail", username, ip, detail="wrong username or PIN" if not (user and not user.active) else "account switched off")
        db.commit()
        raise BusinessError("Wrong username or PIN.", 401)
    log_event(db, "login_ok", username, ip, actor_id=user.id)
    return user


def clear_lock(db: Session, username: str) -> None:
    """The owner resetting a PIN also lets the person try again straight away."""
    for e in db.scalars(select(SecurityEvent).where(SecurityEvent.kind == "login_fail", SecurityEvent.username == username.strip().lower())):
        e.kind = "login_fail_cleared"


def revoke_sessions(db: Session, user_id: int, keep_token: str | None = None) -> None:
    keep = hashlib.sha256(keep_token.encode()).hexdigest() if keep_token else None
    for row in db.scalars(select(LoginSession).where(LoginSession.user_id == user_id)):
        if row.token_hash != keep:
            db.delete(row)


def create_session(db: Session, user: User) -> str:
    token = secrets.token_urlsafe(32)
    now = clock.utcnow()
    db.add(
        LoginSession(
            token_hash=hashlib.sha256(token.encode()).hexdigest(),
            user_id=user.id,
            created_at=now,
            expires_at=now + timedelta(hours=SESSION_HOURS),
            last_seen_at=now,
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
    now = clock.utcnow()
    if not row or row.expires_at < now:
        raise BusinessError("Your session has ended. Please sign in again.", 401)
    user = db.get(User, row.user_id)
    if not user or not user.active:
        raise BusinessError("This account is switched off.", 401)
    seen = row.last_seen_at or row.created_at
    if user.role in IDLE_ROLES and now - seen > timedelta(minutes=IDLE_MINUTES):
        db.delete(row)
        db.commit()
        raise BusinessError("You were signed out because you were away for a while. Please sign in again.", 401)
    if now - seen > timedelta(seconds=60):
        row.last_seen_at = now
        db.commit()
    if user.must_change and request.url.path not in FREE_WHEN_MUST_CHANGE:
        raise BusinessError("Choose your own PIN before you continue.", 403)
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
