"""
Pyro — data-grounded assistant
------------------------------
`answer(question, history)` responds using ONLY a live context block built from
the database (stats, top risks, persistent/rising clusters, source health).
Gemini phrases the answer; if Gemini is unavailable a rule-based responder
handles the common questions from the same context. Never free-associates.
"""
from __future__ import annotations

import logging

from llm.gemini_client import generate_text

logger = logging.getLogger(__name__)

_SYSTEM = (
    "You are Pyro, the assistant for an industrial fire detection & monitoring "
    "system. Answer ONLY from the CONTEXT block. If the answer is not in the "
    "context, say you don't have that data. Be concise (max 4 sentences), plain "
    "text, no markdown. Never invent numbers, place names, or events."
)


def _context() -> dict:
    from db.database import (
        get_active_hotspots, get_clusters, get_source_status, get_stats,
    )
    from config import settings

    stats = get_stats()
    active = get_active_hotspots(days=settings.active_window_days, limit=8000)
    top = sorted(active, key=lambda r: -(r["risk_score"] or 0))[:6]
    clusters = get_clusters(limit=3000)
    rising = [c for c in clusters if c.get("frp_trend") == "rising"]
    return {
        "stats": stats,
        "top": top,
        "rising_clusters": rising,
        "sources": get_source_status(),
        "window": settings.active_window_days,
    }


def _context_text(ctx: dict) -> str:
    s = ctx["stats"]
    lines = [
        f"WINDOW: last {ctx['window']} days",
        f"TOTALS: {s['total_hotspots']} active detections, "
        f"{s['high_risk_events']} high-severity, {s['industrial_fires']} industrial "
        f"fires, {s['gas_flares']} gas flares, {s['persistent_sources']} persistent "
        f"sources, {s['rising_trend_events']} clusters with rising FRP, "
        f"{s['clusters']} clusters tracked, {s['facilities_indexed']} facilities.",
        "TOP RISK EVENTS:",
    ]
    for r in ctx["top"]:
        lines.append(
            f"  - {r['classification']} risk {r['risk_score']:.0f} ({r['severity']}), "
            f"FRP {r['frp'] or 0:.0f} MW, {r['nearest_facility_dist_km'] or 0:.1f} km "
            f"from {r['nearest_facility_name'] or 'n/a'}, trend {r['frp_trend'] or 'n/a'}, "
            f"{r['acq_date']}."
        )
    if ctx["rising_clusters"]:
        lines.append("CLUSTERS WITH RISING FRP:")
        for c in ctx["rising_clusters"][:6]:
            lines.append(
                f"  - cluster #{c['cluster_id']} near {c['nearest_facility_name'] or 'n/a'}, "
                f"mean FRP {c['mean_frp'] or 0:.0f}, {c['unique_days']} days."
            )
    lines.append("DATA SOURCE HEALTH:")
    for x in ctx["sources"]:
        lines.append(f"  - {x['source']}: {x['status']} ({x['detail'] or ''})")
    return "\n".join(lines)


def _rule_based(q: str, ctx: dict) -> str:
    s = ctx["stats"]
    ql = q.lower()

    def has(*w):
        return any(x in ql for x in w)

    if has("source", "status", "live", "offline", "working"):
        return "Data sources: " + "; ".join(
            f"{x['source']} {x['status']}" for x in ctx["sources"]
        ) + "."
    if has("top", "highest", "worst", "biggest", "most severe"):
        if not ctx["top"]:
            return "No active detections right now."
        return "Top risks: " + "; ".join(
            f"{r['classification']} ({r['risk_score']:.0f}, {r['frp'] or 0:.0f} MW near "
            f"{r['nearest_facility_name'] or 'n/a'})" for r in ctx["top"][:3]
        ) + "."
    if has("rising", "getting worse", "growing", "escalat"):
        n = s["rising_trend_events"]
        return (f"{n} cluster(s) currently show rising FRP." if n else
                "No clusters are showing a rising FRP trend right now.")
    if has("persistent", "recurring", "3 day", "three day"):
        return f"{s['persistent_sources']} detections belong to persistent clusters (seen 3+ unique days)."
    if has("industrial fire"):
        return f"{s['industrial_fires']} detections are classified as industrial fires."
    if has("gas flare", "flare"):
        return f"{s['gas_flares']} detections are classified as gas flares."
    if has("high", "severe", "alert", "danger"):
        return f"{s['high_risk_events']} high-severity events in the last {ctx['window']} days."
    if has("facilit", "plant", "refiner"):
        return f"{s['facilities_indexed']} industrial facilities are indexed."
    if has("how many", "count", "total", "number of"):
        return (f"{s['total_hotspots']} active detections: {s['industrial_fires']} "
                f"industrial fires, {s['gas_flares']} gas flares, "
                f"{s['high_risk_events']} high severity.")
    return ("I can answer from current data — try asking about high-severity "
            "events, top risks, persistent or rising clusters, or data-source status. "
            "(The language model is offline, so I'm limited to summary figures.)")


def answer(question: str, history: list[dict] | None = None) -> dict:
    ctx = _context()
    ctx_text = _context_text(ctx)

    convo = ""
    for m in (history or [])[-6:]:
        role = "User" if m.get("role") == "user" else "Pyro"
        convo += f"{role}: {m.get('text', '')}\n"

    prompt = (
        f"CONTEXT:\n{ctx_text}\n\n"
        f"{('CONVERSATION SO FAR:' + chr(10) + convo + chr(10)) if convo else ''}"
        f"User question: {question}"
    )
    text = generate_text(prompt, system=_SYSTEM)
    if text:
        return {"text": text, "source": "gemini"}
    return {"text": _rule_based(question, ctx), "source": "rules"}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    for q in ["How many high severity events?", "What are the top risks?",
              "Are any fires getting worse?", "Is FIRMS live?"]:
        print(f"Q: {q}\nA: {answer(q)}\n")
