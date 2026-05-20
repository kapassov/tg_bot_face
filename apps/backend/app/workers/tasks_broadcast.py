"""Broadcast pipeline.

Two-stage design:
  1. ``send_broadcast_task(broadcast_id)`` — resolves the audience, marks
     the broadcast as ``sending``, and fans out into N chunk tasks.
  2. ``send_broadcast_chunk_task(broadcast_id, user_ids)`` — actually
     hits the Telegram API with a global rate limiter (≤25 msg/sec),
     records BroadcastRecipient rows, retries on TelegramRetryAfter.

Why chunked? At 5K users a single task would block the broadcast queue
for minutes and bypass Telegram's per-second limits. Chunks of 200 with
sleeps between sends let multiple workers cooperate cleanly.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

from aiogram.exceptions import TelegramRetryAfter, TelegramAPIError
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import String, cast
from sqlalchemy.orm import Session

from app.bot.bot_instance import get_bot
from app.core.config import settings
from app.db.models import Broadcast, BroadcastRecipient, Lead, TelegramUser
from app.db.session import SessionLocal
from app.storage.local import local_storage
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


# ── Audience resolution ────────────────────────────────────────────
def _audience_query(db: Session, audience_filter: dict):
    query = db.query(TelegramUser).join(Lead)
    segment = audience_filter.get("segment")
    if segment == "no_photo":
        query = query.filter(Lead.status.in_(["WAITING_FOR_PHOTO", "WAITING_FOR_PROBLEMS"]))
    elif segment == "got_report":
        query = query.filter(Lead.status.in_(["COMPLETED", "NEEDS_REVIEW"]))
    elif segment == "report_opened":
        query = query.filter(Lead.report_opened.is_(True))
    elif segment == "no_cta":
        query = query.filter(Lead.cta_clicked.is_(False))
    is_pg = db.bind.dialect.name == "postgresql"
    if audience_filter.get("problem"):
        problem = audience_filter["problem"]
        query = query.filter(
            Lead.selected_problems.contains([problem]) if is_pg
            else cast(Lead.selected_problems, String).ilike(f"%{problem}%")
        )
    if audience_filter.get("tag"):
        tag = audience_filter["tag"]
        query = query.filter(
            Lead.tags.contains([tag]) if is_pg
            else cast(Lead.tags, String).ilike(f"%{tag}%")
        )
    return query


def _keyboard(buttons: list[dict[str, str]]) -> InlineKeyboardMarkup | None:
    rows = [
        [InlineKeyboardButton(text=b.get("text", "Открыть"), url=b.get("url"))]
        for b in (buttons or []) if b.get("url")
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


async def _send_one(user_id: int, broadcast: Broadcast) -> None:
    bot = get_bot()
    markup = _keyboard(broadcast.buttons or [])
    if broadcast.media_path:
        abs_path = local_storage.abs_path(broadcast.media_path)
        if broadcast.message_type == "photo":
            await bot.send_photo(user_id, FSInputFile(abs_path), caption=broadcast.text or None, reply_markup=markup)
            return
        if broadcast.message_type == "video":
            await bot.send_video(user_id, FSInputFile(abs_path), caption=broadcast.text or None, reply_markup=markup)
            return
        if broadcast.message_type == "voice":
            await bot.send_voice(user_id, FSInputFile(abs_path), caption=broadcast.text or None, reply_markup=markup)
            return
    await bot.send_message(user_id, broadcast.text or "", reply_markup=markup)


async def _send_chunk_async(broadcast_id: int, telegram_ids: list[int]) -> dict:
    """Send one chunk respecting Telegram's global rate limit."""
    db = SessionLocal()
    sent = failed = 0
    delay = 1.0 / max(1, settings.telegram_global_msg_per_sec)
    try:
        broadcast = db.query(Broadcast).filter(Broadcast.id == broadcast_id).first()
        if not broadcast:
            return {"sent": 0, "failed": 0, "missing": True}

        for tg_id in telegram_ids:
            tg_user = db.query(TelegramUser).filter(TelegramUser.telegram_id == tg_id).first()
            if not tg_user:
                continue
            recipient = BroadcastRecipient(
                broadcast_id=broadcast.id, telegram_user_id=tg_user.id, status="pending"
            )
            db.add(recipient)
            db.commit()
            try:
                start = time.monotonic()
                await _send_one(tg_id, broadcast)
                recipient.status = "sent"
                recipient.delivered_at = datetime.now(timezone.utc)
                sent += 1
                # Pace to respect global cap
                elapsed = time.monotonic() - start
                if elapsed < delay:
                    await asyncio.sleep(delay - elapsed)
            except TelegramRetryAfter as exc:
                logger.warning("Telegram flood control: sleeping %.1fs", exc.retry_after)
                await asyncio.sleep(float(exc.retry_after) + 0.5)
                # one more attempt
                try:
                    await _send_one(tg_id, broadcast)
                    recipient.status = "sent"
                    recipient.delivered_at = datetime.now(timezone.utc)
                    sent += 1
                except Exception as exc2:  # pragma: no cover
                    recipient.status = "failed"
                    recipient.error_message = str(exc2)[:1000]
                    failed += 1
            except TelegramAPIError as exc:
                recipient.status = "failed"
                recipient.error_message = str(exc)[:1000]
                failed += 1
            except Exception as exc:
                recipient.status = "failed"
                recipient.error_message = str(exc)[:1000]
                failed += 1
            db.commit()
        return {"sent": sent, "failed": failed}
    finally:
        db.close()


# ── Celery tasks ───────────────────────────────────────────────────
@celery_app.task(name="app.workers.tasks_broadcast.send_broadcast_task", bind=True)
def send_broadcast_task(self, broadcast_id: int) -> dict:
    """Resolve audience, mark broadcast as sending, dispatch chunks."""
    db = SessionLocal()
    try:
        broadcast = db.query(Broadcast).filter(Broadcast.id == broadcast_id).first()
        if not broadcast:
            return {"missing": True}
        if broadcast.status == "sent":
            logger.info("Broadcast %s already sent, skipping", broadcast_id)
            return {"already": True}
        users = _audience_query(db, broadcast.audience_filter or {}).all()
        telegram_ids = [u.telegram_id for u in users]
        broadcast.status = "sending"
        db.commit()

        chunk_size = max(50, int(settings.telegram_chunk_size))
        dispatched = 0
        for i in range(0, len(telegram_ids), chunk_size):
            chunk = telegram_ids[i : i + chunk_size]
            send_broadcast_chunk_task.apply_async(args=[broadcast_id, chunk], queue="broadcast")
            dispatched += 1

        if dispatched == 0:
            broadcast.status = "sent"
            broadcast.sent_at = datetime.now(timezone.utc)
            db.commit()
        # Finalisation handled by chunk callback below
        return {"chunks": dispatched, "audience": len(telegram_ids)}
    finally:
        db.close()


@celery_app.task(
    name="app.workers.tasks_broadcast.send_broadcast_chunk_task",
    bind=True,
    autoretry_for=(ConnectionError, TimeoutError),
    retry_backoff=True,
    retry_kwargs={"max_retries": 2},
)
def send_broadcast_chunk_task(self, broadcast_id: int, telegram_ids: list[int]) -> dict:
    result = asyncio.run(_send_chunk_async(broadcast_id, telegram_ids))
    # Best-effort finalisation: when no recipients still pending, mark sent.
    db = SessionLocal()
    try:
        broadcast = db.query(Broadcast).filter(Broadcast.id == broadcast_id).first()
        if not broadcast:
            return result
        pending = (
            db.query(BroadcastRecipient)
            .filter(BroadcastRecipient.broadcast_id == broadcast_id, BroadcastRecipient.status == "pending")
            .count()
        )
        if pending == 0 and broadcast.status != "sent":
            broadcast.status = "sent"
            broadcast.sent_at = datetime.now(timezone.utc)
            db.commit()
    finally:
        db.close()
    return result


def enqueue_broadcast(broadcast_id: int) -> None:
    try:
        send_broadcast_task.apply_async(args=[broadcast_id], queue="broadcast")
    except Exception:
        if settings.is_production:
            logger.exception("Broker unavailable; refusing sync fallback in production")
            raise
        # dev only
        send_broadcast_task.run(broadcast_id)
