"""
Industrial Fire Detection & Monitoring System — FastAPI Backend
==============================================================
Run:
  uvicorn main:app --reload --host 0.0.0.0 --port 8000

The API is a read service over the SQLite store. Ingestion is a separate
concern (pipeline.run / pipeline.scheduler); it only runs here on startup or
on an interval when the corresponding env flags are set.
"""
import logging
import os
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

sys.path.insert(0, os.path.dirname(__file__))

from config import settings
from db.database import init_db
from api.routes import router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)
logger = logging.getLogger(__name__)

_scheduler = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _scheduler
    logger.info("Starting Industrial Fire Detection & Monitoring System — %s",
                settings.summary())
    init_db()

    if settings.run_ingest_on_startup:
        import threading

        from pipeline.run import run_pipeline

        def _startup_ingest() -> None:
            try:
                run_pipeline()
            except Exception:  # noqa: BLE001
                logger.exception("startup ingestion failed (API still serving cached data)")

        # in the background: a first live run downloads INSAT scans and can take many minutes, and the API must
        # not refuse connections while it does
        threading.Thread(target=_startup_ingest, name="startup-ingest", daemon=True).start()

    if settings.schedule_enabled:
        from pipeline.scheduler import start_background

        _scheduler = start_background()

    logger.info("Startup complete. API ready.")
    yield

    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
    logger.info("Shutting down.")


app = FastAPI(
    title="Industrial Fire Detection & Monitoring System",
    description="NASA FIRMS + OSM + ESA WorldCover + Open-Meteo + Gemini "
                "geospatial classification & monitoring API",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://localhost:3000", "*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router, prefix="/api")

# Serve pre-captured satellite screenshots (Gemini vision cross-check).
settings.static_dir.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(settings.static_dir)), name="static")


@app.get("/")
def root():
    return {
        "service": "Industrial Fire Detection & Monitoring System",
        "version": "2.0.0",
        "docs": "/docs",
        "api": "/api",
        "config": settings.summary(),
    }
