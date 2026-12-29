"""v2.0.0 autonomous agent and adaptive hybrid infrastructure schema.

Idempotent upgrade safe for both fresh databases and existing v1.0.0 minimote.db files.

Revision ID: 0001_v2_agent_and_infra
Revises:
Create Date: 2026-12-29
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001_v2_agent_and_infra"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(insp: sa.Inspector, table_name: str) -> bool:
    return table_name in insp.get_table_names()


def _column_exists(insp: sa.Inspector, table_name: str, column_name: str) -> bool:
    if not _table_exists(insp, table_name):
        return False
    return any(col["name"] == column_name for col in insp.get_columns(table_name))


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)

    if _table_exists(insp, "summary_versions") and not _column_exists(
        insp, "summary_versions", "intelligence_json"
    ):
        with op.batch_alter_table("summary_versions") as batch_op:
            batch_op.add_column(sa.Column("intelligence_json", sa.Text(), nullable=True))

    if not _table_exists(insp, "calendar_connections"):
        op.create_table(
            "calendar_connections",
            sa.Column("id", sa.String(length=64), primary_key=True),
            sa.Column("workspace_id", sa.String(length=128), nullable=False),
            sa.Column("provider", sa.String(length=32), nullable=False),
            sa.Column("label", sa.String(length=256), nullable=False),
            sa.Column("account_email", sa.String(length=256), nullable=True),
            sa.Column("ics_url_vault_key", sa.String(length=128), nullable=True),
            sa.Column("oauth_token_vault_key", sa.String(length=128), nullable=True),
            sa.Column("sync_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("auto_join_default", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index(
            "ix_calendar_connections_workspace_id",
            "calendar_connections",
            ["workspace_id"],
        )

    if not _table_exists(insp, "scheduled_meetings"):
        op.create_table(
            "scheduled_meetings",
            sa.Column("id", sa.String(length=64), primary_key=True),
            sa.Column("workspace_id", sa.String(length=128), nullable=False),
            sa.Column(
                "calendar_connection_id",
                sa.String(length=64),
                sa.ForeignKey("calendar_connections.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("external_event_id", sa.String(length=256), nullable=True),
            sa.Column("title", sa.String(length=256), nullable=False),
            sa.Column("platform", sa.String(length=32), nullable=False),
            sa.Column("meeting_url", sa.Text(), nullable=False),
            sa.Column("passcode_vault_key", sa.String(length=128), nullable=True),
            sa.Column("scheduled_start", sa.DateTime(timezone=True), nullable=False),
            sa.Column("scheduled_end", sa.DateTime(timezone=True), nullable=True),
            sa.Column("join_lead_seconds", sa.Integer(), nullable=False, server_default="60"),
            sa.Column("agent_mode", sa.String(length=32), nullable=False, server_default="mode_a"),
            sa.Column("auto_join_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("auto_leave_empty_sec", sa.Integer(), nullable=False, server_default="180"),
            sa.Column("max_duration_min", sa.Integer(), nullable=False, server_default="120"),
            sa.Column("lobby_timeout_sec", sa.Integer(), nullable=False, server_default="600"),
            sa.Column("disclosure_message", sa.Text(), nullable=True),
            sa.Column("display_name", sa.String(length=128), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False),
            sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column(
                "meeting_id",
                sa.String(length=64),
                sa.ForeignKey("meetings.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_scheduled_meetings_workspace_id", "scheduled_meetings", ["workspace_id"])
        op.create_index(
            "ix_scheduled_meetings_external_event_id", "scheduled_meetings", ["external_event_id"]
        )
        op.create_index(
            "ix_scheduled_meetings_scheduled_start", "scheduled_meetings", ["scheduled_start"]
        )

    if not _table_exists(insp, "agent_sessions"):
        op.create_table(
            "agent_sessions",
            sa.Column("id", sa.String(length=64), primary_key=True),
            sa.Column("workspace_id", sa.String(length=128), nullable=False),
            sa.Column(
                "scheduled_meeting_id",
                sa.String(length=64),
                sa.ForeignKey("scheduled_meetings.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "meeting_id",
                sa.String(length=64),
                sa.ForeignKey("meetings.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("platform", sa.String(length=32), nullable=False),
            sa.Column("meeting_url", sa.Text(), nullable=False),
            sa.Column("state", sa.String(length=32), nullable=False),
            sa.Column("audio_source", sa.String(length=32), nullable=False),
            sa.Column("joined_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("chunks_captured", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("segments_transcribed", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("participant_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("leave_reason", sa.String(length=128), nullable=True),
            sa.Column("error_detail", sa.Text(), nullable=True),
            sa.Column("telemetry_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_agent_sessions_workspace_id", "agent_sessions", ["workspace_id"])

    if not _table_exists(insp, "briefing_docs"):
        op.create_table(
            "briefing_docs",
            sa.Column("id", sa.String(length=64), primary_key=True),
            sa.Column("workspace_id", sa.String(length=128), nullable=False),
            sa.Column(
                "scheduled_meeting_id",
                sa.String(length=64),
                sa.ForeignKey("scheduled_meetings.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("title", sa.String(length=256), nullable=False),
            sa.Column("content_text", sa.Text(), nullable=False, server_default=""),
            sa.Column("tags_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_briefing_docs_workspace_id", "briefing_docs", ["workspace_id"])

    if not _table_exists(insp, "cloud_consent_grants"):
        op.create_table(
            "cloud_consent_grants",
            sa.Column("id", sa.String(length=64), primary_key=True),
            sa.Column("workspace_id", sa.String(length=128), nullable=False),
            sa.Column("provider_id", sa.String(length=64), nullable=False),
            sa.Column("data_scope", sa.String(length=128), nullable=False),
            sa.Column("meeting_id", sa.String(length=64), nullable=True),
            sa.Column("granted_by", sa.String(length=128), nullable=False),
            sa.Column(
                "acknowledged_training_policy",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index(
            "ix_cloud_consent_grants_workspace_id", "cloud_consent_grants", ["workspace_id"]
        )
        op.create_index(
            "ix_cloud_consent_grants_provider_id", "cloud_consent_grants", ["provider_id"]
        )
        op.create_index(
            "ix_cloud_consent_grants_meeting_id", "cloud_consent_grants", ["meeting_id"]
        )

    if not _table_exists(insp, "hardware_benchmarks"):
        op.create_table(
            "hardware_benchmarks",
            sa.Column("id", sa.String(length=64), primary_key=True),
            sa.Column("workspace_id", sa.String(length=128), nullable=False),
            sa.Column("device_name", sa.String(length=256), nullable=False),
            sa.Column("model_id", sa.String(length=128), nullable=False),
            sa.Column("task_type", sa.String(length=32), nullable=False),
            sa.Column("tokens_per_sec", sa.Float(), nullable=True),
            sa.Column("realtime_factor", sa.Float(), nullable=True),
            sa.Column("peak_vram_mb", sa.Integer(), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index(
            "ix_hardware_benchmarks_workspace_id", "hardware_benchmarks", ["workspace_id"]
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for tbl in (
        "hardware_benchmarks",
        "cloud_consent_grants",
        "briefing_docs",
        "agent_sessions",
        "scheduled_meetings",
        "calendar_connections",
    ):
        if _table_exists(insp, tbl):
            op.drop_table(tbl)
    if _table_exists(insp, "summary_versions") and _column_exists(
        insp, "summary_versions", "intelligence_json"
    ):
        with op.batch_alter_table("summary_versions") as batch_op:
            batch_op.drop_column("intelligence_json")
