"""Smart TTS router: Cartesia Sonic-2 for short utterances, ElevenLabs Turbo v2.5 for long.

Both providers are configured with the **same cloned voice persona** (separate voice
clones uploaded to each provider's dashboard from the same 2-3 min of clean audio).
Voice IDs come from `CARTESIA_VOICE_ID` and `ELEVENLABS_VOICE_ID`.

Routing rule (from spec):
  * < 8 words  → Cartesia (fast, sub-80ms first audio)
  * >= 8 words → ElevenLabs (higher quality, streaming PCM at 24 kHz)

Routing is applied to non-streaming `synthesize()` calls (used by `session.say()`).
For LLM-streamed text the SmartTTS uses ElevenLabs as the streaming backend, which is
the higher-quality choice for multi-sentence agent responses anyway.
"""

from __future__ import annotations

import contextlib
from typing import Any

from livekit.agents import tts
from livekit.plugins import cartesia, elevenlabs

from src.config import settings
from src.language_detector import TTS_LANG_CODE, normalize_language
from src.observability import logger


class SmartTTS(tts.TTS):
    """Routing TTS that delegates between Cartesia (fast) and ElevenLabs (quality).

    Implements the `tts.TTS` interface so it can be plugged directly into
    `AgentSession(tts=SmartTTS(language))`.
    """

    def __init__(self, language: str = "en", threshold_words: int | None = None) -> None:
        # Use ElevenLabs output format characteristics as the canonical caps;
        # Cartesia is also configured for 24 kHz / mono so they're interchangeable
        # from the room's perspective.
        super().__init__(
            capabilities=tts.TTSCapabilities(streaming=True),
            sample_rate=24_000,
            num_channels=1,
        )
        self._language = normalize_language(language)
        self._threshold = threshold_words or settings.tts_speed_threshold_words
        self._fast = self._build_cartesia(self._language)
        self._quality = self._build_elevenlabs(self._language)

    # -- public switch --------------------------------------------------

    @property
    def language(self) -> str:
        return self._language

    def update_language(self, language: str) -> None:
        """Swap voices when the caller switches language mid-call.

        We rebuild the underlying plugin TTS instances rather than mutating internal
        state — both Cartesia and ElevenLabs plugins do most config at construction.
        """
        new_lang = normalize_language(language)
        if new_lang == self._language:
            return
        logger.info("SmartTTS language %s → %s", self._language, new_lang)
        self._language = new_lang
        self._fast = self._build_cartesia(new_lang)
        self._quality = self._build_elevenlabs(new_lang)

    # -- tts.TTS interface ---------------------------------------------

    def synthesize(self, text: str, *, conn_options: Any | None = None) -> Any:
        engine = self._choose(text)
        return (
            engine.synthesize(text, conn_options=conn_options)
            if conn_options
            else engine.synthesize(text)
        )

    def stream(self, *, conn_options: Any | None = None) -> Any:
        # Streaming text (LLM token stream) → ElevenLabs by default.
        return (
            self._quality.stream(conn_options=conn_options)
            if conn_options
            else self._quality.stream()
        )

    async def aclose(self) -> None:
        for engine in (self._fast, self._quality):
            close = getattr(engine, "aclose", None)
            if close is not None:
                with contextlib.suppress(Exception):
                    await close()

    # -- internals ------------------------------------------------------

    def _choose(self, text: str) -> tts.TTS:
        words = len(text.strip().split())
        if words < self._threshold:
            return self._fast
        return self._quality

    @staticmethod
    def _build_cartesia(language: str) -> tts.TTS:
        return cartesia.TTS(
            model="sonic-2",
            language=TTS_LANG_CODE[language],
            voice=settings.cartesia_voice_id or "default",
            speed=0.95,
        )

    @staticmethod
    def _build_elevenlabs(language: str) -> tts.TTS:
        # ElevenLabs plugin signature mirrors the v1.x livekit-plugins-elevenlabs API.
        return elevenlabs.TTS(
            voice_id=settings.elevenlabs_voice_id or "default",
            model="eleven_turbo_v2_5",
            language=TTS_LANG_CODE[language],
            streaming_latency=3,
        )


__all__ = ["SmartTTS"]
