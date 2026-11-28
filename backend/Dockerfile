# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update && \
    apt-get install -y --no-install-recommends ca-certificates && \
    rm -rf /var/lib/apt/lists/*

# Run application processes as non-root (master guide §4.1, T16)
RUN groupadd -r -g 1001 appuser && \
    useradd -r -u 1001 -g appuser -d /home/appuser -m -s /sbin/nologin appuser

WORKDIR /app/backend

# Install locked dependencies with hash verification
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --require-hashes -r requirements.txt

# Copy application source code and evaluation fixtures
COPY --chown=appuser:appuser backend/ ./
COPY --chown=appuser:appuser evaluation/ /app/evaluation/

# Pre-create runtime directories and staticfiles with appuser ownership
RUN mkdir -p /app/.local-storage /app/backend/staticfiles && \
    chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=5s --timeout=3s --retries=3 \
    CMD python healthcheck.py

CMD ["uvicorn", "config.asgi:application", "--host", "0.0.0.0", "--port", "8000"]
