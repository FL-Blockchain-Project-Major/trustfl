FROM python:3.11-slim

WORKDIR /app
COPY pyproject.toml requirements.txt README.md ./
COPY packages/ ./packages/
COPY apps/client/ ./apps/client/
# OpenCV is imported by the real Ultralytics YOLO path.  The slim base omits
# these shared libraries, causing import-time libxcb failures.
RUN apt-get update && apt-get install -y --no-install-recommends \
        libgl1 \
        libglib2.0-0 \
        libxcb1 \
        nodejs \
        npm && \
    cd packages/zkp && npm ci --omit=dev && \
    rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir -r requirements.txt && \
    pip install --no-cache-dir --no-deps .
# PYTHONPATH must include each package subdirectory so sub-packages (e.g.
# trustfl_crypto, trustfl_ml) are importable as top-level modules.
# The repo layout is packages/<name>/trustfl_<name>/, so each packages/<name>/
# directory must appear on the path.  The repo root alone is insufficient.
ENV PYTHONPATH=/app/packages/crypto:/app/packages/ml_core:/app/packages/schemas:/app/packages/storage:/app/packages/fl_core:/app/packages/blockchain:/app/packages/observability:/app/packages/zkp:/app
RUN useradd --create-home --uid 10001 trustfl && \
    mkdir -p \
        /var/lib/trustfl/keys/client_001 \
        /var/lib/trustfl/keys/client_002 \
        /var/lib/trustfl/keys/client_003 \
        /var/lib/trustfl/keys/client_004 \
        /var/lib/trustfl/private/client_001 \
        /var/lib/trustfl/private/client_002 \
        /var/lib/trustfl/private/client_003 \
        /var/lib/trustfl/private/client_004 \
        /var/lib/trustfl/public && \
    chown -R trustfl:trustfl /app /var/lib/trustfl
USER trustfl
CMD ["python", "apps/client/main.py"]
