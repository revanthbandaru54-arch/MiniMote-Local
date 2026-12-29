# ADR-0011: Windows DPAPI Secret Vault & Idempotent Alembic Migrations

- **Status**: Accepted (2026-12-29)
- **Context**: v2.0.0 stores multi-provider API keys (Gemini, OpenAI, Groq, Cerebras), Google OAuth2 refresh tokens, private `.ics` feed URLs, and meeting passcodes alongside 6 new SQLite tables and `summary_versions.intelligence_json`. Storing secrets in plaintext `settings.json` or `localStorage` is unsafe; `Base.metadata.create_all()` alone cannot add columns to existing v1.0.0 databases.
- **Decision**:
  1. Persist all sensitive secrets in `%LOCALAPPDATA%\MiniMote\vault.bin` encrypted with Win32 DPAPI (`crypt32.dll!CryptProtectData` / `CryptUnprotectData`), bound to the current Windows user account with zero extra Python C dependencies.
  2. Adopt **Alembic** (`backend/alembic/versions/0001_v2_agent_and_infra.py`) with idempotent schema inspection plus an automatic startup `_ensure_v2_columns` check in `database.py` so existing v1.0.0 `minimote.db` files upgrade safely with zero data loss.
- **Consequences**: Zero plaintext secrets on disk or in git, zero SQLCipher native-build burden, and seamless v1 → v2 upgrades.
