"""Language detection and per-language prompt / TTS routing helpers.

Deepgram Nova-3 returns an IETF-ish language code (e.g. "en", "en-US", "ur", "ar", "hi").
We collapse those into the four supported buckets and use them to:
  * pick the right system prompt (`prompts/{code}.md`)
  * pass the right `language` to Deepgram / Cartesia / ElevenLabs
"""

from __future__ import annotations

from pathlib import Path

from src.config import settings

# IETF code prefix → normalized code we use internally
_SUPPORTED = {"en", "ur", "ar", "hi"}

# Cartesia / ElevenLabs language code mapping. Both providers accept ISO-639-1.
# Kept explicit so it's obvious what gets passed to each provider.
TTS_LANG_CODE = {
    "en": "en",
    "ur": "ur",
    "ar": "ar",
    "hi": "hi",
}

# Deepgram language hints. Nova-3 supports multi-language but accepts a hint;
# we send "multi" by default so we can still detect a language switch mid-call.
DEEPGRAM_LANG_CODE = {
    "en": "en",
    "ur": "ur",
    "ar": "ar",
    "hi": "hi",
}


def normalize_language(code: str | None) -> str:
    """Collapse an IETF / Deepgram code into one of our supported buckets.

    Falls back to `settings.default_language` for unknown / empty input.
    """
    if not code:
        return settings.default_language
    base = code.lower().split("-")[0].split("_")[0]
    if base in _SUPPORTED:
        return base
    return settings.default_language


def load_prompt(language: str) -> str:
    """Read `prompts/{language}.md`. Falls back to English if the file is missing."""
    language = normalize_language(language)
    path = Path(__file__).parent.parent / "prompts" / f"{language}.md"
    if not path.exists():
        path = Path(__file__).parent.parent / "prompts" / "en.md"
    return path.read_text(encoding="utf-8")


def load_knowledgebase() -> str:
    """Knowledgebase is language-agnostic (the LLM translates on the fly)."""
    for candidate in (
        Path(__file__).parent.parent / "knowledge" / "knowledgebase.md",
        Path(__file__).parent.parent / "knowledgebase.md",
    ):
        if candidate.exists():
            return candidate.read_text(encoding="utf-8")
    return ""


def greeting_for(language: str, caller_name: str | None = None) -> str:
    """Short, language-appropriate greeting suitable for `session.say()` in `on_enter`.

    Kept under 12 words so it routes through Cartesia (fast) automatically.
    """
    language = normalize_language(language)
    biz = settings.business_name
    rname = settings.receptionist_name

    if language == "ur":
        if caller_name:
            return f"السلام علیکم {caller_name}، {rname} بات کر رہی ہوں۔ کیسے مدد کر سکتی ہوں؟"
        return f"السلام علیکم، {biz} میں آپ کا استقبال ہے۔ {rname} بات کر رہی ہوں۔"

    if language == "ar":
        if caller_name:
            return f"السلام عليكم {caller_name}، أنا {rname}. كيف يمكنني مساعدتك؟"
        return f"السلام عليكم، أهلاً بك في {biz}. أنا {rname}، كيف أساعدك؟"

    if language == "hi":
        if caller_name:
            return f"नमस्ते {caller_name}, मैं {rname} बोल रही हूँ। मैं आपकी कैसे मदद कर सकती हूँ?"
        return f"नमस्ते, {biz} में आपका स्वागत है। मैं {rname} बोल रही हूँ।"

    # default: English
    if caller_name:
        return f"Hi {caller_name}, this is {rname}. How can I help you today?"
    return f"Hello, thank you for calling {biz}. This is {rname} — how can I help?"


__all__ = [
    "DEEPGRAM_LANG_CODE",
    "TTS_LANG_CODE",
    "greeting_for",
    "load_knowledgebase",
    "load_prompt",
    "normalize_language",
]
