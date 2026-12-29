"""Stage 1 tests: Windows DPAPI secret vault, log redaction, and idempotent v2 migrations."""

from __future__ import annotations

import sqlite3
import sys

from sqlalchemy import create_engine, inspect

from app.database import dispose_engines, init_db, run_alembic_migrations
from app.logging_config import redact_value
from app.services.secret_vault import SecretVault, mask_secret


def test_secret_vault_roundtrip_and_encrypted_disk(tmp_path, monkeypatch):
    monkeypatch.setenv("MINIMOTE_DESKTOP", "1")
    monkeypatch.setenv("MINIMOTE_DATA_DIR", str(tmp_path))

    vault = SecretVault()
    secret_val = "sk-test-super-secret-value-123456"
    vault.set_secret("provider_key_openai", secret_val)

    assert vault.has_secret("provider_key_openai") is True
    assert vault.get_secret("provider_key_openai") == secret_val
    assert vault.get_masked("provider_key_openai") == "sk-t...3456"
    assert vault.list_keys() == ["provider_key_openai"]

    if sys.platform == "win32":
        vault_file = tmp_path / "vault.bin"
        assert vault_file.is_file()
        raw_bytes = vault_file.read_bytes()
        assert secret_val.encode("utf-8") not in raw_bytes

    assert vault.delete_secret("provider_key_openai") is True
    assert vault.get_secret("provider_key_openai") is None
    assert vault.delete_secret("missing_key") is False


def test_mask_secret_edge_cases():
    assert mask_secret(None) is None
    assert mask_secret("") is None
    assert mask_secret("short") == "*****"
    assert mask_secret("gsk_abcdef123456") == "gsk_...3456"


def test_log_redaction_covers_v2_sensitive_keys():
    sample = {
        "openai_api_key": "sk-123",
        "groq_api_key": "gsk_456",
        "cerebras_api_key": "csk-789",
        "refresh_token": "rt_abc",
        "meeting_passcode": "987654",
        "ics_url": "https://example.com/private.ics",
        "safe_field": "ok",
    }
    redacted = redact_value(None, sample)
    for k in (
        "openai_api_key",
        "groq_api_key",
        "cerebras_api_key",
        "refresh_token",
        "meeting_passcode",
        "ics_url",
    ):
        assert redacted[k] == "[REDACTED]"
    assert redacted["safe_field"] == "ok"


def test_v1_sqlite_db_upgrades_idempotently_with_data_preserved(tmp_path):
    db_file = tmp_path / "legacy_v1.db"
    db_url = f"sqlite:///{db_file.as_posix()}"

    # Simulate an existing v1.0.0 schema WITHOUT intelligence_json or v2 tables
    conn = sqlite3.connect(db_file)
    conn.execute(
        """
        CREATE TABLE meetings (
            id VARCHAR(64) PRIMARY KEY,
            workspace_id VARCHAR(128) NOT NULL,
            created_by VARCHAR(128) NOT NULL,
            title VARCHAR(256) NOT NULL,
            status VARCHAR(32) NOT NULL,
            consent_confirmed BOOLEAN NOT NULL DEFAULT 0,
            consent_confirmed_at DATETIME,
            consent_confirmed_by VARCHAR(128),
            delete_audio_after_processing BOOLEAN NOT NULL DEFAULT 1,
            audio_received BOOLEAN NOT NULL DEFAULT 0,
            audio_deleted BOOLEAN NOT NULL DEFAULT 0,
            audio_deleted_at DATETIME,
            current_transcript_version INTEGER NOT NULL DEFAULT 0,
            current_summary_version INTEGER NOT NULL DEFAULT 0,
            purged_at DATETIME,
            created_at DATETIME NOT NULL,
            updated_at DATETIME NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE summary_versions (
            id VARCHAR(64) PRIMARY KEY,
            meeting_id VARCHAR(64) NOT NULL,
            version INTEGER NOT NULL,
            transcript_revision_id VARCHAR(64),
            executive_summary TEXT NOT NULL,
            decisions_json TEXT NOT NULL,
            tasks_required BOOLEAN NOT NULL,
            no_tasks_reason TEXT,
            model_name VARCHAR(128) NOT NULL,
            thinking_level VARCHAR(32) NOT NULL,
            latency_ms INTEGER,
            token_usage_json TEXT,
            created_at DATETIME NOT NULL
        )
        """
    )
    conn.execute(
        "INSERT INTO summary_versions VALUES ('sum-1','mtg-1',1,NULL,'Old summary','[]',0,NULL,'local:qwen','local',100,NULL,'2026-12-01T00:00:00')"
    )
    conn.commit()
    conn.close()

    # Run init_db (should upgrade without failing)
    init_db(db_url)
    # Run Alembic upgrade idempotently on top
    migrated = run_alembic_migrations(db_url)
    assert migrated is True

    engine = create_engine(db_url)
    insp = inspect(engine)
    cols = {c["name"] for c in insp.get_columns("summary_versions")}
    assert "intelligence_json" in cols

    tables = set(insp.get_table_names())
    for required in (
        "calendar_connections",
        "scheduled_meetings",
        "agent_sessions",
        "briefing_docs",
        "cloud_consent_grants",
        "hardware_benchmarks",
    ):
        assert required in tables

    with engine.connect() as c:
        row = c.exec_driver_sql(
            "SELECT executive_summary, intelligence_json FROM summary_versions WHERE id='sum-1'"
        ).fetchone()
    assert row is not None
    assert row[0] == "Old summary"
    assert row[1] is None

    engine.dispose()
    dispose_engines()
