# AGENTS.md — Developer Guide

This document is the canonical guide for working on the AI Receptionist codebase.
Read it end-to-end before making non-trivial changes.

---

## Prerequisites

| Tool | Version | Why |
|------|---------|-----|
| Python | 3.11+ | Async features + livekit-agents requirement |
| Modal CLI | latest | Deployment |
| n8n | self-hosted or n8n.cloud | Business logic webhooks |
| LiveKit | project + SIP add-on | Telephony + WebRTC rooms |
| Supabase | new project | Postgres for permanent storage |
| Upstash Redis | free tier OK | Caller cache |
| Twilio | account + phone number | SMS confirmations |
| ElevenLabs | paid plan w/ voice clone | Quality TTS |
| Cartesia | API key + voice clone | Fast TTS |
| Deepgram | API key | Streaming STT |
| Google AI | Gemini API key | Primary LLM |
| OpenAI | API key | Fallback LLM |
| Sentry (optional) | DSN | Exception capture |

All credentials live in `.env` locally and in Modal Secret Groups in production.
**Never** commit `.env` — the repo's `.gitignore` already excludes it.

---

## Local development

```bash
# 1. Clone + install
git clone https://github.com/hamzacoder7/ai-receptionist.git
cd ai-receptionist
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 2. Configure
cp .env.example .env
# → fill in every key in .env (see "Prerequisites" above)

# 3. Apply Supabase schema
psql "$SUPABASE_DB_URL" < supabase/schema.sql
# OR paste supabase/schema.sql into the Supabase SQL editor and run it.

# 4. Import n8n workflows
# In n8n: Workflows → + → Import from File → pick each JSON in n8n/workflows/
# Set credentials marked REPLACE_ME (see n8n/README.md).

# 5. Run tests
pytest

# 6. Run the agent locally (worker mode)
python -m src.agent dev
```

In dev mode the agent connects to the LiveKit project specified by `LIVEKIT_URL`
and waits for room invitations. To trigger a test call use the LiveKit CLI or
the LiveKit "Agents Playground" (https://agents-playground.livekit.io/).

---

## How to make a test phone call

You have two paths:

1. **End-to-end via Vobiz SIP** — easiest if you've already set up `sip_setup.py`.
   Just dial the DID listed in `VOBIZ_TRUNK_NUMBERS`. Audio flows
   Vobiz → LiveKit → your local agent process.
2. **WebRTC playground** — open https://agents-playground.livekit.io/, plug in
   your `LIVEKIT_URL` / API key, and click "Connect". Speak into your mic; the
   agent responds in your browser.

---

## How to add a new language

1. Add the two-letter code to `SUPPORTED_LANGUAGES` in `.env.example`.
2. Add it to the maps in `src/language_detector.py`:
   - `_SUPPORTED` set
   - `TTS_LANG_CODE`
   - `DEEPGRAM_LANG_CODE`
3. Add a `greeting_for(language=...)` branch in `src/language_detector.py`.
4. Create `prompts/<code>.md` — copy `prompts/en.md` as a starting point and
   translate, keeping the section structure.
5. Provide cloned voice IDs in `.env` for that language (Cartesia + ElevenLabs).
   If you reuse the same voice clone, no new IDs are needed.
6. Add a test in `tests/test_agent.py` (mirror `test_greeting_in_urdu_*`).

---

## How to update the knowledgebase

Edit `knowledge/knowledgebase.md`. The file is loaded fresh on every call, so
changes take effect on the next inbound call — no redeploy needed when running
on Modal. (Modal containers re-read the mounted code on each cold start, but
since `keep_warm` keeps containers warm, push a no-op redeploy if you want all
existing replicas to reload immediately.)

Keep the file under ~3,000 tokens. Anything over that and you'll exceed the
800-token system-prompt budget and miss the LLM TTFT target.

---

## How to add a new tool

1. Add an `@function_tool()` decorated async function to `src/tools.py`.
   - First arg must be `ctx: RunContext`.
   - Always wrap external calls in `call_n8n(...)` (or another retried helper).
   - Always call `_record_tool(...)` at the end, success or failure.
   - Always return a plain English string the LLM can read aloud.
2. Register it in `get_tools()` at the bottom of `src/tools.py`.
3. If it talks to a new external service, add a corresponding n8n workflow
   under `n8n/workflows/` and document the contract in `n8n/README.md`.
4. Add a test in `tests/test_tools.py` that mocks `httpx.AsyncClient`.
5. If the tool is auto-called (like `lookup_caller`), wire it in
   `src/agent.entrypoint`. If it's LLM-decided, just adding it to `get_tools()`
   is enough — the LLM will pick it up from the function docstring.

---

## How to monitor live calls

- **Sentry** — every tool exception is captured with `phone`, `op`, and tool name.
- **OpenTelemetry** — set `OTEL_EXPORTER_OTLP_ENDPOINT` and you'll see one span
  per call plus child spans per tool. Suggested viewer: Grafana Tempo,
  Honeycomb, or self-hosted Jaeger.
- **Supabase `call_logs`** — every call writes a row with full transcript,
  outcome, tools used, and per-stage latency metrics (`stt_ms`, `llm_ttft_ms`,
  etc).
- **Modal dashboard** — container logs, error rates, cold-start counts.
- **LiveKit dashboard** — room-level audio quality, packet loss, jitter.

A simple Supabase dashboard query for the last 24 h:

```sql
SELECT outcome, COUNT(*), AVG(duration_seconds)
FROM call_logs
WHERE created_at > NOW() - INTERVAL '24 hours'
GROUP BY outcome;
```

---

## Common errors & fixes

| Symptom | Likely cause | Fix |
|---------|--------------|-----|
| Agent silent for the first 2-3 s | VAD not pre-loaded | Check `prewarm` runs; ensure `silero.VAD.load()` succeeds on container start |
| Caller is cut off mid-sentence | Endpointing too aggressive | Increase `min_silence_duration` in `build_vad()` |
| Agent talks over caller | `on_user_speech_started` not wired | Confirm `_wire_interruption` in `agent.py` registers the event handler |
| TTS sounds different across utterances | Cartesia and ElevenLabs voice clones differ | Re-clone both from the SAME audio sample |
| Language never switches | Deepgram not returning detected_language | Pass `language="multi"` to STT and confirm Nova-3 plan supports it |
| n8n returns `error` | Workflow inactive or webhook URL wrong | Activate workflow; copy the production webhook URL (not the test one) |
| Modal cold-starts every few calls | `keep_warm` cron not scheduled | `modal app list` to verify the cron function is deployed |

---

## Style + conventions

- All async. No sync I/O. Use `httpx.AsyncClient`, never `requests`.
- `ruff` runs in CI — `ruff check . && ruff format .` before committing.
- Type hints are encouraged but `mypy` is lenient (not strict).
- One module = one responsibility (see `src/` file layout).
- Tools NEVER raise to the LLM — they return a graceful sentence.

---

## Release checklist

Before pushing to production:

1. `pytest` — all green
2. `ruff check .` — no lint errors
3. `modal deploy modal_app.py` to staging first; do at least one live call
4. Check Sentry for new errors in the last hour
5. Check Supabase `call_logs` — a `transferred` rate >20% means the agent is
   bailing too often
6. Bump version in `src/__init__.py`
7. `modal deploy modal_app.py` to production
