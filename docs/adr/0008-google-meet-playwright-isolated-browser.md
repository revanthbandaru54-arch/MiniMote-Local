# ADR-0008: Google Meet Autonomous Joining via Playwright & Installed Edge/Chrome

- **Status**: Accepted (2026-12-29)
- **Context**: Google Meet Media API v2 was deprecated on Oct 28, 2026 and permanently shuts down on Jan 15, 2027 (closed to new signups). Google Meet REST API v2 only covers spaces and post-call artifacts, not live real-time audio streams for third-party local apps.
- **Decision**: Drive the user's already-installed **Microsoft Edge** (`channel="msedge"`) or **Google Chrome** (`channel="chrome"`) via **Playwright** with an isolated persistent profile at `%LOCALAPPDATA%\MiniMote\agent_browser\`. Provide both a 1-click *"Sign In to Meeting Browser"* window for authenticated calls and a Guest Join fallback identifying clearly as `"MiniMote AI Assistant"` with mic/cam muted and optional 1-line chat disclosure.
- **Consequences**: Zero bundled 200 MB Chromium binary; respects lobby/waiting rooms and never bypasses CAPTCHAs or platform access controls; DOM changes are isolated to versioned `backend/app/services/agent/meet_selectors.json`.
