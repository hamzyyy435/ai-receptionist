FROM python:3.11-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        ca-certificates \
        curl \
        ffmpeg \
        libsndfile1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY . .

# Pre-warm: download Silero VAD weights into the image so cold-start is faster.
# Tolerate failure during build (e.g. offline builds) — runtime will fall back.
RUN python -c "from livekit.plugins import silero; silero.VAD.load()" || true

ENV PORT=8080
EXPOSE 8080

CMD ["python", "-m", "src.agent", "dev"]
