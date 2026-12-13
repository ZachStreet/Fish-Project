"""Analysis: dark-vessel candidates, monthly baselines, hotspots, validation.

Language rule, enforced in the outputs: a detection is a "dark-vessel
candidate", never an "illegal vessel". GFW labels every event as apparent.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import boundaries, config

EARTH_KM = 6371.0088


def haversine_km(lat1, lon1, lat2, lon2):
    """Great-circle distance; works on scalars or numpy arrays."""
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = (np.sin((lat2 - lat1) / 2) ** 2
         + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2)
    return 2 * EARTH_KM * np.arcsin(np.sqrt(a))


# ---------------------------------------------------------------------------
# Candidates
# ---------------------------------------------------------------------------


def dark_candidates(detections: pd.DataFrame, with_boundaries: bool = True) -> pd.DataFrame:
    """Unmatched radar and optical detections, with context columns added."""
    if detections.empty:
        return detections.assign(month=[], region=[], in_mou_box=[], km_to_eez_line=[])
    d = detections[~detections["matched"].astype(bool)].copy()
    d["date"] = pd.to_datetime(d["date"])
    d["month"] = d["date"].dt.to_period("M").dt.to_timestamp()
    d["region"] = [config.region_for(lo, la) for lo, la in zip(d["lon"], d["lat"])]
    if with_boundaries:
        d["in_mou_box"] = [boundaries.in_mou_box(lo, la) for lo, la in zip(d["lon"], d["lat"])]
        d["km_to_eez_line"] = [boundaries.km_to_eez_line(lo, la) for lo, la in zip(d["lon"], d["lat"])]
    else:
        d["in_mou_box"] = None
        d["km_to_eez_line"] = None
    return d.reset_index(drop=True)


def coverage(detections: pd.DataFrame) -> pd.DataFrame:
    """Days with any detection (matched or not) per month and source.

    A proxy for satellite coverage: a quiet month with few imaged days is a
    gap in the data, not a quiet sea.
    """
    if detections.empty:
        return pd.DataFrame(columns=["month", "source", "aoi", "days_with_data"])
    d = detections.assign(date=pd.to_datetime(detections["date"]))
    d["month"] = d["date"].dt.to_period("M").dt.to_timestamp()
    return (d.groupby(["month", "source", "aoi"])["date"].nunique()
             .rename("days_with_data").reset_index())


# ---------------------------------------------------------------------------
# Monthly picture and anomaly flags
# ---------------------------------------------------------------------------


def poisson_upper_tail(k: int, mu: float) -> float:
    """P(X >= k) for X ~ Poisson(mu)."""
    if mu <= 0:
        return 0.0 if k > 0 else 1.0
    term = math.exp(-mu)
    cdf = term
    for i in range(1, int(k)):
        term *= mu / i
        cdf += term
    return max(0.0, 1.0 - cdf) if k > 0 else 1.0


def monthly(cands: pd.DataFrame, events: pd.DataFrame, gt: pd.DataFrame,
            params: config.AnalysisParams = config.PARAMS) -> pd.DataFrame:
    """One row per month and region: candidates, events, apprehensions, flags."""
    frames = []
    if not cands.empty:
        c = (cands.groupby(["month", "region", "source"])["detections"].sum()
             .unstack("source", fill_value=0).reset_index())
        c.columns.name = None
        c = c.rename(columns={"sar": "sar_candidates", "s2": "optical_candidates"})
        frames.append(c)
    if not events.empty:
        e = events.copy()
        e["month"] = pd.to_datetime(e["start"]).dt.to_period("M").dt.to_timestamp()
        e["region"] = [config.region_for(lo, la) if pd.notna(lo) else r
                       for lo, la, r in zip(e["lon"], e["lat"], e["aoi"])]
        ev = (e.groupby(["month", "region", "type"]).size()
              .unstack("type", fill_value=0).reset_index())
        ev.columns.name = None
        ev = ev.rename(columns={"gap": "ais_gaps", "encounter": "encounters", "loitering": "loitering"})
        frames.append(ev)
    if not gt.empty:
        g = gt.assign(month=gt["apprehension_date"].dt.to_period("M").dt.to_timestamp())
        frames.append(g.groupby(["month", "region"])["vessels"].sum()
                      .rename("apprehended_vessels").reset_index())
    if not frames:
        return pd.DataFrame()
    out = frames[0]
    for f in frames[1:]:
        out = out.merge(f, on=["month", "region"], how="outer")
    for col in ["sar_candidates", "optical_candidates", "ais_gaps", "encounters",
                "loitering", "apprehended_vessels"]:
        if col not in out:
            out[col] = 0
    out = out.fillna(0).sort_values(["region", "month"]).reset_index(drop=True)
    out["candidates"] = out["sar_candidates"] + out["optical_candidates"]

    # Baseline: mean of the previous 12 months in the same region (needs 3+).
    out["expected_candidates"] = np.nan
    out["p_high"] = np.nan
    # No satellite data means no baseline: leave it empty rather than "0 expected".
    for _, grp in ([] if cands.empty else out.groupby("region")):
        for idx, row in grp.iterrows():
            m = row["month"]
            prior = grp[(grp["month"] < m) & (grp["month"] >= m - pd.DateOffset(months=12))]["candidates"]
            if len(prior) >= 3:
                mu = float(prior.mean())
                out.loc[idx, "expected_candidates"] = round(mu, 2)
                out.loc[idx, "p_high"] = poisson_upper_tail(int(row["candidates"]), mu)
    out["unusually_high"] = out["p_high"] < params.anomaly_p
    return out


def hotspots(cands: pd.DataFrame, top: int = 15,
             params: config.AnalysisParams = config.PARAMS) -> pd.DataFrame:
    if cands.empty:
        return pd.DataFrame(columns=["cell_lat", "cell_lon", "candidates", "region"])
    s = params.hotspot_cell_deg
    h = cands.assign(
        cell_lat=(np.floor(cands["lat"] / s) * s + s / 2).round(3),
        cell_lon=(np.floor(cands["lon"] / s) * s + s / 2).round(3),
    )
    h = (h.groupby(["cell_lat", "cell_lon"])["detections"].sum()
          .rename("candidates").reset_index()
          .sort_values("candidates", ascending=False).head(top))
    h["region"] = [config.region_for(lo, la) for lo, la in zip(h["cell_lon"], h["cell_lat"])]
    return h.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Validation against announced apprehensions
# ---------------------------------------------------------------------------


@dataclass
class ValidationResult:
    n_events: int
    hits: int
    hit_rate: float | None
    null_hit_rate: float | None
    lift: float | None
    per_event: pd.DataFrame
    params: dict

    @property
    def p_value(self) -> float | None:
        """One-sided chance of at least this many hits if only the chance rate applied."""
        if not self.n_events or self.null_hit_rate is None:
            return None
        return binom_upper_tail(self.hits, self.n_events, self.null_hit_rate)

    def summary(self) -> dict:
        return {
            "n_events": self.n_events,
            "hits": self.hits,
            "hit_rate": self.hit_rate,
            "null_hit_rate": self.null_hit_rate,
            "lift": self.lift,
            "p_value": self.p_value,
            "verdict": verdict(self.p_value),
            **self.params,
        }


def binom_upper_tail(k: int, n: int, p: float) -> float:
    """P(X >= k) for X ~ Binomial(n, p)."""
    p = min(max(p, 0.0), 1.0)
    return float(min(1.0, sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(max(k, 0), n + 1))))


def verdict(p_value: float | None) -> str:
    """Plain-language reading of the validation test (one-sided, alpha 0.05)."""
    if p_value is None:
        return "Not enough data to test yet."
    if p_value < 0.001:
        return "Better than chance (p < 0.001)."
    if p_value < 0.05:
        return f"Better than chance (p = {p_value:.3f})."
    return f"Not yet distinguishable from chance (p = {p_value:.2f})."


def _hits(cands: pd.DataFrame, gt: pd.DataFrame, radius: float, window: int,
          shift_days: int = 0) -> pd.Series:
    out = []
    c_dates = cands["date"].values.astype("datetime64[D]")
    for _, ev in gt.iterrows():
        d = np.datetime64(ev["apprehension_date"].date()) + np.timedelta64(shift_days, "D")
        in_window = (c_dates <= d) & (c_dates >= d - np.timedelta64(window, "D"))
        if not in_window.any():
            out.append(False)
            continue
        sub = cands[in_window]
        dist = haversine_km(ev["lat"], ev["lon"], sub["lat"].values, sub["lon"].values)
        out.append(bool((dist <= radius).any()))
    return pd.Series(out, index=gt.index)


def validate(cands: pd.DataFrame, gt: pd.DataFrame,
             params: config.AnalysisParams = config.PARAMS) -> ValidationResult:
    """Share of apprehensions preceded by a nearby candidate, against chance."""
    p = {"hit_radius_km": params.hit_radius_km, "hit_window_days": params.hit_window_days,
         "null_shifts_days": list(params.null_shifts_days)}
    usable = gt[gt["loc_precision"].isin(params.validation_precisions)].dropna(subset=["lat", "lon"])
    if cands.empty or usable.empty:
        return ValidationResult(0, 0, None, None, None, usable.assign(hit=[]) if usable.empty else usable, p)
    first, last = cands["date"].min(), cands["date"].max()
    usable = usable[(usable["apprehension_date"] >= first + pd.Timedelta(days=params.hit_window_days))
                    & (usable["apprehension_date"] <= last)]
    if usable.empty:
        return ValidationResult(0, 0, None, None, None, usable.assign(hit=[]), p)
    hits = _hits(cands, usable, params.hit_radius_km, params.hit_window_days)
    null_rates = [
        _hits(cands, usable, params.hit_radius_km, params.hit_window_days, s).mean()
        for s in params.null_shifts_days
    ]
    rate = float(hits.mean())
    null = float(np.mean(null_rates))
    lift = rate / null if null > 0 else None
    per = usable[["event_id", "apprehension_date", "gazetteer_place", "region"]].assign(hit=hits.values)
    return ValidationResult(len(usable), int(hits.sum()), rate, null, lift, per, p)


# ---------------------------------------------------------------------------
# Publication guardrail
# ---------------------------------------------------------------------------


def publishable(df: pd.DataFrame, date_col: str, today: pd.Timestamp | None = None,
                lag_days: int = config.PUBLICATION_LAG_DAYS) -> pd.DataFrame:
    """Drop rows newer than the publication lag."""
    if df.empty:
        return df
    today = today or pd.Timestamp.today().normalize()
    cutoff = today - pd.Timedelta(days=lag_days)
    return df[pd.to_datetime(df[date_col]) <= cutoff]
