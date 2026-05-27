# Modal Deployment Guide

End-to-end guide for deploying the AI Receptionist worker on Modal. Read this
in tandem with `AGENTS.md`.

---

## First-time setup

### 1. Install Modal

```bash
pip install modal
modal token new          # opens browser to authenticate
```

### 2. Create the secret group

All credentials live in a single Modal Secret Group called
`ai-receptionist-secrets`. Create it (one-time):

```bash
modal secret create ai-receptionist-secrets \
  LIVEKIT_URL="wss://your-project.livekit.cloud" \
  LIVEKIT_API_KEY="..." \
  LIVEKIT_API_SECRET="..." \
  DEEPGRAM_API_KEY="..." \
  GOOGLE_API_KEY="..." \
  GEMINI_MODEL="gemini-2.5-flash" \
  OPENAI_API_KEY="..." \
  ELEVENLABS_API_KEY="..." \
  ELEVENLABS_VOICE_ID="..." \
  CARTESIA_API_KEY="..." \
  CARTESIA_VOICE_ID="..." \
  N8N_BASE_URL="https://your-n8n.domain.com/webhook" \
  N8N_WEBHOOK_SECRET="..." \
  UPSTASH_REDIS_URL="..." \
  UPSTASH_REDIS_TOKEN="..." \
  SUPABASE_URL="..." \
  SUPABASE_SERVICE_ROLE_KEY="..." \
  TWILIO_ACCOUNT_SID="..." \
  TWILIO_AUTH_TOKEN="..." \
  TWILIO_FROM_NUMBER="..." \
  SENTRY_DSN="..." \
  OTEL_EXPORTER_OTLP_ENDPOINT="..." \
  BUSINESS_NAME="Acme Clinic" \
  RECEPTIONIST_NAME="Sara" \
  DEFAULT_LANGUAGE="en" \
  SUPPORTED_LANGUAGES="en,ur,ar,hi" \
  HUMAN_TRANSFER_PHONE="+92..." \
  TIMEZONE="Asia/Karachi" \
  MODAL_CONCURRENCY_LIMIT="100" \
  MODAL_KEEP_WARM_CRON="*/4 * * * *"
```

> Use a SEPARATE secret group called `ai-receptionist-secrets-staging` for
> staging deploys (with non-production keys), and pass `MODAL_ENV=staging` so
> the app name becomes `ai-receptionist-staging`.

### 3. Run the SIP setup script once

```bash
source .venv/bin/activate
export $(grep -v '^#' .env | xargs)  # load env vars from .env
python sip_setup.py
```

This creates the LiveKit inbound trunk + dispatch rule pointing at the
agent named `ai-receptionist`.

---

## Deploys

### Staging

```bash
MODAL_ENV=staging modal deploy modal_app.py
```

Test by dialing your staging DID. Watch logs:

```bash
modal app logs ai-receptionist-staging --follow
```

### Production

```bash
MODAL_ENV=production modal deploy modal_app.py
```

Deploy URL pattern: `https://modal.com/apps/<your-workspace>/ai-receptionist-prod`.

---

## Rolling back

Modal keeps every previous deploy. To roll back:

```bash
modal app list                  # find your app
modal app rollback ai-receptionist-prod  # rolls back ONE version
```

To roll back to a specific git SHA, redeploy from that commit:

```bash
git checkout <sha>
MODAL_ENV=production modal deploy modal_app.py
git checkout main
```

---

## Logs & monitoring

```bash
# Stream container logs
modal app logs ai-receptionist-prod --follow

# Inspect a single function
modal function logs ai-receptionist-prod::ReceptionistWorker
```

Beyond container logs, see `AGENTS.md` → "How to monitor live calls" for Sentry,
OTel, and Supabase dashboards.

---

## Scaling

Tune in `modal_app.py`:

| Knob | Default | Effect |
|------|---------|--------|
| `@app.cls(concurrency_limit=...)` | `100` | Max simultaneous calls per container |
| `@app.cls(cpu=..., memory=...)` | `2.0 / 2048` | Per-container compute |
| `@app.cls(keep_warm=...)` | `1` | Minimum hot replicas (Modal auto-scales above this) |
| `MODAL_KEEP_WARM_CRON` | `*/4 * * * *` | How often the `keep_warm` function pings warmup |

If you start seeing cold-start latencies > 1 s, raise `keep_warm` from 1 to 2-3.

For very high call volumes (>200 concurrent), drop `concurrency_limit` to 30-50
per container and let Modal spawn more replicas — each call ties up the
event loop, and overpacking a single container increases tail latency.

---

## Cost estimate per 1000 calls

Order-of-magnitude figures assuming a 3-minute average call:

| Component | Cost / 1000 calls |
|-----------|-------------------|
| LiveKit (SIP minutes + WebRTC) | ~$5 |
| Deepgram Nova-3 streaming | ~$3 |
| Gemini 2.5 Flash | ~$1 |
| ElevenLabs Turbo v2.5 (50% of TTS) | ~$10 |
| Cartesia Sonic-2 (50% of TTS) | ~$2 |
| Modal compute (warm + per-call CPU) | ~$2 |
| Sentry / OpenTelemetry / Supabase / Upstash | ~$0.50 |
| **Total (approximate)** | **~$23** |

Numbers are rough — actual will vary with call length distribution, voice clone
plan tier, and how many tool calls each conversation makes.

---

## Disaster recovery

If a deploy breaks production:

1. `modal app rollback ai-receptionist-prod` — instant rollback.
2. If Modal is down entirely, the `Dockerfile` lets you run the same worker on
   any container runtime (Fly.io, Render, plain Docker on a VM):
   ```bash
   docker build -t ai-receptionist .
   docker run --env-file .env ai-receptionist
   ```
3. If LiveKit is down, route Vobiz directly to `HUMAN_TRANSFER_PHONE` at the
   trunk level (most SIP providers support a failover destination).
