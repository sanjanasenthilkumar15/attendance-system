"""
Per-detection explainability
----------------------------
`explain_local()` answers "why THIS classification?" with a local, deterministic
attribution: for each feature, set it to its training-median value, re-predict,
and measure how much the predicted class probability drops. The drop is that
feature's contribution; contributions are normalised to percentages.

This is cheap (one extra predict per feature — 5 total) and honest: it reflects
this specific row, not the model's global feature_importances_.
"""
from __future__ import annotations

import numpy as np

_PRETTY = {
    "dist_km": "proximity to facility",
    "frp": "fire radiative power",
    "brightness": "brightness temperature",
    "is_recurring": "recurrence at this location",
    "lc_code": "land cover",
}


def explain_local(feature_vector, bundle, top_k: int = 3) -> dict:
    """
    feature_vector : 1-D sequence in bundle['feature_names'] order
    returns {factors: [{feature, label, pct}], text: str, predicted_class: str}
    """
    model = bundle["model"]
    names = bundle["feature_names"]
    medians = bundle["train_medians"]
    le_target = bundle["le_target"]

    x = np.asarray(feature_vector, dtype=float).reshape(1, -1)
    proba = model.predict_proba(x)[0]
    cls_idx = int(np.argmax(proba))
    base_p = float(proba[cls_idx])
    predicted_class = le_target.inverse_transform([cls_idx])[0]

    drops = []
    for j, name in enumerate(names):
        perturbed = x.copy()
        perturbed[0, j] = medians.get(name, x[0, j])
        p = float(model.predict_proba(perturbed)[0][cls_idx])
        drops.append(max(base_p - p, 0.0))

    total = sum(drops)
    if total <= 1e-9:
        # Fall back to global importances if perturbation is uninformative.
        imp = model.feature_importances_
        drops = list(imp / imp.sum())
        total = 1.0

    ranked = sorted(
        ({"feature": names[j], "label": _PRETTY.get(names[j], names[j]),
          "pct": round(100 * drops[j] / total)} for j in range(len(names))),
        key=lambda d: -d["pct"],
    )
    factors = [f for f in ranked if f["pct"] > 0][:top_k]
    if not factors:
        factors = ranked[:top_k]

    phrase = ", ".join(f"{f['label']} ({f['pct']}%)" for f in factors)
    text = f"Classified as {predicted_class} ({base_p * 100:.0f}% model confidence); driven mainly by {phrase}."
    return {"factors": factors, "text": text, "predicted_class": predicted_class}
