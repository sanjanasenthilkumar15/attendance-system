"""
Central configuration
---------------------
Every tunable lives here, read once from the environment (.env at project root,
or backend/.env as a fallback). Import `settings` instead of scattering
os.getenv() calls through the codebase.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

_BACKEND_DIR = Path(__file__).resolve().parent
_PROJECT_ROOT = _BACKEND_DIR.parent

# Project-root .env wins; a backend/.env is honoured as a fallback only.
load_dotenv(_PROJECT_ROOT / ".env")
load_dotenv(_BACKEND_DIR / ".env", override=False)


def _bool(key: str, default: bool) -> bool:
    return (os.getenv(key) or str(default)).strip().lower() in ("1", "true", "yes", "on")


def _float(key: str, default: float) -> float:
    try:
        return float((os.getenv(key) or "").strip() or default)
    except ValueError:
        return default


def _int(key: str, default: int) -> int:
    try:
        return int(float((os.getenv(key) or "").strip() or default))
    except ValueError:
        return default


def _str(key: str, default: str = "") -> str:
    return (os.getenv(key) or default).strip()


@dataclass(frozen=True)
class Settings:
    # ── Paths ────────────────────────────────────────────────────────────
    backend_dir: Path = _BACKEND_DIR
    project_root: Path = _PROJECT_ROOT
    data_dir: Path = _BACKEND_DIR / "data"
    cache_dir: Path = _BACKEND_DIR / "data" / "cache"
    offline_dir: Path = _BACKEND_DIR / "data" / "offline"
    models_dir: Path = _BACKEND_DIR / "models"
    static_dir: Path = _BACKEND_DIR / "static"
    images_dir: Path = _BACKEND_DIR / "static" / "images"
    db_path: Path = _BACKEND_DIR / "fire_monitor.db"

    # ── Secrets ──────────────────────────────────────────────────────────
    firms_api_key: str = field(default_factory=lambda: _str("FIRMS_API_KEY"))
    gemini_api_key: str = field(default_factory=lambda: _str("GEMINI_API_KEY"))
    cdse_client_id: str = field(default_factory=lambda: _str("CDSE_CLIENT_ID"))
    cdse_client_secret: str = field(default_factory=lambda: _str("CDSE_CLIENT_SECRET"))
    sh_client_id: str = field(default_factory=lambda: _str("SH_CLIENT_ID"))
    sh_client_secret: str = field(default_factory=lambda: _str("SH_CLIENT_SECRET"))
    telegram_bot_token: str = field(default_factory=lambda: _str("TELEGRAM_BOT_TOKEN"))
    telegram_chat_id: str = field(default_factory=lambda: _str("TELEGRAM_CHAT_ID"))

    # ── Run mode ─────────────────────────────────────────────────────────
    demo_mode: bool = field(default_factory=lambda: _bool("DEMO_MODE", False))
    offline_mode: bool = field(default_factory=lambda: _bool("OFFLINE_MODE", False))
    run_ingest_on_startup: bool = field(
        default_factory=lambda: _bool("RUN_INGEST_ON_STARTUP", True)
    )

    # ── Feature toggles ──────────────────────────────────────────────────
    enable_gemini: bool = field(default_factory=lambda: _bool("ENABLE_GEMINI", True))
    enable_live_wind: bool = field(default_factory=lambda: _bool("ENABLE_LIVE_WIND", True))
    enable_live_landcover: bool = field(
        default_factory=lambda: _bool("ENABLE_LIVE_LANDCOVER", True)
    )
    enable_vision_check: bool = field(
        default_factory=lambda: _bool("ENABLE_VISION_CHECK", True)
    )

    # ── Scheduler ────────────────────────────────────────────────────────
    schedule_enabled: bool = field(default_factory=lambda: _bool("SCHEDULE_ENABLED", False))
    schedule_hours: int = field(default_factory=lambda: _int("SCHEDULE_HOURS", 6))

    # ── Area of interest (WGS84 decimal degrees) ────────────────────────
    aoi_west: float = field(default_factory=lambda: _float("AOI_WEST", 68.0))
    aoi_south: float = field(default_factory=lambda: _float("AOI_SOUTH", 18.0))
    aoi_east: float = field(default_factory=lambda: _float("AOI_EAST", 88.0))
    aoi_north: float = field(default_factory=lambda: _float("AOI_NORTH", 25.5))

    # ── Tuning ───────────────────────────────────────────────────────────
    firms_days: int = field(default_factory=lambda: _int("FIRMS_DAYS", 3))
    gemini_model: str = field(
        default_factory=lambda: _str("GEMINI_MODEL") or "gemini-flash-lite-latest"
    )
    gemini_rpm: int = field(default_factory=lambda: _int("GEMINI_RPM", 12))
    external_timeout: float = field(
        default_factory=lambda: _float("EXTERNAL_TIMEOUT_SECONDS", 8.0)
    )
    active_window_days: int = field(default_factory=lambda: _int("ACTIVE_WINDOW_DAYS", 7))

    # ── Derived ──────────────────────────────────────────────────────────
    @property
    def bbox(self) -> dict:
        return {
            "west": self.aoi_west,
            "south": self.aoi_south,
            "east": self.aoi_east,
            "north": self.aoi_north,
        }

    @property
    def gemini_ready(self) -> bool:
        return self.enable_gemini and bool(self.gemini_api_key)

    def ensure_dirs(self) -> None:
        for d in (
            self.data_dir,
            self.cache_dir,
            self.offline_dir,
            self.models_dir,
            self.static_dir,
            self.images_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

    def summary(self) -> dict:
        """Non-secret snapshot for /api/health and logging."""
        return {
            "demo_mode": self.demo_mode,
            "offline_mode": self.offline_mode,
            "run_ingest_on_startup": self.run_ingest_on_startup,
            "gemini_ready": self.gemini_ready,
            "enable_live_wind": self.enable_live_wind,
            "enable_live_landcover": self.enable_live_landcover,
            "enable_vision_check": self.enable_vision_check,
            "schedule_enabled": self.schedule_enabled,
            "schedule_hours": self.schedule_hours,
            "firms_key_present": bool(self.firms_api_key),
            "gemini_key_present": bool(self.gemini_api_key),
            "sentinel_hub_configured": bool(self.sh_client_id and self.sh_client_secret),
            "gemini_model": self.gemini_model,
            "gemini_rpm": self.gemini_rpm,
            "aoi": self.bbox,
            "active_window_days": self.active_window_days,
        }


settings = Settings()
settings.ensure_dirs()
