# Industrial Fire Detection — backend (API + pipeline + scheduler)
FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DB_PATH=/app/data/fire_monitor.db

WORKDIR /app

# rasterio / geopandas / shapely / pyproj ship manylinux wheels — no apt libs
# needed. curl kept for container healthchecks.
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Persisted / shared state lives here (mount a volume).
RUN mkdir -p /app/data /app/models /app/static/images

EXPOSE 8000

# Default: API. Override `command` for the worker (python -m pipeline.scheduler).
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
