"""Caller memory: Upstash Redis (fast, 90-day TTL) + Supabase Postgres (permanent).

Hot path:
  * `lookup_caller(phone)` — < 100 ms target. Redis first, Supabase fallback.

Cold path:
  * `save_call_summary(...)` — runs AFTER the call ends, fire-and-forget OK.
  * `update_caller_profile(...)` — upserts profile in Supabase + warms Redis.

All functions are async and never raise to the caller — failures are logged + captured
in Sentry and a best-effort empty result is returned, because losing memory must
never crash a live call.
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

from src.config import settings
from src.observability import call_span, capture_exception

REDIS_KEY_PREFIX = "caller:"


# ---------------------------------------------------------------------
# Upstash Redis REST client (works on Modal serverless without TCP sockets)
# ---------------------------------------------------------------------


async def _redis_request(commands: list[Any], timeout: float = 1.5) -> Any:
    """Pipeline a single command list against the Upstash REST endpoint."""
    if not settings.upstash_redis_url or not settings.upstash_redis_token:
        return None
    headers = {"Authorization": f"Bearer {settings.upstash_redis_token}"}
    url = settings.upstash_redis_url.rstrip("/")
    async with httpx.AsyncClient(timeout=timeout) as client:
        # Upstash REST: POST /  with JSON body = list of command tokens.
        resp = await client.post(url, headers=headers, json=commands)
        resp.raise_for_status()
        return resp.json().get("result")


async def _redis_get(key: str) -> dict[str, Any] | None:
    try:
        raw = await _redis_request(["GET", key])
    except Exception as exc:
        capture_exception(exc, redis_key=key, op="get")
        return None
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None


async def _redis_setex(key: str, ttl_seconds: int, value: dict[str, Any]) -> bool:
    try:
        await _redis_request(["SETEX", key, str(ttl_seconds), json.dumps(value)])
        return True
    except Exception as exc:
        capture_exception(exc, redis_key=key, op="setex")
        return False


# ---------------------------------------------------------------------
# Supabase REST client (PostgREST under SUPABASE_URL + service role key)
# ---------------------------------------------------------------------


def _supabase_headers() -> dict[str, str]:
    return {
        "apikey": settings.supabase_service_role_key,
        "Authorization": f"Bearer {settings.supabase_service_role_key}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }


async def _supabase_request(
    method: str,
    path: str,
    *,
    params: dict[str, str] | None = None,
    json_body: Any | None = None,
    timeout: float = 2.0,
) -> Any:
    if not settings.supabase_url or not settings.supabase_service_role_key:
        return None
    url = f"{settings.supabase_url.rstrip('/')}/rest/v1/{path.lstrip('/')}"
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.request(
            method, url, params=params, json=json_body, headers=_supabase_headers()
        )
        resp.raise_for_status()
        if resp.status_code == 204 or not resp.content:
            return None
        return resp.json()


# ---------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------


async def lookup_caller(phone_number: str) -> dict[str, Any]:
    """Return caller record. `{}` for unknown / lookup failure (never raises).

    Schema:
        {name, phone, language_preference, call_count, last_intent,
         last_outcome, last_call_at, found: bool}
    """
    if not phone_number:
        return {"found": False}

    key = f"{REDIS_KEY_PREFIX}{phone_number}"
    with call_span("memory.lookup_caller", phone=phone_number):
        # 1) Redis fast path
        cached = await _redis_get(key)
        if cached:
            cached["found"] = True
            return cached

        # 2) Supabase fallback
        try:
            rows = await _supabase_request(
                "GET",
                "caller_profiles",
                params={
                    "select": "id,phone_number,name,language_preference,call_count,"
                    "last_call_at,last_intent",
                    "phone_number": f"eq.{phone_number}",
                    "limit": "1",
                },
            )
        except Exception as exc:
            capture_exception(exc, phone=phone_number, op="supabase_lookup")
            return {"found": False}

        if not rows:
            return {"found": False}

        row = rows[0]
        record = {
            "found": True,
            "id": row.get("id"),
            "name": row.get("name"),
            "phone": row.get("phone_number"),
            "language_preference": row.get("language_preference") or settings.default_language,
            "call_count": row.get("call_count") or 0,
            "last_intent": row.get("last_intent"),
            "last_call_at": row.get("last_call_at"),
        }
        # Warm Redis for next call.
        await _redis_setex(key, settings.redis_ttl_seconds, record)
        return record


async def update_caller_profile(
    phone_number: str,
    *,
    name: str | None = None,
    language: str | None = None,
    intent: str | None = None,
) -> dict[str, Any]:
    """Upsert caller profile, increment call_count, refresh Redis cache."""
    if not phone_number:
        return {}

    payload: dict[str, Any] = {
        "phone_number": phone_number,
        "last_call_at": _now_iso(),
    }
    if name:
        payload["name"] = name
    if language:
        payload["language_preference"] = language
    if intent:
        payload["last_intent"] = intent

    try:
        result = await _supabase_request(
            "POST",
            "caller_profiles",
            params={"on_conflict": "phone_number"},
            json_body=payload,
        )
    except Exception as exc:
        capture_exception(exc, phone=phone_number, op="profile_upsert")
        return {}

    row = (result or [{}])[0] if isinstance(result, list) else (result or {})

    # Increment call_count via separate RPC-style update (PostgREST has no atomic +1)
    try:
        await _supabase_request(
            "PATCH",
            "caller_profiles",
            params={"phone_number": f"eq.{phone_number}"},
            json_body={"call_count": (row.get("call_count") or 0) + 1},
        )
    except Exception as exc:
        capture_exception(exc, phone=phone_number, op="profile_count_bump")

    cached = {
        "found": True,
        "id": row.get("id"),
        "name": name or row.get("name"),
        "phone": phone_number,
        "language_preference": language
        or row.get("language_preference")
        or settings.default_language,
        "call_count": (row.get("call_count") or 0) + 1,
        "last_intent": intent or row.get("last_intent"),
        "last_call_at": payload["last_call_at"],
    }
    await _redis_setex(f"{REDIS_KEY_PREFIX}{phone_number}", settings.redis_ttl_seconds, cached)
    return cached


async def save_call_summary(
    *,
    phone_number: str,
    call_started_at: float,
    call_ended_at: float | None = None,
    language_detected: str | None = None,
    transcript: str = "",
    summary: str = "",
    outcome: str = "resolved",
    tools_called: list[str] | None = None,
    latency_metrics: dict[str, float] | None = None,
    caller_id: str | None = None,
) -> str | None:
    """Insert a row into call_logs. Returns the new row id or None on failure."""
    if not phone_number:
        return None

    duration = None
    if call_ended_at is not None:
        duration = max(0, int(call_ended_at - call_started_at))

    payload: dict[str, Any] = {
        "caller_id": caller_id,
        "phone_number": phone_number,
        "call_started_at": _iso(call_started_at),
        "call_ended_at": _iso(call_ended_at) if call_ended_at else None,
        "duration_seconds": duration,
        "language_detected": language_detected,
        "transcript": transcript,
        "summary": summary,
        "outcome": outcome,
        "tools_called": tools_called or [],
        "latency_metrics": latency_metrics or {},
    }
    try:
        result = await _supabase_request("POST", "call_logs", json_body=payload)
    except Exception as exc:
        capture_exception(exc, phone=phone_number, op="call_log_insert")
        return None
    if isinstance(result, list) and result:
        return result[0].get("id")
    return None


# ---------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------


def _iso(epoch_seconds: float | None) -> str | None:
    if epoch_seconds is None:
        return None
    import datetime as dt

    return dt.datetime.fromtimestamp(epoch_seconds, tz=dt.UTC).isoformat()


def _now_iso() -> str:
    import datetime as dt

    return dt.datetime.now(tz=dt.UTC).isoformat()


def _stamp() -> float:
    return time.time()


__all__ = [
    "REDIS_KEY_PREFIX",
    "lookup_caller",
    "save_call_summary",
    "update_caller_profile",
]
