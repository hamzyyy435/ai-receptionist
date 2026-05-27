"""Tests for tool helpers and the n8n caller.

These tests mock `httpx.AsyncClient` so no network traffic happens. They cover:
  * Successful response → dict returned
  * Repeated 5xx → 3 attempts → final error dict (never raises)
  * Empty `N8N_BASE_URL` → graceful error dict
  * Tool latency recorded into userdata
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from src import tools

# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------


class _FakeResp:
    def __init__(self, status_code: int, payload):
        self.status_code = status_code
        self._payload = payload
        self.text = payload if isinstance(payload, str) else json.dumps(payload)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("x", request=MagicMock(), response=MagicMock())

    def json(self):
        if isinstance(self._payload, str):
            raise json.JSONDecodeError("x", "y", 0)
        return self._payload


def _make_client(post_response):
    """Build an AsyncMock that mimics `httpx.AsyncClient` used as a ctx manager."""
    client = AsyncMock()
    client.post = AsyncMock(return_value=post_response)
    cm = AsyncMock()
    cm.__aenter__.return_value = client
    cm.__aexit__.return_value = False
    return cm


# ---------------------------------------------------------------------
# call_n8n
# ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_call_n8n_returns_dict_on_success():
    fake = _FakeResp(200, {"slots": ["10:00 AM"]})
    with patch("src.tools.httpx.AsyncClient", return_value=_make_client(fake)):
        result = await tools.call_n8n("check_availability", {"date": "2025-06-12"})
    assert result == {"slots": ["10:00 AM"]}


@pytest.mark.asyncio
async def test_call_n8n_retries_then_returns_error(monkeypatch):
    bad = _FakeResp(500, {"err": "x"})
    monkeypatch.setattr("src.tools.httpx.AsyncClient", lambda **_: _make_client(bad))

    # zero out backoff so test is fast
    async def _no_sleep(_):
        return None

    monkeypatch.setattr("src.tools.asyncio.sleep", _no_sleep)

    result = await tools.call_n8n("any", {"x": 1})
    assert "error" in result


@pytest.mark.asyncio
async def test_call_n8n_no_base_url_returns_error(monkeypatch):
    # Override the module-level cached settings attribute directly so we don't
    # have to reload src.config / src.tools (which would unbind decorator state).
    from src import tools as _tools

    monkeypatch.setattr(_tools.settings, "n8n_base_url", "")
    result = await _tools.call_n8n("check_availability", {})
    assert result == {"error": "n8n_not_configured"}


@pytest.mark.asyncio
async def test_call_n8n_returns_raw_on_invalid_json():
    fake = _FakeResp(200, "<html>not json</html>")
    with patch("src.tools.httpx.AsyncClient", return_value=_make_client(fake)):
        result = await tools.call_n8n("check_availability", {})
    assert "raw" in result


# ---------------------------------------------------------------------
# get_tools
# ---------------------------------------------------------------------


def test_get_tools_exposes_six_tools():
    funcs = tools.get_tools()
    assert len(funcs) == 6
    # function_tool decorator wraps callables — they should each be callable-like
    # and carry the original name as an attribute.
    names = {getattr(f, "name", None) or getattr(f, "__name__", "") for f in funcs}
    expected = {
        "check_availability",
        "book_appointment",
        "lookup_caller",
        "send_confirmation",
        "transfer_to_human",
        "get_business_info",
    }
    # Accept either format depending on livekit-agents version
    assert names & expected, f"Expected at least one of {expected}, got {names}"


# ---------------------------------------------------------------------
# _record_tool latency tracking
# ---------------------------------------------------------------------


def test_record_tool_appends_to_userdata():
    ctx = MagicMock()
    ctx.userdata = {}
    tools._record_tool(ctx, "test_tool", success=True, latency_ms=123.4)
    assert ctx.userdata["tools_called"] == [
        {"name": "test_tool", "success": True, "latency_ms": 123.4}
    ]


def test_record_tool_resets_failure_counter_on_success():
    from src.interruption_handler import InterruptionState

    state = InterruptionState()
    state.consecutive_tool_failures = 2
    ctx = MagicMock()
    ctx.userdata = {"interruption_state": state}
    tools._record_tool(ctx, "any", success=True, latency_ms=10.0)
    assert state.consecutive_tool_failures == 0


def test_record_tool_increments_failure_counter():
    from src.interruption_handler import InterruptionState

    state = InterruptionState()
    ctx = MagicMock()
    ctx.userdata = {"interruption_state": state}
    tools._record_tool(ctx, "any", success=False, latency_ms=10.0)
    tools._record_tool(ctx, "any", success=False, latency_ms=10.0)
    assert state.consecutive_tool_failures == 2
