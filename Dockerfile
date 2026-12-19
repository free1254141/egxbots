FROM python:3.12-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    gcc \
    git \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements and install
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Firebase Cloud Messaging OAuth token support (added separately to keep pip cache warm)
RUN pip install --no-cache-dir google-auth==2.40.3

# Grounded disclosure OCR (Poppler + Tesseract with Arabic) in its own layer so the
# cached dependency layer above is reused by builders that cannot reach GitHub.
RUN apt-get update && apt-get install -y --no-install-recommends \
    poppler-utils \
    tesseract-ocr \
    tesseract-ocr-ara \
    tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

# Copy the rest of the code into an 'api' folder to preserve package structure
COPY api ./api
COPY symbols_data ./symbols_data
COPY scripts ./scripts
COPY jobs ./jobs

# Prevent OpenMP/BLAS thread oversubscription on 2-vCPU Hugging Face Spaces.
ENV OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    NUMEXPR_NUM_THREADS=1 \
    VECLIB_MAXIMUM_THREADS=1 \
    LOKY_MAX_CPU_COUNT=2

# Hugging Face Spaces expects the app to listen on port 7860 by default.
# Use pinned, vendored TradingView Screener 3.0.0 (MIT); upstream package was delisted.
ENV PYTHONPATH=/app/api/_vendor
ENV PORT=7860
EXPOSE 10000

CMD ["sh", "-c", "python -m uvicorn api.main:app --host 0.0.0.0 --port ${PORT:-10000} --proxy-headers --forwarded-allow-ips='*'"]
