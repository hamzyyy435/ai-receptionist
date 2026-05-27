"""Tests for SmartTTS routing logic.

We mock the underlying Cartesia / ElevenLabs TTS classes so no API keys are needed.
The router itself is pure word-count math + a thin proxy, so test surface is small.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest


@pytest.fixture
def smart_tts():
    """Build a SmartTTS with the underlying engines mocked."""
    fake_fast = MagicMock(name="cartesia-fast")
    fake_fast.synthesize = MagicMock(return_value="fast-result")

    fake_quality = MagicMock(name="elevenlabs-quality")
    fake_quality.synthesize = MagicMock(return_value="quality-result")
    fake_quality.stream = MagicMock(return_value="quality-stream")

    with (
        patch("src.tts_router.cartesia.TTS", return_value=fake_fast) as _,
        patch("src.tts_router.elevenlabs.TTS", return_value=fake_quality) as _,
    ):
        from src.tts_router import SmartTTS

        tts = SmartTTS(language="en", threshold_words=8)
        tts._fast = fake_fast  # ensure tests see our mocks even if __init__ rebuilt
        tts._quality = fake_quality
        yield tts, fake_fast, fake_quality


def test_short_text_routes_to_cartesia(smart_tts):
    tts, fast, quality = smart_tts
    tts.synthesize("Sure, one moment.")
    fast.synthesize.assert_called_once()
    quality.synthesize.assert_not_called()


def test_long_text_routes_to_elevenlabs(smart_tts):
    tts, fast, quality = smart_tts
    tts.synthesize("I'd love to help you book an appointment for next Tuesday morning if possible.")
    quality.synthesize.assert_called_once()
    fast.synthesize.assert_not_called()


def test_exact_threshold_words_routes_to_quality(smart_tts):
    tts, _fast, quality = smart_tts
    # threshold=8; exactly 8 words → quality
    tts.synthesize("one two three four five six seven eight")
    quality.synthesize.assert_called_once()


def test_seven_words_routes_to_fast(smart_tts):
    tts, fast, _quality = smart_tts
    tts.synthesize("one two three four five six seven")
    fast.synthesize.assert_called_once()


def test_streaming_uses_quality_engine(smart_tts):
    tts, _fast, quality = smart_tts
    tts.stream()
    quality.stream.assert_called_once()


def test_update_language_rebuilds_engines():
    with (
        patch("src.tts_router.cartesia.TTS") as mock_cartesia,
        patch("src.tts_router.elevenlabs.TTS") as mock_elevenlabs,
    ):
        from src.tts_router import SmartTTS

        tts = SmartTTS(language="en")
        assert tts.language == "en"

        # initial construction = 1 call each
        assert mock_cartesia.call_count == 1
        assert mock_elevenlabs.call_count == 1

        tts.update_language("ur")
        assert tts.language == "ur"
        assert mock_cartesia.call_count == 2
        assert mock_elevenlabs.call_count == 2


def test_update_language_is_idempotent():
    with (
        patch("src.tts_router.cartesia.TTS") as mock_cartesia,
        patch("src.tts_router.elevenlabs.TTS") as mock_elevenlabs,
    ):
        from src.tts_router import SmartTTS

        tts = SmartTTS(language="en")
        tts.update_language("en")
        # No rebuild for same language
        assert mock_cartesia.call_count == 1
        assert mock_elevenlabs.call_count == 1


def test_unsupported_language_falls_back_to_default():
    with (
        patch("src.tts_router.cartesia.TTS"),
        patch("src.tts_router.elevenlabs.TTS"),
    ):
        from src.tts_router import SmartTTS

        tts = SmartTTS(language="fr")
        assert tts.language == "en"
