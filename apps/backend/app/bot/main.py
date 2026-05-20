"""Entrypoint for the polling-mode Telegram bot.

In production we run webhook mode (handled by the FastAPI app); polling is
kept as a fallback for local development and emergency operation when the
webhook endpoint is unreachable.
"""
from __future__ import annotations

import asyncio
import logging

from app.bot.bot_instance import build_dispatcher, close_bot_singleton, get_bot
from app.bot.webhook import delete_telegram_webhook_for_polling, setup_telegram_webhook
from app.core.config import settings
from app.core.logging import configure_logging

# Backwards-compat re-export so routes_telegram and tests that imported
# ``app.bot.main.build_dispatcher`` keep working.
__all__ = ["main", "build_dispatcher"]


async def main() -> None:
    configure_logging()
    if not settings.telegram_bot_token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN не задан. Добавьте токен в .env.")
    if settings.telegram_update_mode == "webhook":
        logging.getLogger(__name__).info("Telegram bot is configured for webhook mode")
        await setup_telegram_webhook()
        return
    bot = get_bot()
    dp = build_dispatcher()
    logging.getLogger(__name__).info("Bella Vladi Telegram bot started")
    await delete_telegram_webhook_for_polling()
    logging.getLogger(__name__).info("Starting Telegram polling")
    try:
        await dp.start_polling(bot)
    finally:
        await close_bot_singleton()


if __name__ == "__main__":
    asyncio.run(main())
