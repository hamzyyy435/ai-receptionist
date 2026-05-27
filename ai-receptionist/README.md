# AI Receptionist

Production-grade multilingual AI voice receptionist.

- **Telephony:** Vobiz SIP → LiveKit
- **Audio:** LiveKit Agents + BVCTelephony noise cancellation
- **STT:** Deepgram Nova-3 (streaming, multilingual)
- **LLM:** Gemini 2.5 Flash (primary) / GPT-4o-mini (fallback)
- **TTS:** ElevenLabs Turbo v2.5 (quality) + Cartesia Sonic-2 (speed), same cloned voice
- **Orchestration:** n8n (self-hosted)
- **Deployment:** Modal (serverless, auto-scale, keep-warm)
- **Memory:** Upstash Redis (90-day caller cache) + Supabase Postgres (permanent logs)
- **Observability:** OpenTelemetry + Sentry

Languages supported out of the box: **English, Urdu, Arabic, Hindi**. Auto-detected on the
caller's first utterance — both the system prompt and TTS voice are swapped mid-call.

End-to-end target latency: **< 900 ms** per turn.

## Quickstart

```bash
cp .env.example .env             # fill in keys
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pytest                           # all tests should pass
python sip_setup.py              # one-time: LiveKit SIP trunk + dispatch rule
python -m src.agent dev          # local dev: connect via LiveKit CLI
```

See [`AGENTS.md`](./AGENTS.md) for full development guide and
[`MODAL_DEPLOYMENT.md`](./MODAL_DEPLOYMENT.md) for production deployment.

## Repo layout

```
src/                    LiveKit agent + business logic
prompts/                Per-language system prompts
knowledge/              Business knowledgebase (FAQ, hours, policies)
n8n/workflows/          Importable n8n workflow JSONs
supabase/schema.sql     DDL for caller_profiles / call_logs / appointments
tests/                  pytest suite
modal_app.py            Modal deployment (concurrency, keep-warm, secrets)
sip_setup.py            One-time LiveKit SIP trunk + dispatch setup
```
