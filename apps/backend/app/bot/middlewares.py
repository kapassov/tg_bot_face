"""aiogram middlewares: per-user throttling + central error handling."""
from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

logger = logging.getLogger(__name__)


class ThrottlingMiddleware(BaseMiddleware):
    """Drop / silently delay messages from the same user faster than
    ``interval`` seconds. Uses an in-process dict — fine for single bot
    process; for HA scale-out swap for a Redis-based counter.
    """

    def __init__(self, interval: float = 1.0) -> None:
        self.interval = max(0.1, float(interval))
        self._last: dict[int, float] = {}

    async def __call__(  # type: ignore[override]
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        if user is None:
            return await handler(event, data)
        now = time.monotonic()
        last = self._last.get(user.id, 0.0)
        if now - last < self.interval:
            # silently drop; for callback queries we still answer to clear the spinner
            if isinstance(event, CallbackQuery):
                try:
                    await event.answer()
                except Exception:  # pragma: no cover
                    pass
            return None
        self._last[user.id] = now
        # opportunistic cleanup
        if len(self._last) > 10000:
            cutoff = now - 600
            self._last = {uid: ts for uid, ts in self._last.items() if ts > cutoff}
        return await handler(event, data)


class ErrorMiddleware(BaseMiddleware):
    """Catches uncaught exceptions in handlers so users get a graceful reply
    instead of indefinite silence, and Sentry/logs capture the traceback.
    """

    async def __call__(  # type: ignore[override]
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        try:
            return await handler(event, data)
        except Exception:
            logger.exception("Unhandled bot handler error")
            try:
                if isinstance(event, Message):
                    await event.answer(
                        "Произошла ошибка. Я уже сообщила команде — попробуйте ещё раз через минуту."
                    )
                elif isinstance(event, CallbackQuery):
                    await event.answer("Что-то пошло не так. Попробуйте ещё раз.", show_alert=False)
            except Exception:  # pragma: no cover
                pass
            return None
