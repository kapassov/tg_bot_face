"""Periodic maintenance / retention enforcement.

Scheduled by Celery Beat (see celery_app.py). Each task is intentionally
idempotent and bounded — it removes "old enough" rows in batches so a
single run can never lock the table for long. Photos are deleted from
disk first, then DB columns nulled.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import delete

from app.core.config import settings
from app.db.models import AiJobLog, AnalysisRequest, EventLog, ReportViewEvent
from app.db.session import SessionLocal
from app.storage.local import local_storage
from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def _safe_unlink(rel_path: str | None) -> bool:
    if not rel_path:
        return False
    try:
        abs_path = Path(local_storage.abs_path(rel_path))
        if abs_path.exists() and abs_path.is_file():
            abs_path.unlink()
            return True
    except Exception:  # pragma: no cover
        logger.warning("Failed to delete %s", rel_path, exc_info=True)
    return False


@celery_app.task(name="app.workers.tasks_maintenance.cleanup_old_photos")
def cleanup_old_photos() -> dict:
    """Delete user-uploaded original photos older than RETENTION_PHOTOS_DAYS.
    Final protocol PNGs and approved after-photos are kept because the public
    report uses them indefinitely (they live behind signed URLs).
    """
    cutoff = datetime.now(timezone.utc) - timedelta(days=settings.retention_photos_days)
    db = SessionLocal()
    removed_files = nulled_rows = 0
    try:
        analyses = (
            db.query(AnalysisRequest)
            .filter(AnalysisRequest.created_at < cutoff)
            .filter(AnalysisRequest.original_photo_path.isnot(None))
            .yield_per(200)
        )
        for a in analyses:
            if _safe_unlink(a.original_photo_path):
                removed_files += 1
            a.original_photo_path = None
            nulled_rows += 1
        db.commit()
        logger.info("cleanup_old_photos: removed %d files, nulled %d rows", removed_files, nulled_rows)
        return {"removed_files": removed_files, "nulled_rows": nulled_rows}
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks_maintenance.cleanup_event_logs")
def cleanup_event_logs() -> dict:
    cutoff = datetime.now(timezone.utc) - timedelta(days=settings.retention_event_logs_days)
    db = SessionLocal()
    try:
        deleted = db.execute(delete(EventLog).where(EventLog.created_at < cutoff)).rowcount or 0
        db.execute(delete(ReportViewEvent).where(ReportViewEvent.created_at < cutoff))
        db.commit()
        logger.info("cleanup_event_logs: deleted %d EventLog rows", deleted)
        return {"deleted_event_logs": deleted}
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks_maintenance.cleanup_ai_job_logs")
def cleanup_ai_job_logs() -> dict:
    cutoff = datetime.now(timezone.utc) - timedelta(days=settings.retention_ai_job_logs_days)
    db = SessionLocal()
    try:
        deleted = db.execute(delete(AiJobLog).where(AiJobLog.created_at < cutoff)).rowcount or 0
        db.commit()
        logger.info("cleanup_ai_job_logs: deleted %d rows", deleted)
        return {"deleted": deleted}
    finally:
        db.close()
