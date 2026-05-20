"""Telegram webhook bootstrap. Idempotent across multiple web replicas."""
from __future__ import annotations

import logging

from redis import Redis

from app.bot.bot_instance import get_bot
from app.core.config import settings

logger = logging.getLogger(__name__)
WEBHOOK_SETUP_LOCK_KEY = "telegram:webhook:setup_lock"
WEBHOOK_LOCK_TTL_SECONDS = 300  # plenty of time for startup; auto-expires


def resolve_telegram_webhook_url() -> str | None:
    if settings.telegram_webhook_url:
        return settings.telegram_webhook_url
    if settings.backend_url.startswith("https://"):
        return f"{settings.backend_url.rstrip('/')}/api/telegram/webhook"
    return None


async def setup_telegram_webhook() -> None:
    if settings.telegram_update_mode != "webhook":
        logger.info("Telegram update mode is %s; webhook setup skipped", settings.telegram_update_mode)
        return
    if not settings.telegram_bot_token:
        logger.warning("TELEGRAM_BOT_TOKEN is not configured; webhook setup skipped")
        return

    webhook_url = resolve_telegram_webhook_url()
    if not webhook_url:
        if settings.is_production:
            raise RuntimeError("TELEGRAM_WEBHOOK_URL or HTTPS BACKEND_URL is required in production")
        logger.warning("TELEGRAM_WEBHOOK_URL is not configured and BACKEND_URL is not public HTTPS")
        return

    if settings.redis_url:
        try:
            redis_client = Redis.from_url(settings.redis_url, socket_connect_timeout=2)
            acquired = redis_client.set(
                WEBHOOK_SETUP_LOCK_KEY,
                "1",
                nx=True,
                ex=WEBHOOK_LOCK_TTL_SECONDS,
            )
            redis_client.close()
            if not acquired:
                logger.info("Telegram webhook setup skipped; another process owns the lock")
                return
        except Exception:
            logger.warning("Could not acquire webhook setup lock; continuing", exc_info=True)

    bot = get_bot()
    try:
        await bot.set_webhook(
            webhook_url,
            drop_pending_updates=settings.telegram_webhook_drop_pending_updates,
            secret_token=settings.telegram_webhook_secret,
            allowed_updates=["message", "callback_query"],
        )
        logger.info("Telegram webhook configured: %s", webhook_url)
    except Exception:
        logger.warning("Telegram webhook setup failed; app startup continues", exc_info=True)


async def delete_telegram_webhook_for_polling() -> None:
    if not settings.telegram_bot_token:
        return
    bot = get_bot()
    try:
        await bot.delete_webhook(drop_pending_updates=False)
        logger.info("Telegram webhook deleted; polling can start")
    except Exception:  # pragma: no cover
        logger.warning("Failed to delete webhook", exc_info=True)
