"""Signed URLs for serving user-private storage objects.

We never expose /storage as raw StaticFiles to keep user photos private.
Instead, two access paths are supported:

1. ADMIN access — JWT in Authorization header (handled by FastAPI route).
2. PUBLIC access — short-lived HMAC token bound to (path, expiry).
   These tokens are issued by the public report endpoint after the visitor
   has loaded a report by its `public_token` (one secret, two layers).

Format::
    s = HMAC_SHA256(SIGNING_SECRET, f"{path}|{exp}")
    sig = base64url(s)[:32]
    URL = /api/storage/<path>?exp=<unix>&sig=<sig>
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import time

from app.core.config import settings


def _digest(path: str, exp: int) -> str:
    raw = f"{path.strip('/').lstrip('./')}|{exp}".encode("utf-8")
    key = (settings.signing_secret or "").encode("utf-8")
    sig = hmac.new(key, raw, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")[:32]


def sign_storage_path(relative_path: str, *, ttl_seconds: int = 60 * 60 * 24) -> str:
    """Return absolute URL with sig+exp params."""
    rel = relative_path.lstrip("/")
    exp = int(time.time()) + max(60, ttl_seconds)
    sig = _digest(rel, exp)
    base = settings.backend_url.rstrip("/")
    return f"{base}/api/storage/{rel}?exp={exp}&sig={sig}"


def sign_storage_token(relative_path: str, *, ttl_seconds: int = 60 * 60 * 24) -> tuple[int, str]:
    """Return (exp, sig) pair without composing full URL."""
    rel = relative_path.lstrip("/")
    exp = int(time.time()) + max(60, ttl_seconds)
    return exp, _digest(rel, exp)


def verify_storage_token(relative_path: str, exp: int, sig: str) -> bool:
    if not sig or not exp:
        return False
    if exp < int(time.time()):
        return False
    expected = _digest(relative_path.lstrip("/"), exp)
    return hmac.compare_digest(expected, sig)
