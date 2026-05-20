"""Structured logging + request ID propagation.

In production (LOG_FORMAT=json) we emit one JSON object per log record so
that ingest systems (Loki, ELK, CloudWatch) can parse it as-is. A request
ID is generated per HTTP request and propagated to log records via a
ContextVar; Celery tasks set their own request_id = task_id.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
import uuid
from contextvars import ContextVar

from app.core.config import settings

_request_id_var: ContextVar[str] = ContextVar("request_id", default="-")


def set_request_id(value: str | None) -> None:
    _request_id_var.set(value or "-")


def get_request_id() -> str:
    return _request_id_var.get()


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:  # noqa: D401
        payload: dict[str, object] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(record.created)),
            "lvl": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "rid": get_request_id(),
        }
        # attach any structured extras
        for key, val in record.__dict__.items():
            if key in {
                "args", "asctime", "created", "exc_info", "exc_text", "filename",
                "funcName", "levelname", "levelno", "lineno", "message", "module",
                "msecs", "msg", "name", "pathname", "process", "processName",
                "relativeCreated", "stack_info", "thread", "threadName",
            }:
                continue
            try:
                json.dumps(val)
            except (TypeError, ValueError):
                val = str(val)
            payload[key] = val
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


class _TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:  # noqa: D401
        base = super().format(record)
        rid = get_request_id()
        if rid and rid != "-":
            return f"{base} rid={rid}"
        return base


_CONFIGURED = False


def configure_logging() -> None:
    global _CONFIGURED
    if _CONFIGURED:
        return
    level_name = (settings.log_level or "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    if (settings.log_format or "text").lower() == "json":
        handler.setFormatter(_JsonFormatter())
    else:
        handler.setFormatter(_TextFormatter("%(asctime)s %(levelname)s [%(name)s] %(message)s"))
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)
    # Quiet some noisy 3rd-party libs in prod
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)

    # Optional Sentry
    dsn = settings.sentry_dsn
    if dsn:
        try:
            import sentry_sdk
            from sentry_sdk.integrations.celery import CeleryIntegration
            from sentry_sdk.integrations.fastapi import FastApiIntegration

            sentry_sdk.init(
                dsn=dsn,
                environment=settings.environment,
                release=os.environ.get("RELEASE", "unknown"),
                traces_sample_rate=0.05,
                integrations=[FastApiIntegration(), CeleryIntegration()],
            )
        except Exception:  # pragma: no cover
            logging.getLogger(__name__).exception("Sentry init failed")
    _CONFIGURED = True


async def request_id_middleware(request, call_next):  # noqa: ANN001
    rid = request.headers.get("x-request-id") or uuid.uuid4().hex[:16]
    token = _request_id_var.set(rid)
    try:
        response = await call_next(request)
        response.headers["x-request-id"] = rid
        return response
    finally:
        _request_id_var.reset(token)
