from __future__ import annotations

import logging
import secrets as _secrets
import sys
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


# Sentinel default values that must NEVER appear in production.
_FORBIDDEN_DEFAULTS = {
    "jwt_secret": {"change-me", "", None},
    "admin_password": {"admin12345", "", None},
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Environment ───────────────────────────────────────────────
    environment: str = "development"  # development | staging | production
    debug: bool = False

    # ── Database / cache ──────────────────────────────────────────
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/bella_vladi_bot"
    redis_url: str = "redis://localhost:6379/0"

    # ── URLs ──────────────────────────────────────────────────────
    backend_url: str = "http://localhost:8000"
    frontend_url: str = "http://localhost:5173"
    public_app_url: str = "http://localhost:5173"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])

    # ── Auth ──────────────────────────────────────────────────────
    jwt_secret: str = "change-me"
    jwt_algorithm: str = "HS256"
    jwt_expires_minutes: int = 60 * 24 * 7
    admin_email: str = "admin@bellavladi.local"
    admin_password: str = "admin12345"
    storage_signing_secret: str | None = None  # falls back to jwt_secret if empty

    # ── Telegram ──────────────────────────────────────────────────
    telegram_bot_token: str | None = None
    telegram_webhook_url: str | None = None
    telegram_update_mode: str = "webhook"
    telegram_webhook_secret: str | None = None
    telegram_webhook_drop_pending_updates: bool = False
    telegram_bot_username: str | None = None
    telegram_throttle_seconds: float = 1.0  # per-user min interval between messages
    telegram_global_msg_per_sec: int = 25  # below 30/s Telegram global cap
    telegram_chunk_size: int = 200  # broadcast chunk size

    # ── OpenAI ────────────────────────────────────────────────────
    openai_api_key: str | None = None
    openai_analysis_model: str | None = None
    openai_report_model: str | None = None
    openai_protocol_copy_model: str | None = None
    openai_protocol_image_model: str | None = None
    openai_after_photo_image_model: str | None = None
    openai_after_photo_image_quality: str = "medium"
    openai_after_photo_image_size: str = "1024x1536"
    openai_vision_qa_model: str | None = None
    openai_max_image_dim: int = 1600  # downscale before sending to vision

    # ── Gemini ────────────────────────────────────────────────────
    gemini_api_key: str | None = None
    gemini_model: str | None = None
    gemini_protocol_image_model: str | None = None

    # ── Replicate ─────────────────────────────────────────────────
    replicate_api_token: str | None = None
    replicate_flux_model: str | None = None

    # ── Storage ───────────────────────────────────────────────────
    storage_driver: str = "local"
    local_storage_path: str = "./storage"

    s3_endpoint: str | None = None
    s3_bucket: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: str | None = None
    s3_region: str | None = None

    # ── AI / queues ───────────────────────────────────────────────
    ai_retry_count: int = 3
    ai_timeout_seconds: int = 180
    queue_concurrency: int = 2
    celery_result_expires_seconds: int = 3600

    allow_mock_mode: bool = False  # ⚠️ explicit opt-in; never True in prod
    ai_force_mock: bool = False  # for tests only
    enable_gemini_fallback: bool = True
    enable_after_photo: bool = True

    # ── Protocol / after-photo ────────────────────────────────────
    face_protocol_version: str = "final_v1"
    protocol_single_image: bool = False
    protocol_image_provider: str = "openai"
    after_photo_variants: int = 3
    after_photo_variant_count: int = 3
    after_photo_provider: str = "replicate"
    after_photo_default_intensity: str = "balanced"
    after_photo_strength: float = 0.20
    after_photo_subtle_strength: float = 0.16
    after_photo_balanced_strength: float = 0.20
    after_photo_visible_strength: float = 0.30
    after_photo_guidance: float = 3.5
    after_photo_original_weight: float = 0.80
    after_photo_retry_count: int = 1
    after_photo_timeout_seconds: int = 300

    # ── Observability ─────────────────────────────────────────────
    sentry_dsn: str | None = None
    log_format: str = "json"  # json | text
    log_level: str = "INFO"

    # ── Retention (days) ──────────────────────────────────────────
    retention_photos_days: int = 90
    retention_event_logs_days: int = 180
    retention_ai_job_logs_days: int = 60

    # ── Rate limit per Telegram user ──────────────────────────────
    user_analysis_cooldown_seconds: int = 60  # min between two /start floods

    # ── Computed helpers ──────────────────────────────────────────
    def storage_root(self) -> Path:
        return Path(self.local_storage_path).expanduser().resolve()

    @property
    def is_production(self) -> bool:
        return self.environment.lower() == "production"

    @property
    def signing_secret(self) -> str:
        return self.storage_signing_secret or self.jwt_secret

    @property
    def ai_mock_mode(self) -> bool:
        """Mock mode is permitted only if:
        - explicit ai_force_mock (tests), OR
        - allow_mock_mode=True AND key/model missing.
        In production with allow_mock_mode=False this returns False and pipeline
        will surface an explicit error from the AI client, never silently faking output.
        """
        if self.ai_force_mock:
            return True
        if not self.allow_mock_mode:
            return False
        return not (self.openai_api_key and self.openai_analysis_model)


def _fail(msg: str) -> None:
    logger.critical("CONFIG_FATAL: %s", msg)
    print(f"[CONFIG_FATAL] {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def validate_settings(s: Settings) -> None:
    """Production fail-fast validation. Called at startup of every process."""
    if not s.is_production:
        return

    # 1. Forbidden defaults must not leak to prod
    for field, forbidden in _FORBIDDEN_DEFAULTS.items():
        value = getattr(s, field, None)
        if value in forbidden:
            _fail(f"{field.upper()} must be set to a non-default value in production")

    if len(s.jwt_secret) < 32:
        _fail("JWT_SECRET must be at least 32 chars in production")

    # 2. Telegram webhook secret required when using webhook mode
    if s.telegram_update_mode == "webhook":
        if not s.telegram_webhook_secret or len(s.telegram_webhook_secret) < 16:
            _fail("TELEGRAM_WEBHOOK_SECRET (>=16 chars) is required in production webhook mode")
        if not s.telegram_bot_token:
            _fail("TELEGRAM_BOT_TOKEN is required in production")
        if not (s.telegram_webhook_url or s.backend_url.startswith("https://")):
            _fail("Either TELEGRAM_WEBHOOK_URL or HTTPS BACKEND_URL is required for webhook mode")

    # 3. Mock mode forbidden in prod unless explicitly allowed
    if not s.openai_api_key and not s.allow_mock_mode:
        _fail("OPENAI_API_KEY is required in production (set ALLOW_MOCK_MODE=true to opt out)")
    if not s.openai_analysis_model and not s.allow_mock_mode:
        _fail("OPENAI_ANALYSIS_MODEL is required in production (set ALLOW_MOCK_MODE=true to opt out)")
    if s.ai_force_mock:
        _fail("AI_FORCE_MOCK=true is forbidden in production")
    if s.allow_mock_mode:
        logger.warning("ALLOW_MOCK_MODE=true in PRODUCTION — analyses may be served as mocks!")

    # 4. CORS must not be wildcard / contain localhost in prod
    bad_origins = [o for o in s.cors_origins if o in {"*"} or "localhost" in o or "127.0.0.1" in o]
    if bad_origins:
        logger.warning("Production CORS_ORIGINS contains dev hosts: %s", bad_origins)


def generate_prod_secret_hint() -> str:
    """Helper for ops: prints fresh random values for the prod .env."""
    return (
        f"JWT_SECRET={_secrets.token_urlsafe(48)}\n"
        f"ADMIN_PASSWORD={_secrets.token_urlsafe(24)}\n"
        f"TELEGRAM_WEBHOOK_SECRET={_secrets.token_urlsafe(32)}\n"
        f"STORAGE_SIGNING_SECRET={_secrets.token_urlsafe(48)}\n"
    )


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    validate_settings(s)
    return s


settings = get_settings()
