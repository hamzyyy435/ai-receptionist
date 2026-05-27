"""Tests for the per-call state machine + prompt assembly.

We avoid instantiating the full `ReceptionistAgent` (which constructs LiveKit
plugin instances) and instead exercise:
  * `InterruptionState` — repeat / frustration / failure escalation logic
  * `normalize_language`, `greeting_for`, `load_prompt`
  * `build_system_prompt` — assembles base rules + per-language + caller block
"""

from __future__ import annotations

import time

import pytest

from src.assistant import build_system_prompt
from src.interruption_handler import InterruptionState
from src.language_detector import greeting_for, load_prompt, normalize_language

# ---------------------------------------------------------------------
# InterruptionState
# ---------------------------------------------------------------------


def test_human_keyword_triggers_escalation():
    state = InterruptionState()
    escalate, reason = state.should_escalate("Can I speak to a manager please")
    assert escalate is True
    assert "manager" in reason


def test_frustration_keyword_triggers_escalation():
    state = InterruptionState()
    state.record_utterance("this is useless I'm frustrated")
    escalate, reason = state.should_escalate("this is useless I'm frustrated")
    assert escalate is True
    assert "frustration" in reason


def test_repeat_threshold_triggers_escalation():
    state = InterruptionState()
    for _ in range(3):
        state.record_utterance("what are your hours?")
    # After 3 repeats of the same question we escalate on the next ask.
    escalate, reason = state.should_escalate("what are your hours?")
    assert escalate is True
    assert "repeated" in reason


def test_similar_questions_count_as_repeats():
    state = InterruptionState()
    state.record_utterance("what are your hours?")
    state.record_utterance("what are your hours please?")
    state.record_utterance("what are your hours today?")
    # All three are >0.75 similar — should count as 3 repeats of the same key.
    assert max(state.repeat_tracker.values()) == 3


def test_consecutive_tool_failures_trigger_escalation():
    state = InterruptionState()
    state.record_tool_outcome(success=False)
    state.record_tool_outcome(success=False)
    escalate, reason = state.should_escalate("what now")
    assert escalate is True
    assert "tool_failures" in reason


def test_tool_success_resets_failure_counter():
    state = InterruptionState()
    state.record_tool_outcome(success=False)
    state.record_tool_outcome(success=False)
    state.record_tool_outcome(success=True)
    assert state.consecutive_tool_failures == 0


def test_long_call_triggers_escalation(monkeypatch):
    state = InterruptionState()
    # Force call duration to look like > 8 minutes
    state.call_started_at = time.monotonic() - 500
    escalate, reason = state.should_escalate("hi")
    assert escalate is True
    assert "duration" in reason


def test_no_escalation_on_normal_chat():
    state = InterruptionState()
    state.record_utterance("hi I'd like to book an appointment")
    escalate, _ = state.should_escalate("hi I'd like to book an appointment")
    assert escalate is False


# ---------------------------------------------------------------------
# Language detection + prompts
# ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("en", "en"),
        ("en-US", "en"),
        ("EN_GB", "en"),
        ("ur", "ur"),
        ("ar-EG", "ar"),
        ("hi-IN", "hi"),
        ("fr", "en"),  # unsupported → default
        ("", "en"),
        (None, "en"),
    ],
)
def test_normalize_language(raw, expected):
    assert normalize_language(raw) == expected


@pytest.mark.parametrize("lang", ["en", "ur", "ar", "hi"])
def test_load_prompt_files_exist(lang):
    text = load_prompt(lang)
    assert text  # non-empty
    assert len(text) > 100


def test_greeting_includes_caller_name():
    g = greeting_for("en", caller_name="Ali")
    assert "Ali" in g


def test_greeting_in_urdu_uses_urdu_script():
    g = greeting_for("ur")
    # at least one Arabic-block character (covers Urdu)
    assert any("\u0600" <= ch <= "\u06ff" for ch in g)


def test_greeting_in_arabic_uses_arabic_script():
    g = greeting_for("ar")
    assert any("\u0600" <= ch <= "\u06ff" for ch in g)


def test_greeting_in_hindi_uses_devanagari():
    g = greeting_for("hi")
    assert any("\u0900" <= ch <= "\u097f" for ch in g)


# ---------------------------------------------------------------------
# System prompt assembly
# ---------------------------------------------------------------------


def test_system_prompt_contains_business_name():
    prompt = build_system_prompt({"found": False}, "en")
    assert "Acme Clinic" in prompt
    assert "Sara" in prompt


def test_system_prompt_returning_caller_block():
    caller = {
        "found": True,
        "name": "Ali",
        "call_count": 4,
        "last_intent": "book appointment",
    }
    prompt = build_system_prompt(caller, "en")
    assert "Ali" in prompt
    assert "4 prior calls" in prompt or "4" in prompt


def test_system_prompt_includes_base_rules():
    prompt = build_system_prompt({}, "en")
    # Core non-negotiable behaviors
    assert "MAXIMUM 15 words" in prompt
    assert "filler" in prompt.lower()
    assert "transfer_to_human" in prompt


def test_system_prompt_switches_language():
    prompt_en = build_system_prompt({}, "en")
    prompt_ur = build_system_prompt({}, "ur")
    assert prompt_en != prompt_ur
    # Urdu prompt must include Urdu script
    assert any("\u0600" <= ch <= "\u06ff" for ch in prompt_ur)
