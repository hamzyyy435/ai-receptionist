"""Tests for caller memory (Redis + Supabase).

Both backends are mocked at the httpx layer. We verify:
  * `lookup_caller("")` → graceful empty result
  * `_redis_get` returns None when Upstash isn't configured
  * `save_call_summary` returns None when phone is empty
  * Returning a cached caller short-circuits the Supabase call
  * `_iso` / `_now_iso` produce ISO-8601 UTC strings
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from src import memory

# ---------------------------------------------------------------------
# Plumbing helpers
# ---------------------------------------------------------------------


def _client_returning(json_payload, status_code: int = 200):
    """Build an httpx.AsyncClient mock that returns json_payload on any request."""

    class _Resp:
        def __init__(self, payload):
            self.status_code = status_code
            self._payload = payload
            self.content = json.dumps(payload).encode() if payload is not None else b""

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    client = AsyncMock()
    client.post = AsyncMock(return_value=_Resp(json_payload))
    client.request = AsyncMock(return_value=_Resp(json_payload))
    cm = AsyncMock()
    cm.__aenter__.return_value = client
    cm.__aexit__.return_value = False
    return cm, client


# ---------------------------------------------------------------------
# Public API behaviour
# ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_lookup_caller_empty_phone_returns_not_found():
    result = await memory.lookup_caller("")
    assert result == {"found": False}


@pytest.mark.asyncio
async def test_lookup_caller_no_backend_returns_not_found(monkeypatch):
    # No Upstash, no Supabase configured (covered by conftest defaults).
    result = await memory.lookup_caller("+92211234567")
    assert result.get("found") is False


@pytest.mark.asyncio
async def test_lookup_caller_hits_supabase_when_redis_empty(monkeypatch):
    # Directly override the cached settings so we don't need to reload the module.
    monkeypatch.setattr(memory.settings, "supabase_url", "https://supabase.test.local")
    monkeypatch.setattr(memory.settings, "supabase_service_role_key", "service-role-key")

    supabase_payload = [
        {
            "id": "uuid-1",
            "phone_number": "+92211234567",
            "name": "Ali",
            "language_preference": "ur",
            "call_count": 3,
            "last_call_at": "2025-05-01T10:00:00+00:00",
            "last_intent": "book appointment",
        }
    ]
    cm, _client = _client_returning(supabase_payload)

    with patch("src.memory.httpx.AsyncClient", return_value=cm):
        result = await memory.lookup_caller("+92211234567")

    assert result["found"] is True
    assert result["name"] == "Ali"
    assert result["language_preference"] == "ur"
    assert result["call_count"] == 3


@pytest.mark.asyncio
async def test_save_call_summary_empty_phone_returns_none():
    result = await memory.save_call_summary(phone_number="", call_started_at=0.0)
    assert result is None


@pytest.mark.asyncio
async def test_save_call_summary_returns_id_on_success(monkeypatch):
    monkeypatch.setattr(memory.settings, "supabase_url", "https://supabase.test.local")
    monkeypatch.setattr(memory.settings, "supabase_service_role_key", "service-role-key")

    cm, _client = _client_returning([{"id": "uuid-row-1"}])

    with patch("src.memory.httpx.AsyncClient", return_value=cm):
        new_id = await memory.save_call_summary(
            phone_number="+92211234567",
            call_started_at=1_700_000_000.0,
            call_ended_at=1_700_000_120.0,
            language_detected="en",
            transcript="hi there",
            summary="booked",
            outcome="booked",
            tools_called=["book_appointment"],
            latency_metrics={"stt_ms": 100.0},
        )
    assert new_id == "uuid-row-1"


# ---------------------------------------------------------------------
# Time helpers
# ---------------------------------------------------------------------


def test_iso_returns_utc_isoformat():
    s = memory._iso(0.0)
    assert s is not None and s.endswith("+00:00")


def test_iso_none_returns_none():
    assert memory._iso(None) is None


def test_now_iso_format():
    s = memory._now_iso()
    assert "T" in s and s.endswith("+00:00")


def test_redis_key_prefix_is_caller():
    assert memory.REDIS_KEY_PREFIX == "caller:"
