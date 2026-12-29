"""Abstract platform adapter interface for autonomous meeting agents."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable


@dataclass
class AdapterState:
    state: str  # launching | joining | in_lobby | recording | leaving | ended | failed
    participant_count: int = 0
    audio_source: str = "unknown"
    error_detail: str | None = None
    leave_reason: str | None = None


class MeetingPlatformAdapter(ABC):
    """Contract implemented by Google Meet (Stage 5) and future Zoom/Teams (Stage 8) adapters."""

    platform: str = "unknown"

    @abstractmethod
    def join(
        self,
        meeting_url: str,
        *,
        display_name: str,
        disclosure_message: str | None,
        on_audio_chunk: Callable[[bytes, str, int, float], None],
        on_state: Callable[[AdapterState], None],
        stop_check: Callable[[], bool],
        lobby_timeout_sec: int = 600,
        empty_leave_sec: int = 180,
        max_duration_min: int = 120,
        headless: bool = False,
    ) -> AdapterState:
        """Join meeting, capture isolated audio chunks until leave/end, return final state."""

    @abstractmethod
    def leave(self) -> None:
        """Request graceful leave from the active meeting."""

    @abstractmethod
    def cleanup(self) -> None:
        """Guarantee browser and audio capture teardown."""
