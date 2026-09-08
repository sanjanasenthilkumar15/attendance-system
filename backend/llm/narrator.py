"""
Analyst-note narrator
---------------------
`narrate(row)` turns one classified hotspot into a short plain-English note.
Gemini when reachable; a deterministic template (built from the model's own
per-feature explanation) otherwise. Always returns {text, source}.
"""
from __future__ import annotations

import logging

from llm.gemini_client import generate_text

logger = logging.getLogger(__name__)

_SYSTEM = (
    "You are an industrial-hazard / wildfire analyst. You are given structured "
    "facts about ONE satellite thermal detection. Write one concise sentence "
    "(<= 35 words) stating what it most likely is and the single strongest "
    "reason, then optionally one short sentence on risk. Plain text only, no "
    "preamble, no lists, no markdown."
)


def _facts(row: dict) -> str:
    def g(k, d="?"):
        v = row.get(k)
        return d if v is None or v == "" else v

    return "; ".join(
        [
            f"model_class={g('classification')}",
            f"model_confidence={g('confidence_score')}%",
            f"FRP={g('frp')}MW",
            f"brightness_temp={g('brightness')}K",
            f"nearest_facility={g('nearest_facility_name')}"
            f" ({g('nearest_facility_dist_km')}km, type={g('nearest_facility_type')})",
            f"land_cover={g('land_cover')}",
            f"persistent={'yes' if row.get('is_persistent') else 'no'}",
            f"wind={g('wind_speed_ms')}m/s",
            f"risk={g('risk_score')}({g('severity')})",
            f"acq={g('acq_date')} {g('acq_time')}Z",
        ]
    )


def _template(row: dict) -> str:
    bits: list[str] = []
    base = (row.get("explanation") or "").strip()
    if base:
        bits.append(base)
    else:
        bits.append(f"Model classified this as {row.get('classification', 'a thermal anomaly')}.")
    fac = row.get("nearest_facility_name")
    dist = row.get("nearest_facility_dist_km")
    if fac and fac != "N/A" and dist is not None:
        bits.append(f"Nearest facility: {fac} ({dist} km).")
    if row.get("is_persistent"):
        bits.append("Recurring on 3+ days — persistent source.")
    if row.get("severity") in ("High", "Medium"):
        bits.append(f"{row.get('severity')} risk ({row.get('risk_score')}).")
    return " ".join(bits)


def narrate(row: dict) -> dict:
    text = generate_text(f"Facts: {_facts(row)}", system=_SYSTEM)
    if text:
        return {"text": text, "source": "gemini"}
    return {"text": _template(row), "source": "template"}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    demo = {
        "classification": "Industrial Fire", "confidence_score": 98, "frp": 142.5,
        "brightness": 358.2, "nearest_facility_name": "Jamnagar Reliance Refinery",
        "nearest_facility_dist_km": 0.0, "nearest_facility_type": "Oil & Gas",
        "land_cover": "Built-up", "is_persistent": 1, "wind_speed_ms": 3.1,
        "risk_score": 78.0, "severity": "High", "acq_date": "2024-02-10",
        "acq_time": "0345", "explanation": "Classified as Industrial Fire (98% model confidence); driven mainly by FRP (56%), brightness temperature (33%).",
    }
    print(narrate(demo))
