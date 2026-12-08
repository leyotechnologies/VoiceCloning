FROM python:3.11-slim

ARG REQUIREMENTS_FILE=requirements-ci.txt
ARG PIP_EXTRA_INDEX_URL=https://download.pytorch.org/whl/cpu

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/src:/app \
    VOXORA_HOST=0.0.0.0 \
    VOXORA_PORT=8000 \
    HF_HOME=/app/models/hf_cache

WORKDIR /app

# Install system audio libraries required by soundfile and pydub/ffmpeg export
RUN apt-get update \
    && apt-get install -y --no-install-recommends libsndfile1 ffmpeg \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies before copying application code for better layer caching
COPY requirements-ci.txt requirements.txt ./
RUN python -m pip install --upgrade pip \
    && pip install --extra-index-url "${PIP_EXTRA_INDEX_URL}" -r "${REQUIREMENTS_FILE}"

# Copy package metadata and source code
COPY pyproject.toml README.md ./
COPY src ./src
COPY scripts ./scripts
COPY evaluation ./evaluation

# Install voxora package and CLI entrypoint without re-resolving pinned deps
RUN pip install --no-deps --no-build-isolation -e .

# Create non-root user and persistent runtime directories
RUN groupadd --gid 1000 voxora \
    && useradd --uid 1000 --gid 1000 --create-home --shell /bin/bash voxora \
    && mkdir -p /app/storage /app/models /app/outputs \
    && chown -R voxora:voxora /app

VOLUME ["/app/storage", "/app/models"]

USER voxora

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

CMD ["uvicorn", "api.app:app", "--app-dir", "src", "--host", "0.0.0.0", "--port", "8000"]
