"""DB repositories with race-safe singleton creation."""
from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import BotSettings, PromptTemplate

logger = logging.getLogger(__name__)


def get_bot_settings(db: Session) -> BotSettings:
    """Return the single BotSettings row.

    On a fresh DB two web/worker processes may race to create it.
    We take a Postgres advisory lock inside a sub-transaction; on SQLite
    we rely on IntegrityError catch as a fallback.
    """
    bot_settings = db.query(BotSettings).order_by(BotSettings.id.asc()).first()
    if bot_settings:
        return bot_settings

    if db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(984517326)"))
        bot_settings = db.query(BotSettings).order_by(BotSettings.id.asc()).first()
        if bot_settings:
            return bot_settings

    bot_settings = BotSettings(
        welcome_text="Здравствуйте! Я бот Bella Vladi. Я помогу сделать первичный визуальный face-протокол.",
        consent_text="Перед началом подтвердите, пожалуйста, что вы добровольно отправляете фото для визуального анализа.",
        photo_instruction_text="Загрузите фото лица анфас: хорошее освещение, без сильных фильтров, без очков, лицо полностью видно.",
        waiting_text="Приняла фото. Сейчас формирую первичный face-протокол. Это может занять несколько минут.",
        after_analysis_text="Ваш face-протокол готов.",
        disclaimer="Анализ не является медицинским диагнозом и используется только для персонального face-протокола.",
        problem_catalog=[],
    )
    db.add(bot_settings)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        bot_settings = db.query(BotSettings).order_by(BotSettings.id.asc()).first()
        if not bot_settings:
            raise
    db.refresh(bot_settings)
    return bot_settings


def get_prompt(db: Session, key: str, default: str = "") -> str:
    prompt = (
        db.query(PromptTemplate)
        .filter(PromptTemplate.key == key, PromptTemplate.is_active.is_(True))
        .first()
    )
    return prompt.content if prompt else default
