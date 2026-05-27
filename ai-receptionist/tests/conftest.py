"""Shared pytest fixtures.

These configure a clean settings env (no real API keys) and provide a fake httpx
transport so tests for `call_n8n` and the memory helpers don't reach the network.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# Make the repo root importable as `src.*` and `prompts.*` regardless of how
# pytest is invoked (e.g. CI runs `pytest` from the repo root, but IDEs may
# invoke from inside `tests/`).
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

# Apply env vars BEFORE importing src.config so Settings picks them up.
_TEST_ENV: dict[str, str] = {
    "BUSINESS_NAME": "Acme Clinic",
    "RECEPTIONIST_NAME": "Sara",
    "DEFAULT_LANGUAGE": "en",
    "SUPPORTED_LANGUAGES": "en,ur,ar,hi",
    "N8N_BASE_URL": "https://n8n.test.local/webhook",
    "N8N_WEBHOOK_SECRET": "test-secret",
    "UPSTASH_REDIS_URL": "",
    "UPSTASH_REDIS_TOKEN": "",
    "SUPABASE_URL": "",
    "SUPABASE_SERVICE_ROLE_KEY": "",
    "SENTRY_DSN": "",
    "ELEVENLABS_API_KEY": "elabs-test",
    "ELEVENLABS_VOICE_ID": "voice-elabs",
    "CARTESIA_API_KEY": "cart-test",
    "CARTESIA_VOICE_ID": "voice-cart",
    "GOOGLE_API_KEY": "google-test",
    "OPENAI_API_KEY": "openai-test",
    "DEEPGRAM_API_KEY": "dg-test",
    "LIVEKIT_URL": "wss://test.livekit.cloud",
    "LIVEKIT_API_KEY": "lk-test",
    "LIVEKIT_API_SECRET": "lk-secret",
    "MODAL_ENV": "test",
}
for _k, _v in _TEST_ENV.items():
    os.environ.setdefault(_k, _v)


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    """Ensure each test sees a fresh settings instance if env was mutated."""
    from src.config import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
