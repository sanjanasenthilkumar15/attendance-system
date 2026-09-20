"""
MOSDAC (ISRO) client - search and download INSAT-3DR/3D imager scans
--------------------------------------------------------------------
Search is public; download needs a MOSDAC account. Credentials are read from the environment
(MOSDAC_USERNAME / MOSDAC_PASSWORD) or, failing that, from the `config.json` that ships with MOSDAC's own
downloader (path in MDAPI_CONFIG, default ~/Downloads/mdapi/config.json). They are never logged or stored.

Dataset used: 3RIMG_L1C_ASIA_MER - 6-channel imager data (VIS, SWIR, MIR 3.9um, WV, TIR1 10.8um, TIR2 12um) in
Mercator projection over the Asian sector, one scan every 30 minutes (~23 MB).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from config import settings

logger = logging.getLogger(__name__)

BASE = "https://mosdac.gov.in"
SEARCH_URL = f"{BASE}/apios/datasets.json"
TOKEN_URL = f"{BASE}/download_api/gettoken"
DOWNLOAD_URL = f"{BASE}/download_api/download"
DATASET = "3RIMG_L1C_ASIA_MER"
CACHE_DIR = settings.data_dir / "insat" / "scans"

_lock = threading.Lock()
_token: dict = {"value": None, "at": 0.0}
TOKEN_TTL = 20 * 60


def _credentials() -> tuple[str, str] | None:
    user, pw = os.getenv("MOSDAC_USERNAME"), os.getenv("MOSDAC_PASSWORD")
    if user and pw:
        return user, pw
    path = Path(os.getenv("MDAPI_CONFIG") or Path.home() / "Downloads" / "mdapi" / "config.json")
    try:
        c = json.loads(path.read_text(encoding="utf-8")).get("user_credentials", {})
        u, p = c.get("username/email") or c.get("username"), c.get("password")
        if u and p:
            return u, p
    except (OSError, ValueError):
        pass
    return None


def available() -> bool:
    return _credentials() is not None


def list_scans(start: datetime, end: datetime) -> list[dict]:
    """Scans between two UTC datetimes, oldest first: [{'id', 'identifier', 'time' (UTC datetime)}]."""
    out: dict[str, dict] = {}
    day = start.date()
    while day <= end.date():
        r = requests.get(SEARCH_URL, params={"datasetId": DATASET, "startTime": day.isoformat(),
                                             "endTime": day.isoformat()}, timeout=60)
        if r.status_code == 200:
            for e in r.json().get("entries", []):
                t = datetime.strptime(e["identifier"].split("_")[1] + e["identifier"].split("_")[2], "%d%b%Y%H%M").replace(tzinfo=timezone.utc)
                if start <= t <= end:
                    out[e["identifier"]] = {"id": e["id"], "identifier": e["identifier"], "time": t}
        day += timedelta(days=1)
    return sorted(out.values(), key=lambda s: s["time"])


def _get_token(force: bool = False) -> str:
    with _lock:
        if not force and _token["value"] and time.time() - _token["at"] < TOKEN_TTL:
            return _token["value"]
        creds = _credentials()
        if not creds:
            raise RuntimeError("no MOSDAC credentials (set MOSDAC_USERNAME / MOSDAC_PASSWORD)")
        r = requests.post(TOKEN_URL, json={"username": creds[0], "password": creds[1]}, timeout=60)
        r.raise_for_status()
        _token.update(value=r.json()["access_token"], at=time.time())
        return _token["value"]


def download(scan: dict, tries: int = 6) -> Path:
    """Fetch a scan into the cache (no-op if already there); returns the local path.
    The server often cuts a transfer short, so each attempt resumes the partial file (HTTP Range) when the
    server allows it, and the final size is checked against Content-Length."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / scan["identifier"]
    if path.exists() and path.stat().st_size > 1_000_000:
        return path
    tmp = path.with_suffix(".part")
    tmp.unlink(missing_ok=True)
    total = 0
    last: Exception | None = None
    for attempt in range(tries):
        have = tmp.stat().st_size if tmp.exists() else 0
        headers = {"Authorization": f"Bearer {_get_token(force=attempt == 1)}"}
        if have:
            headers["Range"] = f"bytes={have}-"
        try:
            r = requests.get(DOWNLOAD_URL, headers=headers, params={"id": scan["id"]}, stream=True, timeout=(10, 60))
            if r.status_code == 401:
                last = RuntimeError("MOSDAC download unauthorised")
                continue
            r.raise_for_status()
            resumed = have and r.status_code == 206
            if have and not resumed:
                have = 0                                   # server ignored Range: start over
            total = have + int(r.headers.get("Content-Length") or 0)
            with open(tmp, "ab" if resumed else "wb") as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
            if total and tmp.stat().st_size != total:
                raise IOError(f"truncated download {tmp.stat().st_size}/{total} bytes")
            tmp.replace(path)
            return path
        except (requests.RequestException, IOError) as exc:
            last = exc
            time.sleep(2 * (attempt + 1))
    tmp.unlink(missing_ok=True)
    raise RuntimeError(f"MOSDAC download failed for {scan['identifier']}: {last}")


def prune_cache(keep_hours: int = 48) -> None:
    cutoff = time.time() - keep_hours * 3600
    for p in CACHE_DIR.glob("*.h5"):
        if p.stat().st_mtime < cutoff:
            p.unlink(missing_ok=True)
