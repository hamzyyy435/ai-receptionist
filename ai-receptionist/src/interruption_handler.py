"""Interruption + frustration tracking.

The agent calls `session.interrupt()` directly inside `on_user_speech_started` for
hard barge-in. This module owns the *soft* state we keep across turns:

  * how many times the caller has repeated a substantially identical question
  * whether frustration / "human" keywords have appeared
  * whether tool calls have failed consecutively

That state drives the auto-escalation decision in `assistant.py`.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from src.config import settings

# Keywords that trigger an immediate transfer regardless of repetition count.
# Multilingual on purpose — Urdu / Arabic / Hindi variants included.
_HUMAN_KEYWORDS = (
    # English
    "human",
    "agent",
    "person",
    "real person",
    "manager",
    "representative",
    "live agent",
    "speak to someone",
    # Urdu / Hindi (Roman + script)
    "insaan",
    "banda",
    "manager se",
    "इंसान",
    "मैनेजर",
    "एजेंट",
    "انسان",
    "مینیجر",
    # Arabic
    "إنسان",
    "موظف",
    "مدير",
)

_FRUSTRATION_KEYWORDS = (
    "useless",
    "stupid",
    "this is bad",
    "don't understand",
    "doesn't understand",
    "doesnt understand",
    "this isn't working",
    "this is not working",
    "frustrated",
    "tired of this",
    "بے کار",
    "بیکار",
    "بکواس",
    "غبی",
    "बेकार",
    "बकवास",
    "غير مفيد",
    "غبي",
)


@dataclass
class InterruptionState:
    """Per-call state. One instance lives on the `ReceptionistAgent`."""

    repeat_tracker: dict[str, int] = field(default_factory=dict)
    consecutive_tool_failures: int = 0
    last_user_utterance: str = ""
    last_user_utterance_at: float = 0.0
    call_started_at: float = field(default_factory=time.monotonic)

    # ------------------------------------------------------------------
    def record_utterance(self, text: str) -> None:
        normalized = _normalize(text)
        if not normalized:
            return
        # Find an existing bucket that's >= 0.75 similar; otherwise create one.
        matched_key: str | None = None
        for key in self.repeat_tracker:
            if SequenceMatcher(None, key, normalized).ratio() >= 0.75:
                matched_key = key
                break
        if matched_key is None:
            self.repeat_tracker[normalized] = 1
        else:
            self.repeat_tracker[matched_key] += 1
        self.last_user_utterance = text
        self.last_user_utterance_at = time.monotonic()

    # ------------------------------------------------------------------
    def record_tool_outcome(self, *, success: bool) -> None:
        if success:
            self.consecutive_tool_failures = 0
        else:
            self.consecutive_tool_failures += 1

    # ------------------------------------------------------------------
    def call_duration_seconds(self) -> float:
        return time.monotonic() - self.call_started_at

    # ------------------------------------------------------------------
    def should_escalate(self, text: str) -> tuple[bool, str]:
        """Return (escalate_now, reason)."""
        lowered = text.lower()
        for kw in _HUMAN_KEYWORDS:
            if kw.lower() in lowered:
                return True, f"caller_explicit_request:{kw}"

        for kw in _FRUSTRATION_KEYWORDS:
            if kw.lower() in lowered:
                return True, f"caller_frustration:{kw}"

        max_repeats = max(self.repeat_tracker.values(), default=0)
        if max_repeats >= settings.max_repeat_questions_before_escalation:
            return True, f"repeated_question_x{max_repeats}"

        if self.consecutive_tool_failures >= 2:
            return True, f"consecutive_tool_failures_x{self.consecutive_tool_failures}"

        if self.call_duration_seconds() > 480:  # 8 minutes
            return True, "call_duration_exceeded_8min"

        return False, ""


# ---- helpers ---------------------------------------------------------


_WS_RE = re.compile(r"\s+")
_PUNCT_RE = re.compile(r"[^\w\s\u0600-\u06FF\u0900-\u097F]")  # keep Arabic + Devanagari


def _normalize(text: str) -> str:
    text = text.strip().lower()
    text = _PUNCT_RE.sub(" ", text)
    text = _WS_RE.sub(" ", text)
    return text.strip()


__all__ = ["InterruptionState"]
