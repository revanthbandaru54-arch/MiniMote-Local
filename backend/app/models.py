from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Meeting(Base):
    __tablename__ = "meetings"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="Untitled Meeting")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="created")

    consent_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    consent_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consent_confirmed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)

    delete_audio_after_processing: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    audio_received: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    audio_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    audio_deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    current_transcript_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    current_summary_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    participants: Mapped[list["Participant"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan"
    )
    revisions: Mapped[list["TranscriptRevision"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan"
    )
    summaries: Mapped[list["SummaryVersion"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan"
    )
    tasks: Mapped[list["Task"]] = relationship(
        back_populates="meeting", cascade="all, delete-orphan"
    )


class Participant(Base):
    __tablename__ = "participants"
    __table_args__ = (
        UniqueConstraint("meeting_id", "speaker_label", name="uq_participant_meeting_speaker"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    meeting_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False
    )
    speaker_label: Mapped[str] = mapped_column(String(128), nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    role: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    meeting: Mapped["Meeting"] = relationship(back_populates="participants")


class TranscriptRevision(Base):
    __tablename__ = "transcript_revisions"
    __table_args__ = (
        UniqueConstraint("meeting_id", "version", name="uq_revision_meeting_version"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    meeting_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    edited_by: Mapped[str] = mapped_column(String(128), nullable=False)
    edit_reason: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    meeting: Mapped["Meeting"] = relationship(back_populates="revisions")
    segments: Mapped[list["TranscriptSegmentRow"]] = relationship(
        back_populates="revision",
        cascade="all, delete-orphan",
        order_by="TranscriptSegmentRow.order_index",
    )


class TranscriptSegmentRow(Base):
    __tablename__ = "transcript_segments"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    revision_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("transcript_revisions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    segment_key: Mapped[str] = mapped_column(String(64), nullable=False)
    order_index: Mapped[int] = mapped_column(Integer, nullable=False)
    speaker_label: Mapped[str] = mapped_column(String(128), nullable=False)
    start_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    end_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)

    revision: Mapped["TranscriptRevision"] = relationship(back_populates="segments")


class SummaryVersion(Base):
    __tablename__ = "summary_versions"
    __table_args__ = (
        UniqueConstraint("meeting_id", "version", name="uq_summary_meeting_version"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    meeting_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    transcript_revision_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("transcript_revisions.id", ondelete="SET NULL"),
        nullable=True,
    )
    executive_summary: Mapped[str] = mapped_column(Text, nullable=False)
    decisions_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    tasks_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    no_tasks_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    model_name: Mapped[str] = mapped_column(String(128), nullable=False)
    thinking_level: Mapped[str] = mapped_column(String(32), nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    token_usage_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    intelligence_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    meeting: Mapped["Meeting"] = relationship(back_populates="summaries")


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    meeting_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False
    )
    summary_version_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("summary_versions.id", ondelete="SET NULL"), nullable=True
    )
    transcript_revision_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("transcript_revisions.id", ondelete="SET NULL"), nullable=True
    )

    title: Mapped[str] = mapped_column(String(512), nullable=False)
    owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    deadline: Mapped[str | None] = mapped_column(String(128), nullable=True)
    deadline_confidence: Mapped[str] = mapped_column(String(32), nullable=False, default="none")
    needs_owner_input: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    needs_deadline_input: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    source_segment_ids_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    evidence_quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    grounding_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    grounding_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft")
    origin: Mapped[str] = mapped_column(String(32), nullable=False, default="ai_draft")
    ai_draft_snapshot_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    confirmed_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )

    meeting: Mapped["Meeting"] = relationship(back_populates="tasks")
    audit_events: Mapped[list["TaskAuditEvent"]] = relationship(
        back_populates="task",
        cascade="all, delete-orphan",
        order_by="TaskAuditEvent.created_at",
    )


class TaskAuditEvent(Base):
    __tablename__ = "task_audit_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tasks.id", ondelete="CASCADE"), index=True, nullable=False
    )
    meeting_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("meetings.id", ondelete="CASCADE"), index=True, nullable=False
    )
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    before_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    task: Mapped["Task"] = relationship(back_populates="audit_events")


class PrivacyAuditEvent(Base):
    """Non-PII compliance log retained even after meeting content is purged."""

    __tablename__ = "privacy_audit_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    meeting_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    workspace_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


# ---------------------------------------------------------------------------
# v2.0.0: Autonomous Meeting Agent & Adaptive Hybrid Infrastructure Models
# ---------------------------------------------------------------------------
class CalendarConnection(Base):
    __tablename__ = "calendar_connections"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)  # google_oauth | ics_url
    label: Mapped[str] = mapped_column(String(256), nullable=False)
    account_email: Mapped[str | None] = mapped_column(String(256), nullable=True)
    ics_url_vault_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    oauth_token_vault_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    sync_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    auto_join_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class ScheduledMeeting(Base):
    __tablename__ = "scheduled_meetings"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    calendar_connection_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("calendar_connections.id", ondelete="SET NULL"),
        nullable=True,
    )
    external_event_id: Mapped[str | None] = mapped_column(String(256), index=True, nullable=True)
    title: Mapped[str] = mapped_column(String(256), nullable=False, default="Scheduled Meeting")
    platform: Mapped[str] = mapped_column(String(32), nullable=False, default="google_meet")
    meeting_url: Mapped[str] = mapped_column(Text, nullable=False)
    passcode_vault_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    scheduled_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True, nullable=False)
    scheduled_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    join_lead_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    agent_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="mode_a")
    auto_join_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    auto_leave_empty_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=180)
    max_duration_min: Mapped[int] = mapped_column(Integer, nullable=False, default=120)
    lobby_timeout_sec: Mapped[int] = mapped_column(Integer, nullable=False, default=600)
    disclosure_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    display_name: Mapped[str] = mapped_column(
        String(128), nullable=False, default="MiniMote AI Assistant"
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="scheduled")
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    meeting_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("meetings.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class AgentSession(Base):
    __tablename__ = "agent_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    scheduled_meeting_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("scheduled_meetings.id", ondelete="SET NULL"), nullable=True
    )
    meeting_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("meetings.id", ondelete="SET NULL"), nullable=True
    )
    platform: Mapped[str] = mapped_column(String(32), nullable=False, default="google_meet")
    meeting_url: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(String(32), nullable=False, default="idle")
    audio_source: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    joined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    chunks_captured: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    segments_transcribed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    participant_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    leave_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    telemetry_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class BriefingDoc(Base):
    __tablename__ = "briefing_docs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    scheduled_meeting_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("scheduled_meetings.id", ondelete="CASCADE"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    content_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tags_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class CloudConsentGrant(Base):
    __tablename__ = "cloud_consent_grants"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    provider_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    data_scope: Mapped[str] = mapped_column(
        String(128), nullable=False, default="transcript_only"
    )
    meeting_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    granted_by: Mapped[str] = mapped_column(String(128), nullable=False, default="local-user")
    acknowledged_training_policy: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class HardwareBenchmark(Base):
    __tablename__ = "hardware_benchmarks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    device_name: Mapped[str] = mapped_column(String(256), nullable=False)
    model_id: Mapped[str] = mapped_column(String(128), nullable=False)
    task_type: Mapped[str] = mapped_column(String(32), nullable=False)  # asr | llm
    tokens_per_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    realtime_factor: Mapped[float | None] = mapped_column(Float, nullable=True)
    peak_vram_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
