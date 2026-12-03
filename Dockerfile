# clipmind: one small image (no GPU needed: speech-to-text runs on AssemblyAI, local Whisper on CPU is the fallback)
FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg nodejs fonts-dejavu-core ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-cache-dir -e .

ENV CLIPMIND_DATA_DIR=/data \
    CLIPMIND_HOST=0.0.0.0 \
    CLIPMIND_PORT=8765 \
    CLIPMIND_WHISPER__DEVICE=cpu
VOLUME ["/data"]
EXPOSE 8765
CMD ["python", "-m", "clipmind", "serve"]
