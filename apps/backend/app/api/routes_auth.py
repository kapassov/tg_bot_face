"""Admin auth endpoints.

Issues both the JSON Bearer token (used by the admin SPA's fetch calls)
and an httpOnly cookie (used by ``<img src>`` tags hitting the protected
``/api/storage/...`` endpoint — browsers can't attach Authorization
headers to image requests, so we need a cookie for that path).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.schemas import LoginRequest, TokenResponse
from app.core.config import settings
from app.core.security import AdminAuth, create_access_token, verify_password
from app.db.models import AdminUser
from app.db.session import get_db

router = APIRouter(prefix="/api/auth", tags=["auth"])

ADMIN_COOKIE_NAME = "bv_admin_session"


def _set_admin_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        ADMIN_COOKIE_NAME,
        token,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        max_age=settings.jwt_expires_minutes * 60,
        path="/",
    )


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, response: Response, db: Session = Depends(get_db)) -> TokenResponse:
    admin = (
        db.query(AdminUser)
        .filter(AdminUser.email == payload.email, AdminUser.is_active.is_(True))
        .first()
    )
    if not admin or not verify_password(payload.password, admin.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Неверный email или пароль")
    token = create_access_token(admin.email)
    _set_admin_cookie(response, token)
    return TokenResponse(access_token=token)


@router.post("/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(ADMIN_COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/me")
def me(admin: AdminAuth) -> dict:
    return {"id": admin.id, "email": admin.email, "role": admin.role, "is_active": admin.is_active}
