"""Production prep: composite indexes, JSON→JSONB, drop legacy columns.

Revision ID: 0008_prod_indexes_jsonb_cleanup
Revises: 0007_personal_insight_json
Create Date: 2026-05-20

This migration:
1. Drops legacy protocol_v2/v3/v4 columns no longer written by the code.
2. Converts JSON → JSONB on Postgres for columns that we filter on or that
   benefit from containment indexes (selected_problems, tags, etc.).
3. Adds composite indexes for hot admin queries (status+created_at,
   lead+created_at, ai_job_logs analysis+stage, event_logs type+created_at).
4. Adds GIN indexes for JSONB arrays we query with contains().
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "0008_prod_indexes_jsonb_cleanup"
down_revision = "0007_personal_insight_json"
branch_labels = None
depends_on = None


_LEGACY_COLS = [
    "protocol_image_url",
    "protocol_slide_paths",
    "protocol_slide_copy",
    "legacy_protocol_image_path",
    "legacy_protocol_image_url",
]

# (table, column) pairs we convert to JSONB on Postgres.
_JSONB_COLS = [
    ("analysis_requests", "selected_problems"),
    ("analysis_requests", "protocol_copy_json"),
    ("analysis_requests", "personal_insight_json"),
    ("analysis_requests", "after_photo_plan"),
    ("analysis_requests", "after_photo_variants"),
    ("analysis_requests", "after_photo_variant_paths"),
    ("analysis_requests", "after_photo_quality_results"),
    ("analysis_requests", "analysis_json"),
    ("analysis_requests", "report_json"),
    ("leads", "selected_problems"),
    ("leads", "utm"),
    ("leads", "tags"),
    ("bot_settings", "problem_catalog"),
    ("bot_settings", "ai_settings"),
    ("broadcasts", "buttons"),
    ("broadcasts", "audience_filter"),
    ("event_logs", "payload"),
    ("ai_job_logs", "payload"),
    ("knowledge_chunks", "embedding"),
    ("prompt_templates", "variables"),
]


def _columns(table_name: str) -> set[str]:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return {column["name"] for column in inspector.get_columns(table_name)}


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    existing = _columns("analysis_requests")
    for col in _LEGACY_COLS:
        if col in existing:
            op.drop_column("analysis_requests", col)

    if _is_postgres():
        # JSON → JSONB conversion (preserves data via USING column::jsonb)
        for table, col in _JSONB_COLS:
            try:
                op.execute(
                    sa.text(
                        f"ALTER TABLE {table} "
                        f"ALTER COLUMN {col} TYPE JSONB USING {col}::jsonb"
                    )
                )
            except Exception:
                # Column may not exist in older deployments — skip.
                pass

        # GIN indexes for containment queries used by the broadcast audience filter
        op.execute("CREATE INDEX IF NOT EXISTS ix_leads_selected_problems_gin "
                   "ON leads USING GIN (selected_problems)")
        op.execute("CREATE INDEX IF NOT EXISTS ix_leads_tags_gin "
                   "ON leads USING GIN (tags)")

    # Composite indexes (work on both engines)
    op.create_index(
        "ix_analysis_status_created", "analysis_requests", ["status", "created_at"], if_not_exists=True,
    ) if hasattr(op, "create_index") else None

    # Use raw SQL fallback for portability where if_not_exists isn't supported.
    safe = "CREATE INDEX IF NOT EXISTS"
    op.execute(f"{safe} ix_analysis_status_created ON analysis_requests (status, created_at)")
    op.execute(f"{safe} ix_analysis_lead_created ON analysis_requests (lead_id, created_at)")
    op.execute(f"{safe} ix_ai_job_logs_analysis_stage ON ai_job_logs (analysis_id, stage)")
    op.execute(f"{safe} ix_event_logs_type_created ON event_logs (event_type, created_at)")
    op.execute(f"{safe} ix_report_view_events_report_created ON report_view_events (report_id, created_at)")


def downgrade() -> None:
    # Best-effort downgrade: drop indexes, recreate dropped legacy columns as nullable.
    for idx in [
        "ix_analysis_status_created",
        "ix_analysis_lead_created",
        "ix_ai_job_logs_analysis_stage",
        "ix_event_logs_type_created",
        "ix_report_view_events_report_created",
        "ix_leads_selected_problems_gin",
        "ix_leads_tags_gin",
    ]:
        op.execute(f"DROP INDEX IF EXISTS {idx}")

    if _is_postgres():
        for table, col in _JSONB_COLS:
            try:
                op.execute(
                    sa.text(
                        f"ALTER TABLE {table} "
                        f"ALTER COLUMN {col} TYPE JSON USING {col}::json"
                    )
                )
            except Exception:
                pass

    existing = _columns("analysis_requests")
    for col, type_ in [
        ("protocol_image_url", sa.String(1000)),
        ("protocol_slide_paths", sa.JSON()),
        ("protocol_slide_copy", sa.JSON()),
        ("legacy_protocol_image_path", sa.String(1000)),
        ("legacy_protocol_image_url", sa.String(1000)),
    ]:
        if col not in existing:
            op.add_column("analysis_requests", sa.Column(col, type_, nullable=True))
