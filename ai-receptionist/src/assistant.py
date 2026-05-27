"""`ReceptionistAgent` — the LiveKit Agent that drives every call.

Responsibilities:
  * Hold the language-aware system prompt + tools
  * Speak the greeting in `on_enter()` (sub-500 ms target)
  * Forward user-speech-started events into `session.interrupt()` (no talking over caller)
  * Track soft escalation signals via `InterruptionState`
  * Swap system prompt + TTS voice mid-call on language change
"""

from __future__ import annotations

from typing import Any

from livekit.agents import Agent

from src.config import settings
from src.interruption_handler import InterruptionState
from src.language_detector import greeting_for, load_prompt, normalize_language
from src.observability import logger
from src.tools import get_tools
from src.tts_router import SmartTTS


def build_system_prompt(caller_data: dict[str, Any], language: str) -> str:
    """Assemble the language-specific system prompt + base behavioral rules.

    The base rules from `prompts/base_prompt.py` are appended to the per-language
    prompt so behavior contracts (filler-before-tool, contractions, < 15 word
    sentences) are identical across languages.
    """
    from prompts.base_prompt import BASE_RULES  # local import to avoid circular

    language = normalize_language(language)
    per_lang = load_prompt(language)

    caller_context_lines: list[str] = []
    if caller_data.get("found"):
        name = caller_data.get("name") or "the caller"
        count = caller_data.get("call_count") or 0
        last_intent = caller_data.get("last_intent") or "—"
        caller_context_lines.append(
            f"CALLER HISTORY: returning caller '{name}', {count} prior calls, "
            f"last topic: {last_intent}."
        )
        caller_context_lines.append("Greet them by name once, do NOT explain how you know them.")
    else:
        caller_context_lines.append("CALLER HISTORY: first-time caller, no history on file.")

    business_block = (
        f"BUSINESS: {settings.business_name}\n"
        f"YOUR NAME: {settings.receptionist_name}\n"
        f"TIMEZONE: {settings.timezone}\n"
        f"LANGUAGE: {language}\n"
    )

    return "\n\n".join(
        [
            business_block,
            BASE_RULES,
            per_lang,
            "\n".join(caller_context_lines),
        ]
    )


class ReceptionistAgent(Agent):
    """Per-call agent. One instance lives for the duration of the call."""

    def __init__(self, *, caller_data: dict[str, Any], language: str):
        self.caller_data = caller_data
        self.language = normalize_language(language)
        self.state = InterruptionState()
        super().__init__(
            instructions=build_system_prompt(caller_data, self.language),
            tools=get_tools(),
        )

    # -- LiveKit Agent lifecycle ---------------------------------------

    async def on_enter(self) -> None:
        """First thing the caller hears. Must speak within ~500 ms of call connect."""
        caller_name = self.caller_data.get("name")
        greeting = greeting_for(self.language, caller_name)
        # allow_interruptions=True so the caller can barge in immediately
        await self.session.say(greeting, allow_interruptions=True)

    async def on_exit(self) -> None:
        logger.info("ReceptionistAgent exiting (call ended)")

    # -- Hooks invoked from agent.entrypoint via session.on(...) -------

    async def on_user_speech_started(self) -> None:
        """Hard barge-in: cancel any in-flight TTS the instant the caller speaks.

        Spec calls this out as non-negotiable — missing this is the #1 cause of
        a robotic experience.
        """
        try:
            self.session.interrupt()
        except Exception as exc:
            logger.warning("session.interrupt() failed: %s", exc)

    async def on_user_turn_completed(self, chat_ctx: Any, new_message: Any) -> None:
        """Called by the session after the user's STT finalises.

        We piggy-back to:
          1. update repetition / frustration tracker
          2. trigger an auto-escalation if thresholds are crossed
          3. detect language switches mid-call
        """
        text = _extract_text(new_message)
        if not text:
            return
        self.state.record_utterance(text)

        # Detect language switch (Deepgram populates `language` on the alternative).
        detected_lang = _extract_language(new_message)
        if detected_lang:
            normalized = normalize_language(detected_lang)
            if normalized != self.language:
                await self.on_language_changed(normalized)

        # Auto-escalation: keyword / frustration / repetition / call duration
        escalate, reason = self.state.should_escalate(text)
        if escalate:
            logger.info("Auto-escalation triggered: %s", reason)
            await self.session.generate_reply(
                instructions=(
                    "The caller needs a human now. Say one short sentence to confirm "
                    "you're connecting them, then immediately call transfer_to_human "
                    f"with reason='{reason}'. Do NOT apologize repeatedly."
                ),
            )

    async def on_language_changed(self, language: str) -> None:
        """Swap the system prompt and TTS voice mid-call."""
        language = normalize_language(language)
        if language == self.language:
            return
        logger.info("Language changed: %s → %s", self.language, language)
        self.language = language

        # Update system prompt
        new_instructions = build_system_prompt(self.caller_data, language)
        try:
            self.update_instructions(new_instructions)  # type: ignore[attr-defined]
        except AttributeError:
            # Some livekit-agents versions expose this differently — set attr directly.
            self.instructions = new_instructions  # type: ignore[attr-defined]

        # Update TTS voice
        tts = getattr(self.session, "tts", None)
        if isinstance(tts, SmartTTS):
            tts.update_language(language)

    # -- helpers --------------------------------------------------------

    def attach_to_session_userdata(self) -> None:
        """Expose InterruptionState on the session userdata dict for tools to access."""
        ud = self.session.userdata if hasattr(self.session, "userdata") else None
        if isinstance(ud, dict):
            ud["interruption_state"] = self.state
            ud["language"] = self.language


# ---------------------------------------------------------------------
# Loose helpers — defensive against shape changes in livekit-agents v1.x
# ---------------------------------------------------------------------


def _extract_text(msg: Any) -> str:
    if msg is None:
        return ""
    for attr in ("content", "text"):
        val = getattr(msg, attr, None)
        if isinstance(val, str) and val.strip():
            return val
        if isinstance(val, list) and val:
            first = val[0]
            if isinstance(first, str):
                return first
            inner = getattr(first, "text", None) or getattr(first, "content", None)
            if isinstance(inner, str):
                return inner
    if isinstance(msg, str):
        return msg
    return ""


def _extract_language(msg: Any) -> str | None:
    if msg is None:
        return None
    for attr in ("language", "detected_language", "lang"):
        val = getattr(msg, attr, None)
        if isinstance(val, str) and val:
            return val
    return None


__all__ = ["ReceptionistAgent", "build_system_prompt"]
