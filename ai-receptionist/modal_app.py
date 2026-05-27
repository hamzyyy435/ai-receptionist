"""Modal deployment for the AI Receptionist worker.

Two apps are defined:
  * `ai-receptionist-prod`     — production
  * `ai-receptionist-staging`  — staging (set MODAL_ENV=staging)

Key production properties:
  * `concurrency_limit=100`          — 100 simultaneous calls per container
  * `timeout=2400`                   — 40 min max per call
  * `keep_warm` cron every 4 minutes — eliminates cold starts
  * VAD model pre-loaded in `@enter` — sub-second hot-call start
  * All secrets injected via Modal Secret Groups — no hard-coded keys

Deploy:
    modal deploy modal_app.py
"""

from __future__ import annotations

import os

import modal

APP_NAME = f"ai-receptionist-{os.getenv('MODAL_ENV', 'prod').lower()}"

# ---------------------------------------------------------------------
# Image
# ---------------------------------------------------------------------

image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("ffmpeg", "libsndfile1", "ca-certificates", "curl")
    .pip_install_from_requirements("requirements.txt")
    # Pre-bake Silero VAD weights so cold-start doesn't pay the download cost.
    .run_commands("python -c 'from livekit.plugins import silero; silero.VAD.load()' || true")
    .add_local_dir(".", remote_path="/app", ignore=[".git", ".venv", "__pycache__", "*.pyc"])
)

# ---------------------------------------------------------------------
# Secrets
# ---------------------------------------------------------------------

# All credentials live in a single Modal Secret Group called
# `ai-receptionist-secrets`. Create it with:
#
#   modal secret create ai-receptionist-secrets \
#       LIVEKIT_URL=... LIVEKIT_API_KEY=... LIVEKIT_API_SECRET=... \
#       DEEPGRAM_API_KEY=... GOOGLE_API_KEY=... OPENAI_API_KEY=... \
#       ELEVENLABS_API_KEY=... ELEVENLABS_VOICE_ID=... \
#       CARTESIA_API_KEY=... CARTESIA_VOICE_ID=... \
#       N8N_BASE_URL=... N8N_WEBHOOK_SECRET=... \
#       UPSTASH_REDIS_URL=... UPSTASH_REDIS_TOKEN=... \
#       SUPABASE_URL=... SUPABASE_SERVICE_ROLE_KEY=... \
#       TWILIO_ACCOUNT_SID=... TWILIO_AUTH_TOKEN=... TWILIO_FROM_NUMBER=... \
#       SENTRY_DSN=... \
#       BUSINESS_NAME="Acme Clinic" RECEPTIONIST_NAME="Sara" \
#       DEFAULT_LANGUAGE=en HUMAN_TRANSFER_PHONE=+92...

secrets = [modal.Secret.from_name("ai-receptionist-secrets")]

# ---------------------------------------------------------------------
# App
# ---------------------------------------------------------------------

app = modal.App(APP_NAME, image=image, secrets=secrets)


@app.cls(
    cpu=2.0,
    memory=2048,
    timeout=2400,
    concurrency_limit=int(os.getenv("MODAL_CONCURRENCY_LIMIT", "100")),
    keep_warm=1,
)
class ReceptionistWorker:
    """A single Modal container that hosts a long-running LiveKit worker."""

    @modal.enter()
    def warmup(self) -> None:
        """Runs ONCE when the container starts. Pre-loads VAD + observability."""
        os.chdir("/app")
        from src.observability import init_observability

        init_observability()

        try:
            from livekit.plugins import silero

            silero.VAD.load()
        except Exception as exc:
            print(f"[warmup] VAD pre-load failed: {exc}")

    @modal.method()
    def run_worker(self) -> None:
        """Start the LiveKit worker in this container. Runs forever."""
        import sys

        sys.path.insert(0, "/app")
        from src import agent

        agent.main()


# ---------------------------------------------------------------------
# Keep-warm cron
# ---------------------------------------------------------------------


@app.function(
    image=image,
    secrets=secrets,
    schedule=modal.Cron(os.getenv("MODAL_KEEP_WARM_CRON", "*/4 * * * *")),
)
def keep_warm() -> None:
    """Ping the worker class every 4 minutes so a hot container is always ready."""
    # Touching the class triggers Modal to keep at least one replica alive.
    ReceptionistWorker().warmup.remote()  # type: ignore[attr-defined]


# ---------------------------------------------------------------------
# Manual run (smoke test)
# ---------------------------------------------------------------------


@app.local_entrypoint()
def main() -> None:
    """`modal run modal_app.py` — spins up one worker container and tails it."""
    ReceptionistWorker().run_worker.remote()  # type: ignore[attr-defined]
