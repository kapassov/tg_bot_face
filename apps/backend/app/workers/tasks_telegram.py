"""Telegram outgoing-message Celery tasks.

We use one Bot instance per worker process (see ``bot_instance.get_bot``)
which keeps the aiohttp connector warm and avoids leaking sockets. Each
task wraps **one** ``asyncio.run`` to amortise the loop startup cost.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path

from aiogram.enums import ChatAction
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.types import FSInputFile

from app.bot.bot_instance import get_bot, close_bot_singleton
from app.bot.progress import get_progress_message, progress_text, should_apply_stage
from app.core.config import settings
from app.db.models import AiJobLog, AnalysisRequest
from app.db.session import SessionLocal
from app.storage.local import local_storage
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


# ── DB helper ─────────────────────────────────────────────────────
def _log_job(analysis_id: int | None, stage: str, status: str, message: str | None = None, payload: dict | None = None) -> None:
    db = SessionLocal()
    try:
        db.add(AiJobLog(analysis_id=analysis_id, stage=stage, status=status, message=message, payload=payload or {}))
        db.commit()
    finally:
        db.close()


# ── Low-level async senders ───────────────────────────────────────
async def _edit_progress_message(chat_id: int, message_id: int, text: str) -> bool:
    bot = get_bot()
    try:
        await bot.send_chat_action(chat_id, ChatAction.TYPING)
        await bot.edit_message_text(text=text, chat_id=chat_id, message_id=message_id)
        return True
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return True
        logger.warning("Edit progress message failed: %s", exc)
        return False


async def _do_send_ready(analysis_id: int, telegram_id: int, protocol_image_abs: str, report_url: str) -> None:
    bot = get_bot()
    if not Path(protocol_image_abs).exists():
        raise RuntimeError(f"Protocol image missing: {protocol_image_abs}")
    await bot.send_chat_action(telegram_id, ChatAction.UPLOAD_PHOTO)
    await bot.send_photo(
        telegram_id,
        FSInputFile(protocol_image_abs),
        caption="Ваш face-протокол готов. Подробный отчет откроется по ссылке ниже.",
    )
    # Replace progress message with link
    if not should_apply_stage(analysis_id, "ready"):
        return
    progress = get_progress_message(analysis_id)
    text = progress_text("ready", report_url)
    if progress and await _edit_progress_message(progress.chat_id, progress.message_id, text):
        return
    await bot.send_message(
        telegram_id,
        f"Подробный отчет: {report_url}\n\nAfter-photo пришлю отдельным сообщением, если генерация займёт больше времени.",
    )


async def _do_send_after_photo(telegram_id: int, image_path: str) -> None:
    bot = get_bot()
    await bot.send_photo(
        telegram_id,
        FSInputFile(image_path),
        caption=(
            "Возможная визуализация результата при регулярной работе 3 месяца. "
            "Это не гарантия результата, а мягкий ориентир."
        ),
    )


async def _do_send_text(telegram_id: int, text: str) -> None:
    bot = get_bot()
    await bot.send_message(telegram_id, text)


# ── Celery tasks ──────────────────────────────────────────────────
_RETRYABLE = (TelegramRetryAfter, ConnectionError, TimeoutError)


@celery_app.task(
    name="app.workers.tasks_telegram.send_analysis_ready_message_task",
    bind=True,
    autoretry_for=_RETRYABLE,
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def send_analysis_ready_message_task(self, analysis_id: int, report_url: str) -> None:
    db = SessionLocal()
    try:
        analysis = db.query(AnalysisRequest).filter(AnalysisRequest.id == analysis_id).first()
        if not analysis or not analysis.telegram_user:
            return
        if analysis.face_protocol_version != "final_v1":
            raise RuntimeError("Expected final_v1 face protocol")
        if not analysis.face_protocol_image_path:
            raise RuntimeError("face_protocol_image_path is empty")
        protocol_abs = local_storage.abs_path(analysis.face_protocol_image_path)
        telegram_id = analysis.telegram_user.telegram_id
        asyncio.run(_do_send_ready(analysis.id, telegram_id, protocol_abs, report_url))
        _log_job(analysis.id, "telegram_send", "success", "Protocol + report link sent")
    except Exception as exc:
        logger.exception("Telegram final protocol send failed")
        _log_job(analysis_id, "telegram_send", "failed", str(exc))
        raise
    finally:
        db.close()


@celery_app.task(
    name="app.workers.tasks_telegram.update_analysis_progress_task",
    bind=True,
    autoretry_for=_RETRYABLE,
    retry_backoff=True,
    retry_kwargs={"max_retries": 2},
)
def update_analysis_progress_task(self, analysis_id: int, stage: str) -> None:
    if not settings.telegram_bot_token:
        return
    if not should_apply_stage(analysis_id, stage):
        return
    progress = get_progress_message(analysis_id)
    if not progress:
        return
    try:
        asyncio.run(_edit_progress_message(progress.chat_id, progress.message_id, progress_text(stage)))
        _log_job(analysis_id, "telegram_progress", "success", stage)
    except Exception as exc:
        logger.warning("Telegram progress update failed: %s", exc)
        _log_job(analysis_id, "telegram_progress", "failed", str(exc), {"stage": stage})


@celery_app.task(
    name="app.workers.tasks_telegram.send_after_photo_message_task",
    bind=True,
    autoretry_for=_RETRYABLE,
    retry_backoff=True,
    retry_kwargs={"max_retries": 3},
)
def send_after_photo_message_task(self, analysis_id: int) -> None:
    db = SessionLocal()
    try:
        analysis = db.query(AnalysisRequest).filter(AnalysisRequest.id == analysis_id).first()
        if not analysis or not analysis.telegram_user or not analysis.after_photo_final_path:
            return
        final_abs = local_storage.abs_path(analysis.after_photo_final_path)
        if not Path(final_abs).exists():
            raise RuntimeError("Approved after-photo file was not found")
        asyncio.run(_do_send_after_photo(analysis.telegram_user.telegram_id, final_abs))
        _log_job(analysis.id, "telegram_after_photo", "success", "After-photo sent")
    except Exception as exc:
        logger.exception("Telegram after-photo send failed")
        _log_job(analysis_id, "telegram_after_photo", "failed", str(exc))
        raise
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks_telegram.send_after_photo_pending_message_task", bind=True)
def send_after_photo_pending_message_task(self, analysis_id: int) -> None:
    _send_after_photo_status_message(analysis_id, "pending")


@celery_app.task(name="app.workers.tasks_telegram.send_after_photo_retry_message_task", bind=True)
def send_after_photo_retry_message_task(self, analysis_id: int) -> None:
    _send_after_photo_status_message(analysis_id, "retry")


@celery_app.task(name="app.workers.tasks_telegram.send_analysis_failed_message_task", bind=True)
def send_analysis_failed_message_task(self, analysis_id: int) -> None:
    db = SessionLocal()
    try:
        analysis = db.query(AnalysisRequest).filter(AnalysisRequest.id == analysis_id).first()
        if not analysis or not analysis.telegram_user:
            return
        asyncio.run(
            _do_send_text(
                analysis.telegram_user.telegram_id,
                "К сожалению, при формировании протокола возникла ошибка. Мы уже разбираемся; "
                "попробуйте, пожалуйста, ещё раз через 10–15 минут.",
            )
        )
        _log_job(analysis.id, "telegram_failure_msg", "success", "")
    except Exception as exc:  # pragma: no cover
        logger.exception("Failure-message send failed")
        _log_job(analysis_id, "telegram_failure_msg", "failed", str(exc))
    finally:
        db.close()


def _send_after_photo_status_message(analysis_id: int, kind: str) -> None:
    db = SessionLocal()
    try:
        analysis = db.query(AnalysisRequest).filter(AnalysisRequest.id == analysis_id).first()
        if not analysis or not analysis.telegram_user:
            return
        if kind == "retry":
            text = (
                "After-photo не получилось сгенерировать достаточно заметно и реалистично. "
                "Визуализацию нужно перезапустить или доработать отдельно."
            )
        else:
            text = "Визуализация результата ещё формируется. Если потребуется, мы доработаем её отдельно."
        asyncio.run(_do_send_text(analysis.telegram_user.telegram_id, text))
        _log_job(analysis.id, f"telegram_after_photo_{kind}", "success", datetime.now(timezone.utc).isoformat())
    except Exception as exc:
        logger.exception("Telegram after-photo status message failed")
        _log_job(analysis_id, f"telegram_after_photo_{kind}", "failed", str(exc))
        raise
    finally:
        db.close()


# ── enqueue helpers ───────────────────────────────────────────────
def _enqueue(task, args: list, queue: str = "telegram") -> None:
    try:
        task.apply_async(args=args, queue=queue)
    except Exception:
        if settings.is_production:
            logger.exception("Broker unavailable in production; refusing sync fallback")
            raise
        logger.warning("Broker unavailable; running %s synchronously (dev only)", task.name)
        task.run(*args)


def enqueue_analysis_ready_message(analysis_id: int, report_url: str) -> None:
    _enqueue(send_analysis_ready_message_task, [analysis_id, report_url])


def enqueue_analysis_progress_update(analysis_id: int, stage: str) -> None:
    _enqueue(update_analysis_progress_task, [analysis_id, stage])


def enqueue_after_photo_message(analysis_id: int) -> None:
    _enqueue(send_after_photo_message_task, [analysis_id])


def enqueue_after_photo_pending_message(analysis_id: int) -> None:
    _enqueue(send_after_photo_pending_message_task, [analysis_id])


def enqueue_after_photo_retry_message(analysis_id: int) -> None:
    _enqueue(send_after_photo_retry_message_task, [analysis_id])


def enqueue_analysis_failed_message(analysis_id: int) -> None:
    _enqueue(send_analysis_failed_message_task, [analysis_id])
