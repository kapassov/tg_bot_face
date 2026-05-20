"""Telegram webhook entrypoint."""
from __future__ import annotations

import hmac

from aiogram.types import Update
from fastapi import APIRouter, Header, HTTPException, Request

from app.bot.bot_instance import build_dispatcher, get_bot_async
from app.core.config import settings

router = APIRouter(prefix="/api/telegram", tags=["telegram"])


@router.post("/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str | None = Header(default=None),
) -> dict:
    if not settings.telegram_bot_token:
        raise HTTPException(status_code=503, detail="Telegram is not configured")

    # Constant-time compare to prevent timing-side-channel.
    expected = settings.telegram_webhook_secret or ""
    received = x_telegram_bot_api_secret_token or ""
    if expected and not hmac.compare_digest(expected, received):
        raise HTTPException(status_code=403, detail="Invalid Telegram webhook secret")
    if settings.is_production and not expected:
        raise HTTPException(status_code=503, detail="Webhook secret not configured")

    bot = await get_bot_async()
    dispatcher = build_dispatcher()
    payload = await request.json()
    update = Update.model_validate(payload, context={"bot": bot})
    await dispatcher.feed_update(bot, update)
    return {"ok": True}
