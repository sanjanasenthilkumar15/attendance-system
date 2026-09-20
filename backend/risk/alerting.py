"""
What deserves an alert
----------------------
Risk severity alone made every persistent steel-plant pixel an alert: 43 "Medium" alerts, median FRP 2 MW, 29 of them
routine furnace heat for their site. An alert now needs a reason to act:

    critical   High risk (not routine plant heat), or heat that is abnormal for its facility (baseline: new-heat /
               above-normal), or a Medium industrial fire whose FRP is rising and already >= ROUTINE_ALERT_FRP
    warning    Medium risk on a wildfire / crop burn / mining / flare, or an industrial Medium with a real signal
               (rising FRP, abnormal baseline, or >= ROUTINE_ALERT_FRP MW)
    none       everything else - in particular routine or too-faint-to-judge heat at an established plant

Every row gets a plain-language reason, including why it was NOT alerted, so the operator can see the logic.
"""
from __future__ import annotations

RISING_MIN_FRP = 5.0                # a 'rising' trend on a 1-2 MW pixel is noise
ROUTINE_ALERT_FRP = 20.0            # MW: an industrial site this hot is worth a look even if it is "routine"
INDUSTRIAL = ("Industrial Fire", "Gas Flare", "Mining Thermal Activity")
ABNORMAL = ("new-heat", "elevated", "sporadic")


def alert_info(r: dict) -> dict:
    sev = r.get("severity") or "Low"
    cls = r.get("classification") or ""
    frp = float(r.get("frp") or 0.0)
    base = r.get("baseline_status")
    rising = r.get("frp_trend") == "rising"
    industrial = cls in INDUSTRIAL
    insat = str(r.get("satellite") or "").startswith("INSAT")
    fac = r.get("nearest_facility_name") or "this site"

    if r.get("feedback") == "false_alarm":
        return {"level": None, "reason": "marked as a false alarm by an operator"}
    if sev == "Low":
        return {"level": None, "reason": "low risk"}
    if industrial and base in ABNORMAL:
        why = {"new-heat": f"no thermal history at {fac} in 2024", "elevated": f"FRP far above {fac}'s normal range",
               "sporadic": f"{fac} has no steady heat signature - past heat was short-lived fires"}[base]
        return {"level": "critical", "reason": f"abnormal for its site: {why}"}
    if sev == "High":
        if industrial and base == "routine" and frp < ROUTINE_ALERT_FRP and not rising and not insat:
            return {"level": "warning", "reason": f"high risk score, but routine heat for {fac} at {frp:.0f} MW"}
        return {"level": "critical", "reason": f"high risk ({r.get('risk_score')}), FRP {frp:.0f} MW"}
    # Medium
    if industrial:
        if rising and frp >= RISING_MIN_FRP:
            return {"level": "critical" if frp >= ROUTINE_ALERT_FRP else "warning",
                    "reason": f"FRP rising across passes (now {frp:.0f} MW)"}
        if frp >= ROUTINE_ALERT_FRP:
            return {"level": "warning", "reason": f"FRP {frp:.0f} MW is high for a Medium industrial detection"}
        if insat:
            return {"level": "warning", "reason": "large fire seen by INSAT (confirmed in 2 scans)"}
        if cls == "Mining Thermal Activity" and base in (None, "new-heat"):
            return {"level": "warning", "reason": "mining thermal activity without a site baseline"}
        if base == "routine":
            return {"level": None, "reason": f"routine heat for {fac} - not alerted"}
        if base == "unassessed":
            return {"level": None, "reason": "faint heat at an industrial site - too faint for the baseline to judge, not alerted"}
        return {"level": None, "reason": "faint industrial heat with no abnormal signal - not alerted"}
    return {"level": "warning", "reason": f"Medium risk {cls.lower()}"}
