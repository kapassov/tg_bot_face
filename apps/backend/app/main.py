from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api import (
    routes_admins,
    routes_analysis,
    routes_auth,
    routes_broadcasts,
    routes_campaigns,
    routes_dashboard,
    routes_knowledge,
    routes_leads,
    routes_prompts,
    routes_public,
    routes_reports,
    routes_settings,
    routes_storage,
    routes_telegram,
)
from app.bot.bot_instance import close_bot_singleton
from app.bot.webhook import setup_telegram_webhook
from app.core.config import settings, validate_settings
from app.core.logging import configure_logging, request_id_middleware

configure_logging()
validate_settings(settings)  # second guard (already runs in get_settings, but explicit)

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):  # type: ignore[override]
    settings.storage_root().mkdir(parents=True, exist_ok=True)
    try:
        await setup_telegram_webhook()
    except Exception:
        logger.exception("Webhook setup failed; continuing startup")
    yield
    try:
        await close_bot_singleton()
    except Exception:
        logger.exception("Failed to close bot session cleanly")


app = FastAPI(
    title="Bella Vladi Face Protocol API",
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None if settings.is_production else "/docs",
    redoc_url=None if settings.is_production else "/redoc",
    openapi_url=None if settings.is_production else "/openapi.json",
)

app.middleware("http")(request_id_middleware)

# Bundled non-sensitive frontend assets (public report renderer, etc.).
# These ship with the image and do NOT contain user data — distinct from
# user-uploaded storage which lives behind /api/storage/* (auth required).
_static_dir = Path(__file__).parent / "static"
if _static_dir.exists():
    app.mount("/static", StaticFiles(directory=str(_static_dir)), name="static")

_origins = sorted({o for o in [
    *settings.cors_origins,
    settings.frontend_url,
    settings.public_app_url,
] if o})
if not settings.is_production:
    _origins.extend(["http://frontend", "http://frontend:80"])

app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-Telegram-Bot-Api-Secret-Token", "X-Request-Id"],
)


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception):
    logger.exception("Unhandled error: %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error" if settings.is_production else str(exc)},
    )


# ── Routers ─────────────────────────────────────────────────────
app.include_router(routes_auth.router)
app.include_router(routes_admins.router)
app.include_router(routes_dashboard.router)
app.include_router(routes_leads.router)
app.include_router(routes_analysis.router)
app.include_router(routes_reports.router)
app.include_router(routes_public.router)
app.include_router(routes_knowledge.router)
app.include_router(routes_prompts.router)
app.include_router(routes_broadcasts.router)
app.include_router(routes_campaigns.router)
app.include_router(routes_settings.router)
app.include_router(routes_telegram.router)
app.include_router(routes_storage.router)


@app.get("/health")
def health() -> dict:
    return {"ok": True, "service": "bella-vladi-face-protocol", "env": settings.environment}


@app.get("/readyz")
def readyz() -> dict:
    """Readiness probe — checks that core config is sane.
    DB/Redis health are checked separately by docker healthchecks.
    """
    return {
        "ok": True,
        "env": settings.environment,
        "ai_mock": settings.ai_mock_mode,
        "webhook_mode": settings.telegram_update_mode,
    }
