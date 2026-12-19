"""Canonical event type definitions for agent streaming."""

from __future__ import annotations

from enum import Enum


class _StringEnum(str, Enum):
    """Python 3.10-compatible string enum base."""


class AgentStreamEventType(_StringEnum):
    STATUS = "status"
    ACTION_MESSAGE = "action_message"
    TEXT = "text"
    # The reply gives a phone number: the UI asks the user to check it (#514).
    CHECK_NUMBERS = "check_numbers"
    SCHEMES_UPDATE = "schemes_update"
    SCHEMES = "schemes"
    FOLLOWUPS = "followups"
    DONE = "done"
    ERROR = "error"


class StatusPhase(_StringEnum):
    MESSAGE_START = "message_start"
    TOOL_COMPLETED = "tool_completed"
    SESSION_STARTED = "session_started"
    STARTED = "started"


__all__ = ["AgentStreamEventType", "StatusPhase"]
