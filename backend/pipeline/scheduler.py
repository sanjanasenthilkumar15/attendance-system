"""
Scheduler worker
----------------
Runs the ingestion pipeline every SCHEDULE_HOURS. Use as a standalone process
(docker `worker` service, or `python -m pipeline.scheduler`) so the API stays
a pure read service.

The API can also run this in-process — see main.py, which starts a
BackgroundScheduler when SCHEDULE_ENABLED=true.
"""
from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.schedulers.blocking import BlockingScheduler

from config import settings
from pipeline.run import run_pipeline

logger = logging.getLogger(__name__)


def _job() -> None:
    try:
        summary = run_pipeline()
        logger.info("[scheduler] run complete: %s", summary)
    except Exception:  # noqa: BLE001
        logger.exception("[scheduler] pipeline run failed")


def _insat_job() -> None:
    from ingestion import mosdac_client

    if not mosdac_client.available():
        return
    try:
        summary = run_pipeline(insat_only=True)
        logger.info("[scheduler] INSAT refresh: %s", summary)
    except Exception:  # noqa: BLE001
        logger.exception("[scheduler] INSAT refresh failed")


def start_background() -> BackgroundScheduler:
    """Start an in-process scheduler (called by the API when SCHEDULE_ENABLED)."""
    sched = BackgroundScheduler(daemon=True, timezone="UTC")
    sched.add_job(
        _job,
        "interval",
        hours=max(1, settings.schedule_hours),
        id="ingest",
        max_instances=1,
        coalesce=True,
    )
    sched.add_job(_insat_job, "interval", minutes=30, id="insat", max_instances=1, coalesce=True)
    sched.start()
    logger.info("[scheduler] background — every %dh; INSAT every 30 min", settings.schedule_hours)
    return sched


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
    )
    logger.info("[scheduler] worker starting — interval %dh; running once now",
                settings.schedule_hours)
    _job()
    sched = BlockingScheduler(timezone="UTC")
    sched.add_job(_job, "interval", hours=max(1, settings.schedule_hours),
                  id="ingest", max_instances=1, coalesce=True)
    sched.add_job(_insat_job, "interval", minutes=30, id="insat", max_instances=1, coalesce=True)
    try:
        sched.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("[scheduler] stopped")


if __name__ == "__main__":
    main()
