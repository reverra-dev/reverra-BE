# ── Build stage ───────────────────────────────────────────────
# Use slim Python image to keep container size small
FROM python:3.12-slim AS builder

WORKDIR /app

# Install system dependencies needed for some Python packages
# libpq-dev: PostgreSQL client library (needed by asyncpg)
# gcc: C compiler (needed for some packages with C extensions)
RUN apt-get update && apt-get install -y \
    libpq-dev \
    gcc \
    && rm -rf /var/lib/apt/lists/*

# Copy and install Python dependencies
# Copying requirements first means Docker caches this layer
# and only reinstalls when requirements.txt changes
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# ── Production stage ───────────────────────────────────────────
FROM python:3.12-slim

WORKDIR /app

# Install only runtime dependencies (no gcc needed at runtime)
RUN apt-get update && apt-get install -y \
    libpq5 \
    && rm -rf /var/lib/apt/lists/*

# Copy installed packages from builder stage
COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin

# Copy application code
COPY app/ ./app/
COPY scripts/ ./scripts/

# Create non-root user for security
# Running as root in a container is a security risk
RUN useradd -m -u 1000 reverra && chown -R reverra:reverra /app
USER reverra

# Expose port
EXPOSE 8000

# Health check — Docker/Azure will restart container if this fails
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD python -c "import httpx; httpx.get('http://localhost:8000/health').raise_for_status()"

# Start the server
# --workers 2: 2 worker processes (adjust based on Container App CPU)
# --worker-class uvicorn.workers.UvicornWorker: async workers
# Do NOT use --reload in production
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
