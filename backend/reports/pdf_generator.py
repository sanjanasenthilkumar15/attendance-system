"""
Situational report — PDF
------------------------
`build_report_pdf()` returns the bytes of a one/two-page A4 report:
KPIs, severity + classification charts, top high-risk events, data-source
status, and the honest model disclaimer.
"""
from __future__ import annotations

import io
import logging
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


def _collect() -> dict:
    from config import settings
    from db.database import (
        get_active_hotspots, get_clusters, get_source_status, get_stats,
    )

    active = get_active_hotspots(days=settings.active_window_days, limit=8000)
    sev = {"High": 0, "Medium": 0, "Low": 0}
    cls: dict[str, int] = {}
    for r in active:
        s = r.get("severity") or "Low"
        sev[s] = sev.get(s, 0) + 1
        c = r.get("classification") or "Unclassified Thermal Anomaly"
        cls[c] = cls.get(c, 0) + 1
    return {
        "stats": get_stats(),
        "sev": sev,
        "cls": cls,
        "active": active,
        "clusters": get_clusters(limit=3000),
        "sources": get_source_status(),
        "aoi": settings.bbox,
        "window": settings.active_window_days,
    }


def _chart(sev: dict, cls: dict) -> io.BytesIO:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(7.4, 2.7))
    axes[0].bar(list(sev.keys()), list(sev.values()),
                color=["#dc2626", "#f59e0b", "#16a34a"])
    axes[0].set_title("Severity (active window)", fontsize=9)
    axes[0].tick_params(labelsize=8)

    order = sorted(cls, key=cls.get, reverse=True)[:6][::-1]
    axes[1].barh(order, [cls[k] for k in order], color="#2563eb")
    axes[1].set_title("Classification", fontsize=9)
    axes[1].tick_params(labelsize=7)

    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    plt.close(fig)
    buf.seek(0)
    return buf


def build_report_pdf() -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (
        Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle,
    )

    d = _collect()
    stats, sev, cls = d["stats"], d["sev"], d["cls"]

    styles = getSampleStyleSheet()
    small = ParagraphStyle("small", parent=styles["BodyText"], fontSize=8,
                           textColor=colors.grey)
    hdr = TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1e293b")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 7.6),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#cbd5e1")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1),
         [colors.white, colors.HexColor("#f1f5f9")]),
    ])

    out = io.BytesIO()
    doc = SimpleDocTemplate(
        out, pagesize=A4, topMargin=16 * mm, bottomMargin=16 * mm,
        leftMargin=16 * mm, rightMargin=16 * mm,
        title="Industrial Fire Monitoring — Situational Report",
    )
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    story = [
        Paragraph("Industrial Fire Detection &amp; Monitoring", styles["Title"]),
        Paragraph(
            f"Situational report &middot; generated {now} &middot; last "
            f"{d['window']} days &middot; AOI {d['aoi']['west']},{d['aoi']['south']} "
            f"&rarr; {d['aoi']['east']},{d['aoi']['north']}",
            small,
        ),
        Spacer(1, 8),
    ]

    kpis = [
        ("Active detections", stats["total_hotspots"]),
        ("High severity", sev["High"]),
        ("Industrial fires", stats["industrial_fires"]),
        ("Gas flares", stats["gas_flares"]),
        ("Persistent sources", stats["persistent_sources"]),
        ("Clusters w/ rising FRP", stats["rising_trend_events"]),
        ("Facilities indexed", stats["facilities_indexed"]),
        ("Clusters tracked", stats["clusters"]),
    ]
    kt = Table([["Metric", "Value"]] + [[k, str(v)] for k, v in kpis],
               colWidths=[95 * mm, 40 * mm])
    kt.setStyle(hdr)
    story += [kt, Spacer(1, 10),
              Image(_chart(sev, cls), width=175 * mm, height=64 * mm),
              Spacer(1, 10),
              Paragraph("Top high-risk events", styles["Heading2"])]

    top = sorted(d["active"], key=lambda r: -(r["risk_score"] or 0))[:14]
    rows = [["Risk", "Class", "FRP", "Nearest facility (km)", "Trend", "Date"]]
    for r in top:
        rows.append([
            f'{(r["risk_score"] or 0):.0f} {(r["severity"] or "?")[0]}',
            (r["classification"] or "")[:20],
            f'{(r["frp"] or 0):.0f}',
            f'{(r["nearest_facility_name"] or "-")[:24]} '
            f'({(r["nearest_facility_dist_km"] or 0):.1f})',
            (r["frp_trend"] or "-")[:5],
            r["acq_date"] or "-",
        ])
    et = Table(rows, colWidths=[15 * mm, 32 * mm, 12 * mm, 68 * mm, 14 * mm, 22 * mm])
    et.setStyle(hdr)
    story += [et, Spacer(1, 10),
              Paragraph("Data source status", styles["Heading2"])]

    srows = [["Source", "Status", "Detail"]] + [
        [s["source"], s["status"], (s["detail"] or "")[:78]] for s in d["sources"]
    ] or [["Source", "Status", "Detail"], ["—", "no runs yet", ""]]
    stt = Table(srows, colWidths=[32 * mm, 24 * mm, 112 * mm])
    stt.setStyle(hdr)
    story += [
        stt, Spacer(1, 8),
        Paragraph(
            "Classification uses a RandomForest trained on literature-grounded "
            "synthetic data (see model_card.json), validated directionally against "
            "real incidents. Land cover: ESA WorldCover 10 m. Wind: Open-Meteo. "
            "Facilities: OpenStreetMap. Advisory only — not for operational dispatch.",
            small,
        ),
    ]
    doc.build(story)
    return out.getvalue()


if __name__ == "__main__":
    from config import settings

    p = settings.backend_dir / "situational_report.pdf"
    p.write_bytes(build_report_pdf())
    print("wrote", p)
