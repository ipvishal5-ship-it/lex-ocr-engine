# Phase 0 Spike: Isolated Worker Container for KattyVision (court_ocr)
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OMP_THREAD_LIMIT=1 \
    PIP_NO_CACHE_DIR=1

# System dependencies: Tesseract (eng, hin, mar), Ghostscript, qpdf
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-eng \
    tesseract-ocr-hin \
    tesseract-ocr-mar \
    ghostscript \
    qpdf \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user for worker execution
RUN groupadd --gid 10001 worker \
    && useradd --uid 10001 --gid worker --create-home --shell /bin/bash worker

WORKDIR /app

# Install Python dependencies
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt pypdf==7.2.0 psutil==7.2.2

# Copy engine and phase0 harness (court_ocr/ is read-only to worker)
COPY court_ocr /app/court_ocr
COPY assets /app/assets
COPY phase0 /app/phase0

RUN mkdir -p /tmp/kairologic_jobs && chown -R worker:worker /tmp/kairologic_jobs /app

USER worker

ENTRYPOINT ["python", "phase0/run_job.py"]
