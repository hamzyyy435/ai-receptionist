"""Centralized configuration loaded from environment variables.

All values come from `.env` (see `.env.example`). No secrets are hard-coded.

Usage:
    from src.config import settings
    print(settings.business_name)
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Strongly-typed settings loaded from env / `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- LiveKit ---
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""

    # --- Deepgram ---
    deepgram_api_key: str = ""

    # --- Google Gemini ---
    google_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash"

    # --- OpenAI (fallback) ---
    openai_api_key: str = ""
    openai_fallback_model: str = "gpt-4o-mini"

    # --- ElevenLabs ---
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = ""

    # --- Cartesia ---
    cartesia_api_key: str = ""
    cartesia_voice_id: str = ""

    # --- n8n ---
    n8n_base_url: str = ""
    n8n_webhook_secret: str = ""

    # --- Redis (Upstash) ---
    upstash_redis_url: str = ""
    upstash_redis_token: str = ""
    redis_ttl_seconds: int = 7_776_000  # 90 days

    # --- Supabase ---
    supabase_url: str = ""
    supabase_service_role_key: str = ""

    # --- Twilio (direct fallback) ---
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""

    # --- Observability ---
    sentry_dsn: str = ""
    otel_exporter_otlp_endpoint: str = ""
    otel_service_name: str = "ai-receptionist"

    # --- Business config ---
    business_name: str = "Acme Clinic"
    receptionist_name: str = "Sara"
    default_language: str = "en"
    supported_languages: str = "en,ur,ar,hi"
    max_call_duration_seconds: int = 2_400
    human_transfer_phone: str = ""
    timezone: str = "Asia/Karachi"

    # --- Modal ---
    modal_app_name: str = "ai-receptionist"
    modal_env: str = "production"
    modal_concurrency_limit: int = 100
    modal_keep_warm_cron: str = "*/4 * * * *"

    # --- Tunables ---
    tool_call_timeout_seconds: float = 4.0
    tool_call_retries: int = 2
    tts_speed_threshold_words: int = 8
    interruption_resume_ms: int = 100
    max_repeat_questions_before_escalation: int = 3

    # --- Computed helpers ---
    @property
    def supported_language_list(self) -> list[str]:
        return [lang.strip() for lang in self.supported_languages.split(",") if lang.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings instance. Call this everywhere instead of constructing Settings."""
    return Settings()


# Convenience alias for module-level access.
settings = get_settings()


__all__: list[str] = ["Settings", "get_settings", "settings"]
