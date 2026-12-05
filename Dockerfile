# clipmind: one small image (no GPU needed: speech-to-text runs on AssemblyAI, local Whisper on CPU is the fallback)
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg nodejs fonts-dejavu-core ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
# the package metadata names README.md and LICENSE, so they must be there for the install
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir -e .

# keys pasted on the Settings page go to /data/.env, so they live in ./data on your computer and survive rebuilds
ENV CLIPMIND_DATA_DIR=/data \
    CLIPMIND_KEYS_FILE=/data/.env \
    CLIPMIND_IN_DOCKER=1 \
    CLIPMIND_HOST=0.0.0.0 \
    CLIPMIND_PORT=8765 \
    CLIPMIND_WHISPER__DEVICE=cpu \
    HOME=/tmp \
    XDG_CACHE_HOME=/data/.cache
# the container runs as your own user (see docker-compose.yml), so HOME must be writable by anyone and
# downloaded models / yt-dlp caches go to /data/.cache, which survives rebuilds
VOLUME ["/data"]
EXPOSE 8765
CMD ["python", "-m", "clipmind", "serve"]
