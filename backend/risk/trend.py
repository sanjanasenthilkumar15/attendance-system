"""
FRP trend
---------
Given a cluster's per-day mean FRP series, decide whether it is rising, falling,
stable, or has too little data. A stable gas flare should read "stable"; a
growing industrial fire should read "rising".

Uses scipy.stats.linregress (least-squares slope + p-value); falls back to a
plain slope if scipy is unavailable.
"""
from __future__ import annotations

import math
from typing import Sequence

MIN_POINTS = 3
P_THRESHOLD = 0.10


def compute_frp_trend(days: Sequence, frps: Sequence, p_threshold: float = P_THRESHOLD) -> str:
    pairs = [
        (i, float(f))
        for i, f in enumerate(frps)
        if f is not None and not (isinstance(f, float) and math.isnan(f))
    ]
    if len(pairs) < MIN_POINTS:
        return "insufficient_data"

    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    if max(ys) - min(ys) < 1e-6:
        return "stable"

    slope, pvalue = _fit(xs, ys)
    if math.isnan(slope):
        return "stable"
    if not math.isnan(pvalue) and pvalue > p_threshold:
        return "stable"
    return "rising" if slope > 0 else "falling"


def _fit(xs: list[float], ys: list[float]) -> tuple[float, float]:
    try:
        from scipy.stats import linregress

        res = linregress(xs, ys)
        return float(res.slope), float(res.pvalue)
    except Exception:  # noqa: BLE001
        n = len(xs)
        mx = sum(xs) / n
        my = sum(ys) / n
        den = sum((x - mx) ** 2 for x in xs) or 1e-9
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
        return slope, float("nan")


if __name__ == "__main__":
    print("rising :", compute_frp_trend(["d1", "d2", "d3", "d4"], [10, 20, 32, 45]))
    print("falling:", compute_frp_trend(["d1", "d2", "d3", "d4"], [80, 60, 45, 30]))
    print("stable :", compute_frp_trend(["d1", "d2", "d3", "d4"], [50, 52, 49, 51]))
    print("few    :", compute_frp_trend(["d1", "d2"], [10, 20]))
