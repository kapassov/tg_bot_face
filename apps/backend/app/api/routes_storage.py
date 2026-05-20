"""Protected storage endpoint.

Three access paths, in order of precedence:
1. Admin Bearer JWT (Authorization header) — for fetch() calls.
2. Admin httpOnly cookie — for ``<img src>`` from the admin SPA where the
   browser cannot attach an Authorization header.
3. Public signed token (?exp=&sig=) — issued by the public report renderer
   so visitors can load report photos for a bounded TTL.

Raw user photos (``photos/...``) and after-photo variants live behind this
endpoint exclusively — they are never served as static files.
"""
from __future__ import annotations

import mimetypes
import re
from pathlib import Path

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from app.api.routes_auth import ADMIN_COOKIE_NAME
from app.core.config import settings
from app.db.models import AdminUser
from app.db.session import get_db
from app.storage.local import local_storage
from app.storage.signed import verify_storage_token

router = APIRouter(prefix="/api/storage", tags=["storage"])

_SAFE_PATH = re.compile(r"^[A-Za-z0-9_\-./]+$")


def _resolve_safe(relative_path: str) -> Path:
    if not _SAFE_PATH.match(relative_path) or ".." in relative_path:
        raise HTTPException(status_code=400, detail="Invalid path")
    root = local_storage.root.resolve()
    target = (root / relative_path).resolve()
    if root not in target.parents and target != root:
        raise HTTPException(status_code=400, detail="Path escapes storage root")
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return target


def _decode_admin(token: str, db: Session) -> AdminUser | None:
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except JWTError:
        return None
    email = payload.get("sub")
    if not email:
        return None
    return (
        db.query(AdminUser)
        .filter(AdminUser.email == email, AdminUser.is_active.is_(True))
        .first()
    )


def _resolve_admin(authorization: str | None, cookie_token: str | None, db: Session) -> AdminUser | None:
    if authorization and authorization.lower().startswith("bearer "):
        admin = _decode_admin(authorization.split(None, 1)[1], db)
        if admin:
            return admin
    if cookie_token:
        return _decode_admin(cookie_token, db)
    return None


@router.get("/{relative_path:path}")
def serve_storage(
    relative_path: str,
    request: Request,
    db: Session = Depends(get_db),
    exp: int | None = Query(default=None),
    sig: str | None = Query(default=None),
    authorization: str | None = Header(default=None),
    bv_admin_session: str | None = Cookie(default=None, alias=ADMIN_COOKIE_NAME),
):
    if not _resolve_admin(authorization, bv_admin_session, db):
        if not (exp and sig and verify_storage_token(relative_path, exp, sig)):
            raise HTTPException(status_code=401, detail="Unauthorized")

    target = _resolve_safe(relative_path)
    mime, _ = mimetypes.guess_type(str(target))
    headers = {
        "Cache-Control": "private, max-age=300",
        "Content-Disposition": f'inline; filename="{target.name}"',
    }
    return FileResponse(str(target), media_type=mime or "application/octet-stream", headers=headers)
