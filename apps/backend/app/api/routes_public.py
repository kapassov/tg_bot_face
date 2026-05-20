"""Public report HTML shell.

This is the small page that visitors land on when opening a generated
report by its public token. The page itself does not contain user data —
it fetches /api/reports/{token} on load and renders client-side. Photos
are loaded through signed URLs that the API attaches to the view model.
"""
from __future__ import annotations

from html import escape

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.core.config import settings as env_settings
from app.core.exceptions import not_found
from app.db.models import CtaClickEvent, GeneratedReport, ReportViewEvent
from app.db.repositories import get_bot_settings
from app.db.session import get_db

router = APIRouter(tags=["public"])


def _e(value) -> str:  # noqa: ANN001
    return escape(str(value or ""))


PUBLIC_REPORT_SHELL = """<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="referrer" content="no-referrer">
  <title>Bella Vladi · Персональный отчет лица</title>
  <style>
    body{margin:0;background:#ece4d7;font-family:Inter,Arial,sans-serif;color:#3a2a1e}
    .loading{min-height:100vh;display:grid;place-items:center;padding:24px}
    .loading-card{width:min(520px,calc(100vw - 32px));border:1px solid #e5d8c2;border-radius:24px;background:#fffaf1;padding:36px;text-align:center;box-shadow:0 10px 30px rgba(58,42,30,.06)}
    .eyebrow{font-size:12px;letter-spacing:.42em;text-transform:uppercase;color:#8c7868;margin-bottom:12px}
  </style>
</head>
<body>
<div id="app" class="loading"><div class="loading-card"><div class="eyebrow">Bella Vladi · Face Protocol</div><p>Загружаю персональный отчет…</p></div></div>
<script src="/static/public-report.js" defer></script>
<script>window.__BV_REPORT_TOKEN__="__TOKEN__";</script>
</body>
</html>
"""


@router.get("/report/{token}", response_class=HTMLResponse)
def public_report_page(token: str, request: Request, db: Session = Depends(get_db)):
    report = (
        db.query(GeneratedReport)
        .filter(GeneratedReport.public_token == token, GeneratedReport.is_published.is_(True))
        .first()
    )
    if not report:
        raise not_found("Отчет не найден")

    # Track open event
    report.opened_count += 1
    if report.analysis and report.analysis.lead:
        report.analysis.lead.report_opened = True
    db.add(
        ReportViewEvent(
            report_id=report.id,
            ip_address=request.client.host if request.client else None,
            user_agent=(request.headers.get("user-agent") or "")[:500],
        )
    )
    db.commit()

    # If the dedicated frontend SPA exists on a different domain, redirect there
    public_app_url = (env_settings.public_app_url or env_settings.frontend_url or "").rstrip("/")
    backend_url = (env_settings.backend_url or "").rstrip("/")
    if public_app_url and public_app_url != backend_url:
        return RedirectResponse(f"{public_app_url}/report/{_e(token)}", status_code=302)

    return HTMLResponse(PUBLIC_REPORT_SHELL.replace("__TOKEN__", _e(token)))


@router.get("/report/{token}/cta")
def public_report_cta(token: str, request: Request, db: Session = Depends(get_db)):
    report = db.query(GeneratedReport).filter(GeneratedReport.public_token == token).first()
    if not report:
        raise not_found("Отчет не найден")
    bot_settings = get_bot_settings(db)
    target = (
        bot_settings.whatsapp_url
        or bot_settings.telegram_url
        or bot_settings.instagram_url
        or env_settings.public_app_url
    )
    report.cta_click_count += 1
    if report.analysis and report.analysis.lead:
        report.analysis.lead.cta_clicked = True
    db.add(
        CtaClickEvent(
            report_id=report.id,
            ip_address=request.client.host if request.client else None,
            user_agent=(request.headers.get("user-agent") or "")[:500],
            target_url=target,
        )
    )
    db.commit()
    return RedirectResponse(target or "/", status_code=302)
