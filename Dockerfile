# VouchGate — one image, two services (API + UI) via docker-compose.
# Build:  docker build -t vouchgate:1.0.0 .
# Demo:   docker run --rm vouchgate:1.0.0
# API:    docker compose up api      UI: docker compose up ui
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install dependencies first (layer cache), then the project.
COPY pyproject.toml ./
RUN python -m pip install --upgrade pip \
 && python -m pip install \
      "pydantic==2.14.4" "duckdb==2.0.1" "langgraph==1.3.5" \
      "fastapi==0.168.4" "streamlit==1.69.0" "httpx==0.29.0" \
      "uvicorn==0.58.0"

COPY app ./app
COPY ui ./ui
COPY config ./config
COPY evals ./evals
COPY docs/assets ./docs/assets

# Run as non-root; data/ is the only writable output directory.
RUN useradd --create-home vouchgate \
 && mkdir -p /app/data \
 && chown -R vouchgate:vouchgate /app
USER vouchgate

EXPOSE 8000 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)" || exit 1

# Default: the full-story demo (offline, no API keys).
CMD ["python", "-m", "app.cli", "demo"]
