"""Sign-in for a hosted copy. On your own computer no password is set, and the app only answers to that computer.

Set VC_PASSWORD_HASH (made by `vc password`) and VC_HOSTS on the server. Without a password the app refuses other hosts.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import threading
import time

COOKIE = "vc_session"
DAYS = 7
TRIES, WINDOW = 6, 900  # six wrong passwords, then a quarter of an hour's wait
_sessions: dict[str, float] = {}
_fails: dict[str, list[float]] = {}
_lock = threading.Lock()


def make_hash(password: str) -> str:
    if len(password) < 12:
        raise ValueError("use at least 12 characters")
    salt = secrets.token_bytes(16)
    return f"scrypt:{salt.hex()}:{_scrypt(password, salt).hex()}"


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024)


def on() -> bool:
    return bool(os.environ.get("VC_PASSWORD_HASH"))


def hosts() -> set[str]:
    """Names this copy answers to besides the computer itself. Ignored until a password is set."""
    return {h.strip().lower() for h in os.environ.get("VC_HOSTS", "").split(",") if h.strip()} if on() else set()


def blocked(who: str) -> bool:
    with _lock:
        recent = [t for t in _fails.get(who, []) if time.time() - t < WINDOW]
        _fails[who] = recent
        return len(recent) >= TRIES


def sign_in(password: str, who: str) -> str | None:
    """A new session token, or None."""
    if blocked(who):
        return None
    kind, salt, digest = (os.environ.get("VC_PASSWORD_HASH", "") + "::").split(":")[:3]
    good = kind == "scrypt" and hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)).hex(), digest)
    with _lock:
        if not good:
            _fails.setdefault(who, []).append(time.time())
            return None
        _fails.pop(who, None)
        now = time.time()
        for old in [t for t, end in _sessions.items() if end < now]:
            del _sessions[old]
        token = secrets.token_urlsafe(32)
        _sessions[hashlib.sha256(token.encode()).hexdigest()] = now + DAYS * 86400
        return token


def valid(token: str | None) -> bool:
    if not token:
        return False
    with _lock:
        return _sessions.get(hashlib.sha256(token.encode()).hexdigest(), 0) > time.time()


def sign_out(token: str | None) -> None:
    with _lock:
        _sessions.pop(hashlib.sha256((token or "").encode()).hexdigest(), None)
