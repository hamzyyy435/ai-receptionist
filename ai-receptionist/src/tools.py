"""All `@function_tool` definitions exposed to the LLM.

Every tool:
  * uses `httpx.AsyncClient` (never `requests`, never sync)
  * has retry + 200 ms backoff (configurable)
  * returns a plain natural-language string — the LLM consumes it as context
  * never raises; on failure it returns a graceful sentence the LLM can speak
  * logs latency via `log_tool_latency`
  * records success/failure on the per-call `InterruptionState`

The shared `RunContext.userdata` is a dict-like object populated in `agent.entrypoint`
with at least: `phone_number`, `interruption_state`, `tools_called`, `latency_metrics`.

n8n webhook contract:
    POST {N8N_BASE_URL}/{webhook_path}
    Headers: X-Webhook-Secret: {N8N_WEBHOOK_SECRET}
    Body: JSON payload defined per workflow in n8n/README.md
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx
from livekit.agents import RunContext, function_tool

from src.config import settings
from src.language_detector import load_knowledgebase
from src.observability import call_span, capture_exception, log_tool_latency, logger

# =====================================================================
# n8n caller helper
# =====================================================================


async def call_n8n(webhook_path: str, payload: dict[str, Any]) -> dict[str, Any]:
    """POST to an n8n webhook with retry. Always returns a dict; never raises."""
    if not settings.n8n_base_url:
        return {"error": "n8n_not_configured"}

    url = f"{settings.n8n_base_url.rstrip('/')}/{webhook_path.lstrip('/')}"
    headers = {"Content-Type": "application/json"}
    if settings.n8n_webhook_secret:
        headers["X-Webhook-Secret"] = settings.n8n_webhook_secret

    attempts = settings.tool_call_retries + 1
    backoff = 0.2
    start = time.monotonic()
    last_error: BaseException | None = None

    for attempt in range(attempts):
        try:
            async with httpx.AsyncClient(timeout=settings.tool_call_timeout_seconds) as client:
                resp = await client.post(url, json=payload, headers=headers)
                resp.raise_for_status()
                latency_ms = (time.monotonic() - start) * 1000
                log_tool_latency(webhook_path, latency_ms, attempt=attempt)
                try:
                    return resp.json()
                except json.JSONDecodeError:
                    return {"raw": resp.text}
        except Exception as exc:
            last_error = exc
            if attempt < attempts - 1:
                await asyncio.sleep(backoff)
                backoff *= 2
                continue
            capture_exception(exc, n8n_webhook=webhook_path)

    return {"error": str(last_error) if last_error else "unknown"}


# =====================================================================
# Internal helpers
# =====================================================================


def _ud(ctx: RunContext) -> dict[str, Any]:
    """Get the call-scoped userdata dict, creating defaults if missing."""
    ud = getattr(ctx, "userdata", None)
    if isinstance(ud, dict):
        return ud
    # Some livekit-agents versions expose userdata as an attribute on the session.
    session = getattr(ctx, "session", None)
    if session is not None and hasattr(session, "userdata"):
        return session.userdata  # type: ignore[no-any-return]
    return {}


def _record_tool(ctx: RunContext, name: str, success: bool, latency_ms: float) -> None:
    ud = _ud(ctx)
    ud.setdefault("tools_called", []).append(
        {"name": name, "success": success, "latency_ms": round(latency_ms, 1)}
    )
    state = ud.get("interruption_state")
    if state is not None:
        state.record_tool_outcome(success=success)


# =====================================================================
# Tools exposed to the LLM
# =====================================================================


@function_tool()
async def check_availability(
    ctx: RunContext,
    date: str,
    time_preference: str = "any",
    service_type: str = "general",
) -> str:
    """Check open appointment slots.

    Args:
        date: ISO date or natural-language date the caller mentioned (e.g. "2025-06-12"
            or "next Tuesday"). n8n normalizes this against its calendar.
        time_preference: "morning", "afternoon", "evening", a specific HH:MM, or "any".
        service_type: which service the caller wants (default "general").
    """
    start = time.monotonic()
    with call_span("tool.check_availability", date=date, time_preference=time_preference):
        ud = _ud(ctx)
        result = await call_n8n(
            "check_availability",
            {
                "date": date,
                "time_preference": time_preference,
                "service_type": service_type,
                "caller_phone": ud.get("phone_number"),
            },
        )
        latency = (time.monotonic() - start) * 1000

        if "error" in result:
            _record_tool(ctx, "check_availability", success=False, latency_ms=latency)
            return (
                "I wasn't able to check the schedule just now. "
                "Want me to connect you with someone who can?"
            )

        slots = result.get("slots") or []
        if slots:
            _record_tool(ctx, "check_availability", success=True, latency_ms=latency)
            if len(slots) == 1:
                return f"We have one open slot on {date}: {slots[0]}. Want to take it?"
            return (
                f"On {date} we have a few options. The earliest is {slots[0]}, "
                f"and we also have {slots[1]} later. Which works better for you?"
            )

        next_dates = result.get("next_available_date") or result.get("next_available_dates") or []
        _record_tool(ctx, "check_availability", success=True, latency_ms=latency)
        if isinstance(next_dates, list) and next_dates:
            return (
                f"Nothing's open on {date}. The next available date is {next_dates[0]}. "
                "Want me to check that one?"
            )
        if isinstance(next_dates, str):
            return f"Nothing's open on {date}. The next available is {next_dates}."
        return f"Nothing's open on {date}, and I couldn't find a nearby alternative. Want to try a different week?"


@function_tool()
async def book_appointment(
    ctx: RunContext,
    date: str,
    time: str,
    caller_name: str,
    service_type: str = "general",
    notes: str = "",
) -> str:
    """Book an appointment. n8n is idempotent — same args = same booking, no duplicates."""
    started = time.monotonic()
    with call_span("tool.book_appointment", date=date, time=time, service_type=service_type):
        ud = _ud(ctx)
        result = await call_n8n(
            "book_appointment",
            {
                "date": date,
                "time": time,
                "caller_name": caller_name,
                "caller_phone": ud.get("phone_number"),
                "service_type": service_type,
                "notes": notes,
            },
        )
        latency = (time.monotonic() - started) * 1000

        if "error" in result or not result.get("success", True):
            _record_tool(ctx, "book_appointment", success=False, latency_ms=latency)
            return (
                "I had trouble locking that booking in. "
                "Let me connect you with a teammate to confirm it manually."
            )

        ref = result.get("confirmation_ref") or "—"
        formatted = result.get("datetime_formatted") or f"{date} at {time}"
        _record_tool(ctx, "book_appointment", success=True, latency_ms=latency)
        return (
            f"Great, you're booked for {formatted}. Your confirmation reference is {ref}. "
            "I'll send a quick SMS so you have it in writing."
        )


@function_tool()
async def lookup_caller(ctx: RunContext, phone_number: str) -> str:
    """Look up a caller by phone number. Usually called automatically on call start."""
    started = time.monotonic()
    with call_span("tool.lookup_caller", phone=phone_number):
        result = await call_n8n("lookup_caller", {"phone_number": phone_number})
        latency = (time.monotonic() - started) * 1000

        if "error" in result:
            _record_tool(ctx, "lookup_caller", success=False, latency_ms=latency)
            return "I don't have any record under this number yet — treat as a new caller."

        if not result.get("found"):
            _record_tool(ctx, "lookup_caller", success=True, latency_ms=latency)
            return "New caller — no previous history."

        _record_tool(ctx, "lookup_caller", success=True, latency_ms=latency)
        name = result.get("name") or "the caller"
        count = result.get("call_count") or 1
        last = result.get("last_intent") or "a previous request"
        return f"Returning caller {name} — {count} previous calls, last about {last}."


@function_tool()
async def send_confirmation(
    ctx: RunContext,
    phone_number: str,
    appointment_datetime: str,
    confirmation_ref: str = "",
) -> str:
    """Send an SMS confirmation via Twilio (orchestrated by n8n)."""
    started = time.monotonic()
    with call_span(
        "tool.send_confirmation_sms", phone=phone_number, confirmation_ref=confirmation_ref
    ):
        result = await call_n8n(
            "send_confirmation_sms",
            {
                "phone_number": phone_number,
                "appointment_datetime": appointment_datetime,
                "business_name": settings.business_name,
                "confirmation_ref": confirmation_ref,
            },
        )
        latency = (time.monotonic() - started) * 1000

        if "error" in result or not result.get("sent", True):
            _record_tool(ctx, "send_confirmation", success=False, latency_ms=latency)
            return "The SMS didn't go through. I'll have someone resend it shortly."

        _record_tool(ctx, "send_confirmation", success=True, latency_ms=latency)
        return "Confirmation SMS is on its way."


@function_tool()
async def transfer_to_human(ctx: RunContext, reason: str) -> str:
    """Escalate the call to a human operator.

    Triggers the n8n escalate workflow (Slack alert + Twilio operator notify) and,
    if a fallback transfer number is configured, posts a SIP REFER via the LiveKit
    SIP API to physically forward the call.
    """
    started = time.monotonic()
    with call_span("tool.transfer_to_human", reason=reason):
        ud = _ud(ctx)
        result = await call_n8n(
            "escalate_to_human",
            {
                "caller_phone": ud.get("phone_number"),
                "reason": reason,
                "call_summary_so_far": ud.get("running_summary", ""),
                "language": ud.get("language", settings.default_language),
            },
        )
        latency = (time.monotonic() - started) * 1000

        # Best-effort SIP transfer (no-op if HUMAN_TRANSFER_PHONE / participant info missing)
        await _try_sip_transfer(ctx)

        if "error" in result:
            _record_tool(ctx, "transfer_to_human", success=False, latency_ms=latency)
            return (
                "I'm having trouble reaching a teammate over chat — "
                "I'll keep you on the line and someone will pick up shortly."
            )

        _record_tool(ctx, "transfer_to_human", success=True, latency_ms=latency)
        wait = result.get("estimated_wait") or "a moment"
        return (
            f"I've alerted the team and they'll be with you in {wait}. "
            "Hold the line — I'll stay quiet now."
        )


@function_tool()
async def get_business_info(ctx: RunContext, topic: str) -> str:
    """Return knowledgebase content relevant to `topic`.

    The full knowledgebase is loaded into the system prompt at call start, so this
    tool is for re-grounding on specific topics (hours, pricing, location, parking,
    policies) when the LLM has drifted.
    """
    started = time.monotonic()
    with call_span("tool.get_business_info", topic=topic):
        kb = load_knowledgebase()
        latency = (time.monotonic() - started) * 1000

        if not kb:
            _record_tool(ctx, "get_business_info", success=False, latency_ms=latency)
            return "I don't have detailed information on that. Want me to connect you with someone who does?"

        # Cheap relevance pass: return only paragraphs that mention the topic.
        topic_l = topic.lower().strip()
        chunks = [p for p in kb.split("\n\n") if topic_l in p.lower()]
        _record_tool(ctx, "get_business_info", success=True, latency_ms=latency)
        if chunks:
            joined = "\n\n".join(chunks[:3])
            return f"Here's what I have on '{topic}':\n{joined}"
        # Fall back to the full kb — LLM can summarize.
        return (
            f"I couldn't find a direct match for '{topic}'. Here's the broader info:\n{kb[:2000]}"
        )


# =====================================================================
# SIP transfer (best effort)
# =====================================================================


async def _try_sip_transfer(ctx: RunContext) -> None:
    target = settings.human_transfer_phone
    if not target:
        return
    # The actual SIP REFER varies by livekit-api version; we attempt the call but
    # never fail the tool if the SDK or call participant isn't available.
    try:
        from livekit import api  # type: ignore

        session = getattr(ctx, "session", None)
        room = getattr(session, "room", None) if session else None
        if room is None:
            return
        lkapi = api.LiveKitAPI(
            settings.livekit_url, settings.livekit_api_key, settings.livekit_api_secret
        )
        # Find a participant with a SIP identity prefix.
        participants = list(room.remote_participants.values())
        sip_participant = next(
            (p for p in participants if str(p.identity).startswith("sip_")), None
        )
        if not sip_participant:
            return
        await lkapi.sip.transfer_sip_participant(
            api.TransferSIPParticipantRequest(
                participant_identity=sip_participant.identity,
                room_name=room.name,
                transfer_to=f"tel:{target}",
                play_dialtone=True,
            )
        )
        logger.info("SIP transfer issued to %s", target)
    except Exception as exc:
        capture_exception(exc, op="sip_transfer")


# =====================================================================
# Registration helper
# =====================================================================


def get_tools() -> list[Any]:
    """Return the tool list passed to the Agent constructor."""
    return [
        check_availability,
        book_appointment,
        lookup_caller,
        send_confirmation,
        transfer_to_human,
        get_business_info,
    ]


__all__ = [
    "book_appointment",
    "call_n8n",
    "check_availability",
    "get_business_info",
    "get_tools",
    "lookup_caller",
    "send_confirmation",
    "transfer_to_human",
]
