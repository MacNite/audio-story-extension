# syntax=docker/dockerfile:1.7
# Hörwerk Studio – Backend-Images (linux/amd64, nur CPU)
#   --target api         API + Worker für default/llm (FFmpeg-Analyse, Ollama-Aufrufe)
#   --target worker-asr  Transkription (faster-whisper) und Sprecheranalyse (sherpa-onnx)
#   --target worker-tts  Sprachsynthese (Qwen3-TTS, Piper), Mischung, Export
# Modellgewichte werden NICHT ins Image gebacken, sondern im Einrichtungsdialog in /models geladen.

FROM ubuntu:24.04 AS runtime-base
ENV DEBIAN_FRONTEND=noninteractive \
    LANG=C.UTF-8 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app \
    HOERWERK_DATA_DIR=/data \
    HOERWERK_MODELS_DIR=/models \
    HF_HUB_DISABLE_TELEMETRY=1 \
    DO_NOT_TRACK=1
# APT_HTTPS=1 nur für Umgebungen, die ausschließlich HTTPS-Proxys erlauben (mit --secret id=extra_ca)
ARG APT_HTTPS=0
RUN --mount=type=secret,id=extra_ca,required=false \
    set -e; APTOPT=""; \
    if [ "$APT_HTTPS" = "1" ]; then \
      sed -i 's#http://#https://#g' /etc/apt/sources.list.d/ubuntu.sources; \
      if [ -f /run/secrets/extra_ca ]; then install -m 644 /run/secrets/extra_ca /tmp/apt-ca.pem; APTOPT="-o Acquire::https::CAInfo=/tmp/apt-ca.pem"; fi; \
    fi; \
    apt-get $APTOPT update \
 && apt-get $APTOPT install -y --no-install-recommends python3.12 ffmpeg ca-certificates libsndfile1 sox \
 && sed -i 's#https://#http://#g' /etc/apt/sources.list.d/ubuntu.sources \
 && rm -rf /var/lib/apt/lists/* /tmp/apt-ca.pem \
 && groupadd -g 568 hoerwerk && useradd -u 568 -g 568 -M -d /nonexistent -s /usr/sbin/nologin hoerwerk \
 && mkdir -p /data /models && chown 568:568 /data /models
LABEL org.opencontainers.image.source="https://github.com/MacNite/audio-story-extension" \
      org.opencontainers.image.description="Hörwerk Studio (Backend)"

FROM runtime-base AS build-base
ARG APT_HTTPS=0
RUN --mount=type=secret,id=extra_ca,required=false \
    set -e; APTOPT=""; \
    if [ "$APT_HTTPS" = "1" ]; then \
      sed -i 's#http://#https://#g' /etc/apt/sources.list.d/ubuntu.sources; \
      if [ -f /run/secrets/extra_ca ]; then install -m 644 /run/secrets/extra_ca /tmp/apt-ca.pem; APTOPT="-o Acquire::https::CAInfo=/tmp/apt-ca.pem"; fi; \
    fi; \
    apt-get $APTOPT update && apt-get $APTOPT install -y --no-install-recommends python3.12-venv \
 && rm -rf /var/lib/apt/lists/* /tmp/apt-ca.pem
# uv (Paketverwaltung) aus PyPI, Version gepinnt; nur in der Build-Stufe
RUN --mount=type=secret,id=extra_ca,required=false \
    sh -c 'if [ -f /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca; fi; \
           python3.12 -m venv /opt/uv && /opt/uv/bin/pip install --no-cache-dir --disable-pip-version-check uv==0.11.32 \
           && ln -s /opt/uv/bin/uv /usr/local/bin/uv'
ENV UV_PYTHON=/usr/bin/python3.12 UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
COPY pyproject.toml uv.lock ./
# Optionales Zusatz-Zertifikat (z. B. Firmen-Proxy): docker build --secret id=extra_ca,src=ca.pem
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=secret,id=extra_ca,required=false \
    sh -c 'if [ -f /run/secrets/extra_ca ]; then export SSL_CERT_FILE=/run/secrets/extra_ca; fi; \
           uv sync --frozen --no-dev --no-install-project'
COPY hoerwerk /app/hoerwerk
RUN /opt/venv/bin/python -m compileall -q /app/hoerwerk

FROM build-base AS deps-api
FROM build-base AS deps-asr
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=secret,id=extra_ca,required=false \
    sh -c 'if [ -f /run/secrets/extra_ca ]; then export SSL_CERT_FILE=/run/secrets/extra_ca; fi; \
           uv sync --frozen --no-dev --no-install-project --extra asr'
FROM build-base AS deps-tts
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=secret,id=extra_ca,required=false \
    sh -c 'if [ -f /run/secrets/extra_ca ]; then export SSL_CERT_FILE=/run/secrets/extra_ca; fi; \
           uv sync --frozen --no-dev --no-install-project --extra tts'

FROM runtime-base AS api
COPY --from=deps-api /opt/venv /opt/venv
COPY --from=deps-api /app /app
WORKDIR /app
# Laufzeit-Caches (numba über librosa, matplotlib) nur im beschreibbaren tmpfs (read-only-Container)
ENV HOERWERK_ROLE=api NUMBA_CACHE_DIR=/tmp/numba-cache MPLCONFIGDIR=/tmp/matplotlib
USER 568:568
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=6s --start-period=60s --retries=3 CMD ["python", "-m", "hoerwerk", "healthcheck"]
CMD ["python", "-m", "hoerwerk", "serve"]

FROM runtime-base AS worker-asr
COPY --from=deps-asr /opt/venv /opt/venv
COPY --from=deps-api /app /app
WORKDIR /app
# Laufzeit-Caches (numba über librosa, matplotlib) nur im beschreibbaren tmpfs (read-only-Container)
ENV HOERWERK_ROLE=worker-asr NUMBA_CACHE_DIR=/tmp/numba-cache MPLCONFIGDIR=/tmp/matplotlib
USER 568:568
HEALTHCHECK --interval=30s --timeout=6s --start-period=90s --retries=3 CMD ["python", "-m", "hoerwerk", "healthcheck"]
CMD ["python", "-m", "hoerwerk", "worker"]

FROM runtime-base AS worker-tts
COPY --from=deps-tts /opt/venv /opt/venv
COPY --from=deps-api /app /app
WORKDIR /app
# Laufzeit-Caches (numba über librosa, matplotlib) nur im beschreibbaren tmpfs (read-only-Container)
ENV HOERWERK_ROLE=worker-tts NUMBA_CACHE_DIR=/tmp/numba-cache MPLCONFIGDIR=/tmp/matplotlib
USER 568:568
HEALTHCHECK --interval=30s --timeout=6s --start-period=120s --retries=3 CMD ["python", "-m", "hoerwerk", "healthcheck"]
CMD ["python", "-m", "hoerwerk", "worker"]
