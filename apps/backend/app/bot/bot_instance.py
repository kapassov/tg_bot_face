"""Shared Bot/Dispatcher singletons.

aiogram 3's Bot holds an aiohttp session under the hood — creating a new
Bot per webhook/task means a fresh TCP/TLS handshake every time, plus a
real risk of leaking sockets. We keep one Bot instance per process and
expose it via context-manager friendly helpers.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import RedisStorage

from app.core.config import settings

logger = logging.getLogger(__name__)

_bot: Optional[Bot] = None
_dispatcher: Optional[Dispatcher] = None
_lock = asyncio.Lock()


def _make_bot() -> Bot:
    if not settings.telegram_bot_token:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured")
    return Bot(
        settings.telegram_bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


def get_bot() -> Bot:
    """Synchronous Bot accessor — safe to call from Celery tasks."""
    global _bot
    if _bot is None:
        _bot = _make_bot()
    return _bot


async def get_bot_async() -> Bot:
    global _bot
    async with _lock:
        if _bot is None:
            _bot = _make_bot()
        return _bot


def build_dispatcher() -> Dispatcher:
    """Construct the FSM-aware Dispatcher once per process."""
    global _dispatcher
    if _dispatcher is not None:
        return _dispatcher
    storage = RedisStorage.from_url(settings.redis_url) if settings.redis_url else MemoryStorage()
    dp = Dispatcher(storage=storage)
    # imports here avoid circular deps with handlers → bot_instance
    from app.bot import handlers_consent, handlers_name, handlers_photo, handlers_problems, handlers_start
    from app.bot.middlewares import ThrottlingMiddleware, ErrorMiddleware

    dp.message.outer_middleware(ErrorMiddleware())
    dp.callback_query.outer_middleware(ErrorMiddleware())
    throttle = ThrottlingMiddleware(settings.telegram_throttle_seconds)
    dp.message.middleware(throttle)
    dp.callback_query.middleware(throttle)

    dp.include_router(handlers_start.router)
    dp.include_router(handlers_consent.router)
    dp.include_router(handlers_name.router)
    dp.include_router(handlers_photo.router)
    dp.include_router(handlers_problems.router)
    _dispatcher = dp
    return _dispatcher


async def close_bot_singleton() -> None:
    global _bot
    if _bot is not None:
        try:
            await _bot.session.close()
        except Exception:
            logger.warning("Bot session close failed", exc_info=True)
        _bot = None
