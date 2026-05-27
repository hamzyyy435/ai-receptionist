"""LiveKit agent entrypoint — wires together STT, LLM, TTS, VAD and the ReceptionistAgent.

Critical ordering (per spec):
  1. Extract phone from SIP headers IMMEDIATELY.
  2. Pre-fetch caller record from Redis BEFORE LLM session starts.
  3. `await ctx.connect()` BEFORE `session.start()`.
  4. Greeting fires from `ReceptionistAgent.on_enter()` — sub-500 ms target.
  5. On disconnect: save call summary, close OTel span.

Run locally:
    python -m src.agent dev          # connect via LiveKit CLI
    python -m src.agent start        # production worker mode
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from typing import Any

from livekit import agents
from livekit.agents import (
    Agent,  # noqa: F401 — re-exported for downstream
    AgentSession,
    JobContext,
    RoomInputOptions,
    WorkerOptions,
    cli,
)
from livekit.plugins import deepgram, google, openai, silero
from livekit.plugins.noise_cancellation import BVCTelephony

from src.assistant import ReceptionistAgent
from src.config import settings
from src.language_detector import DEEPGRAM_LANG_CODE, normalize_language
from src.memory import lookup_caller, save_call_summary, update_caller_profile
from src.observability import (
    LatencyTimer,
    call_span,
    capture_exception,
    init_observability,
    logger,
)
from src.tts_router import SmartTTS

# ---------------------------------------------------------------------
# STT / LLM / TTS / VAD factories
# ---------------------------------------------------------------------


def build_stt(language: str) -> deepgram.STT:
    """Deepgram Nova-3 streaming STT with low-latency endpointing."""
    return deepgram.STT(
        model="nova-3",
        language=DEEPGRAM_LANG_CODE.get(language, "multi"),
        interim_results=True,
        smart_format=True,
        punctuate=True,
        endpointing_ms=200,
        # Filler word detection helps the LLM produce more natural responses
        filler_words=True,
    )


def build_llm() -> google.LLM:
    """Gemini 2.5 Flash — fast TTFT and function-calling."""
    return google.LLM(
        model=settings.gemini_model,
        temperature=0.6,
    )


def build_fallback_llm() -> openai.LLM:
    """GPT-4o-mini — used if Gemini errors or times out."""
    return openai.LLM(model=settings.openai_fallback_model, temperature=0.6)


def build_vad() -> silero.VAD:
    """Silero VAD — pre-loaded in Modal `@enter()` to remove per-call load cost."""
    return silero.VAD.load(
        min_silence_duration=0.35,
        activation_threshold=0.5,
    )


# ---------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------


def extract_phone_from_sip(ctx: JobContext) -> str:
    """Pull the calling party number out of SIP headers / room metadata.

    LiveKit SIP populates participant attributes like `sip.phoneNumber` and
    `sip.callerNumber` once the call lands in the room. We also fall back to
    parsing JSON room metadata.
    """
    # Try participants first
    for p in ctx.room.remote_participants.values():
        attrs = getattr(p, "attributes", {}) or {}
        for key in ("sip.phoneNumber", "sip.callerNumber", "sip.from"):
            val = attrs.get(key)
            if val:
                return _strip(val)
    # Fall back to job metadata (set by SIP dispatch rule)
    metadata = getattr(ctx.job, "metadata", "") or ""
    if metadata:
        import json

        try:
            data = json.loads(metadata)
            for key in ("phone_number", "from", "caller", "sip_from"):
                val = data.get(key)
                if val:
                    return _strip(val)
        except json.JSONDecodeError:
            pass
    return ""


def _strip(value: str) -> str:
    """Strip SIP URI prefixes / suffixes — keep just the +E.164 number."""
    value = value.strip()
    for prefix in ("sip:", "tel:", "<", ">"):
        value = value.replace(prefix, "")
    if "@" in value:
        value = value.split("@", 1)[0]
    return value.strip()


# ---------------------------------------------------------------------


async def prewarm(proc: agents.JobProcess) -> None:
    """Loaded once per worker process — pre-load VAD model so first call is hot."""
    init_observability()
    try:
        proc.userdata["vad"] = build_vad()
        logger.info("VAD pre-loaded into worker process")
    except Exception as exc:
        capture_exception(exc, op="prewarm")


async def entrypoint(ctx: JobContext) -> None:
    """Per-call entrypoint."""
    init_observability()
    call_start = time.time()
    latency = LatencyTimer()

    with call_span("call.entrypoint", room=ctx.room.name if ctx.room else None) as span:
        try:
            # 1) Phone + caller prefetch -----------------------------------
            phone = extract_phone_from_sip(ctx)
            logger.info("Incoming call from %s", phone or "<unknown>")
            span.set_attribute("call.phone_number", phone or "unknown")

            caller_data = await lookup_caller(phone) if phone else {"found": False}
            language = normalize_language(
                caller_data.get("language_preference") or settings.default_language
            )

            # 2) Connect AFTER we have caller data, BEFORE session.start ---
            await ctx.connect()
            latency.mark("connected_ms")

            # 3) Build session with all components -------------------------
            vad = ctx.proc.userdata.get("vad") if hasattr(ctx, "proc") else None
            session = AgentSession(
                stt=build_stt(language),
                llm=build_llm(),
                tts=SmartTTS(language),
                vad=vad or build_vad(),
            )

            # Stash call-scoped userdata that tools / hooks rely on.
            ud = {
                "phone_number": phone,
                "language": language,
                "tools_called": [],
                "latency_metrics": latency.metrics,
                "running_summary": "",
                "call_started_at": call_start,
            }
            with contextlib.suppress(AttributeError):
                session.userdata = ud  # type: ignore[attr-defined]

            agent = ReceptionistAgent(caller_data=caller_data, language=language)

            # 4) Wire interruption hook (hard barge-in) --------------------
            _wire_interruption(session, agent)

            # 5) Start session ---------------------------------------------
            await session.start(
                room=ctx.room,
                agent=agent,
                room_input_options=RoomInputOptions(noise_cancellation=BVCTelephony()),
            )
            latency.mark("session_started_ms")
            agent.attach_to_session_userdata()

            # 6) Wait for hang-up ------------------------------------------
            await ctx.wait_for_disconnect()

        except Exception as exc:
            capture_exception(exc, op="entrypoint")
            raise
        finally:
            call_end = time.time()
            await _finalize_call(
                phone=locals().get("phone", ""),
                caller_data=locals().get("caller_data", {}),
                session=locals().get("session"),
                agent=locals().get("agent"),
                latency=latency,
                call_start=call_start,
                call_end=call_end,
            )


def _wire_interruption(session: AgentSession, agent: ReceptionistAgent) -> None:
    """Forward user-started-speaking → agent.on_user_speech_started → session.interrupt."""
    _tasks: set[asyncio.Task[Any]] = set()

    def _spawn(coro: Any) -> None:
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            asyncio.run(coro)
            return
        task = loop.create_task(coro)
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)

    def _on_user_started_speaking(*_args: Any, **_kwargs: Any) -> None:
        # Hook fires from the audio thread; schedule the async interrupt on the loop.
        _spawn(agent.on_user_speech_started())

    try:
        session.on("user_started_speaking", _on_user_started_speaking)
    except Exception as exc:
        logger.warning("Could not wire user_started_speaking: %s", exc)

    def _on_turn_completed(chat_ctx: Any, new_message: Any) -> None:
        _spawn(agent.on_user_turn_completed(chat_ctx, new_message))

    with contextlib.suppress(Exception):
        session.on("user_turn_completed", _on_turn_completed)


async def _finalize_call(
    *,
    phone: str,
    caller_data: dict[str, Any],
    session: Any,
    agent: Any,
    latency: LatencyTimer,
    call_start: float,
    call_end: float,
) -> None:
    """Persist call summary, refresh caller profile. Never raises."""
    if not phone:
        return
    try:
        ud = getattr(session, "userdata", {}) or {}
        language = ud.get("language") or settings.default_language
        tools_called = ud.get("tools_called") or []
        intent = (
            tools_called[-1]["name"] if tools_called and isinstance(tools_called[-1], dict) else ""
        )

        # Determine outcome from tools used
        outcome = _infer_outcome(tools_called)
        summary = _summarize(ud, tools_called)
        transcript = _extract_transcript(session)

        await save_call_summary(
            phone_number=phone,
            call_started_at=call_start,
            call_ended_at=call_end,
            language_detected=language,
            transcript=transcript,
            summary=summary,
            outcome=outcome,
            tools_called=[t.get("name") if isinstance(t, dict) else str(t) for t in tools_called],
            latency_metrics=latency.metrics,
            caller_id=caller_data.get("id"),
        )

        await update_caller_profile(
            phone_number=phone,
            name=caller_data.get("name"),
            language=language,
            intent=intent or caller_data.get("last_intent"),
        )
    except Exception as exc:
        capture_exception(exc, phone=phone, op="finalize_call")


def _infer_outcome(tools_called: list[Any]) -> str:
    names = {t.get("name") if isinstance(t, dict) else str(t) for t in tools_called}
    if "transfer_to_human" in names:
        return "transferred"
    if "book_appointment" in names:
        return "booked"
    if tools_called:
        return "resolved"
    return "abandoned"


def _summarize(ud: dict[str, Any], tools_called: list[Any]) -> str:
    tool_names = ", ".join(
        t.get("name", "?") if isinstance(t, dict) else str(t) for t in tools_called
    )
    return f"Language: {ud.get('language', 'en')}. Tools used: {tool_names or 'none'}."


def _extract_transcript(session: Any) -> str:
    """Best-effort transcript extraction. Returns '' if the API shape doesn't match."""
    if session is None:
        return ""
    history = getattr(session, "history", None) or getattr(session, "chat_ctx", None)
    if history is None:
        return ""
    messages = getattr(history, "messages", None) or getattr(history, "items", None) or []
    parts: list[str] = []
    for m in messages:
        role = getattr(m, "role", "?")
        content = getattr(m, "content", "") or getattr(m, "text", "")
        if isinstance(content, list):
            content = " ".join(str(c) for c in content if c)
        parts.append(f"{role}: {content}")
    return "\n".join(parts)


# ---------------------------------------------------------------------
# CLI / Worker
# ---------------------------------------------------------------------


def main() -> None:
    init_observability()
    cli.run_app(
        WorkerOptions(
            entrypoint_fnc=entrypoint,
            prewarm_fnc=prewarm,
        )
    )


if __name__ == "__main__":
    main()
