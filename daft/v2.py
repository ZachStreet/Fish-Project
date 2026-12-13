"""Version 2 analysis, registered 14 December 2026 (docs/METHODS.md).

    clean() -> exposure rates per window -> time-stratified case-crossover -> leads

Every parameter comes from config.V2, which mirrors the registration. Results
are computed only from data older than the publication lag.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from . import analysis, boundaries, config

P = config.V2
EARTH_R_KM = 6371.0088
WINDOW_COLS = ["hazard"] + [f"c{s:+d}" for s in P.control_shifts_days]


class V2Unavailable(RuntimeError):
    """Version 2 cannot be computed honestly (for example, no EEZ polygon)."""


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def _read_kind(kind: str, raw: Path) -> pd.DataFrame:
    d = raw / kind
    files = sorted(d.rglob("*.csv.gz")) if d.exists() else []
    frames = [f for f in (pd.read_csv(x) for x in files) if not f.empty]
    if not frames:
        return pd.DataFrame(columns=["date", "lat", "lon", "detections", "matched", "source", "aoi"])
    df = pd.concat(frames, ignore_index=True)
    df["date"] = pd.to_datetime(df["date"])
    df["matched"] = df["matched"].astype(str).str.lower().isin(["true", "1"])
    return df


LENGTH_FILTER_FLAG = "UNSUPPORTED.txt"


def load_inputs(raw: Path = config.RAW, today: pd.Timestamp | None = None) -> dict:
    """Detections by role, trimmed to the publication lag.

    primary   unmatched optical, length < 20 m (or the registered fallback)
    s2        unmatched optical, any length
    sar       unmatched radar
    cov_s2    every optical detection: tells an imaged day from an empty one
    cov_sar   every radar detection
    """
    sar = _read_kind("sar", raw)
    s2 = _read_kind("s2", raw)
    s2_small = _read_kind("s2_small", raw)
    s2_all = _read_kind("s2_all", raw)
    flag = raw / "s2_small" / LENGTH_FILTER_FLAG
    fallback = flag.exists() or s2_small.empty
    out = {
        "primary": s2 if fallback else s2_small,
        "s2": s2,
        "sar": sar[~sar["matched"]] if not sar.empty else sar,
        # If the all-detections fetch is missing, unmatched detections are a (weaker) coverage proxy.
        "cov_s2": s2_all if not s2_all.empty else s2,
        "cov_sar": sar,
    }
    out = {k: analysis.publishable(v, "date", today) if not v.empty else v for k, v in out.items()}
    out["primary_label"] = ("unmatched optical detections, any length (registered fallback: "
                            "length filter unavailable)") if fallback else \
        "unmatched optical detections under 20 m"
    out["fallback"] = fallback
    out["coverage_proxy"] = s2_all.empty
    return out


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------


def haversine_km(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = (np.sin((lat2 - lat1) / 2) ** 2
         + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2)
    return 2 * EARTH_R_KM * np.arcsin(np.sqrt(np.clip(a, 0, 1)))


def _cell(v, size):
    return np.floor(np.asarray(v, float) / size) * size + size / 2


# ---------------------------------------------------------------------------
# Cleaning
# ---------------------------------------------------------------------------


@dataclass
class Cleaned:
    data: pd.DataFrame
    stages: list = field(default_factory=list)   # (label, detections remaining)
    notes: list = field(default_factory=list)


def _total(df) -> int:
    return int(df["detections"].sum()) if len(df) else 0


def persistent_cells(df: pd.DataFrame, months_with_data: int) -> set:
    """0.05 degree cells with detections in at least 75% of the sensor's months."""
    if df.empty or months_with_data < P.persist_min_months:
        return set()
    c = df.assign(cy=_cell(df["lat"], P.persist_cell_deg).round(3),
                  cx=_cell(df["lon"], P.persist_cell_deg).round(3),
                  m=df["date"].dt.to_period("M"))
    share = c.groupby(["cy", "cx"])["m"].nunique() / months_with_data
    return set(share[share >= P.persist_share].index)


def clean(df: pd.DataFrame, coverage: pd.DataFrame, require_eez: bool = True) -> Cleaned:
    """Registered cleaning steps, in order, with counts after each."""
    out = Cleaned(df.copy())
    d = out.data
    out.stages.append(("unmatched detections in the study areas", _total(d)))
    if d.empty:
        return out

    inside = boundaries.in_au_eez(d["lon"].values, d["lat"].values)
    if inside is None:
        if require_eez:
            raise V2Unavailable("Australia's EEZ polygon is not loaded, so version 2 is not computed")
        out.notes.append("EEZ polygon missing: Australian-side filter NOT applied (test mode only)")
    else:
        d = d[inside]
    out.stages.append(("on Australia's side (inside its EEZ)", _total(d)))

    mou = boundaries.in_mou_box_xy(d["lon"].values, d["lat"].values) if len(d) else None
    if mou is None and len(d):
        out.notes.append("MoU Box not loaded: its detections could not be removed")
    elif len(d):
        d = d[~mou]
    out.stages.append(("outside the MoU Box", _total(d)))

    ports = boundaries.ports()
    if ports and len(d):
        near = np.zeros(len(d), bool)
        for p in ports:
            near |= haversine_km(d["lat"].values, d["lon"].values, p["lat"], p["lon"]) <= P.port_buffer_km
        d = d[~near]
    elif not ports:
        out.notes.append("port list not loaded: port exclusion skipped")
    out.stages.append((f"more than {P.port_buffer_km:g} km from a listed port", _total(d)))

    months = coverage["date"].dt.to_period("M").nunique() if len(coverage) else d["date"].dt.to_period("M").nunique()
    busy = persistent_cells(d, months)
    if busy and len(d):
        key = list(zip(_cell(d["lat"], P.persist_cell_deg).round(3), _cell(d["lon"], P.persist_cell_deg).round(3)))
        d = d[[k not in busy for k in key]]
    out.stages.append((f"outside {len(busy)} always-busy cells", _total(d)))
    out.data = d.reset_index(drop=True)
    return out


# ---------------------------------------------------------------------------
# Window rates
# ---------------------------------------------------------------------------


class DayIndex:
    """Detections grouped by day for fast radius queries."""

    def __init__(self, df: pd.DataFrame, thin_deg: float | None = None):
        self.by_day = {}
        self.first = self.last = None
        if df.empty:
            return
        d = df[["date", "lat", "lon", "detections"]].copy()
        if thin_deg:
            d["lat"] = _cell(d["lat"], thin_deg)
            d["lon"] = _cell(d["lon"], thin_deg)
            d = d.groupby(["date", "lat", "lon"], as_index=False)["detections"].sum()
        for day, g in d.groupby("date"):
            self.by_day[pd.Timestamp(day).normalize()] = (g["lat"].values, g["lon"].values,
                                                           g["detections"].values)
        self.first = min(self.by_day) if self.by_day else None
        self.last = max(self.by_day) if self.by_day else None

    def count_within(self, day, lat, lon, km) -> float:
        hit = self.by_day.get(day)
        if hit is None:
            return 0.0
        m = haversine_km(hit[0], hit[1], lat, lon) <= km
        return float(hit[2][m].sum())

    def any_within(self, day, lat, lon, km) -> bool:
        hit = self.by_day.get(day)
        return hit is not None and bool((haversine_km(hit[0], hit[1], lat, lon) <= km).any())


def window_rate(exp: DayIndex, cov: DayIndex, lat, lon, days) -> tuple[float, int]:
    """(detections within the radius, imaged days) over the given days."""
    n, imaged = 0.0, 0
    for day in days:
        c = exp.count_within(day, lat, lon, P.radius_km)
        if c > 0 or cov.any_within(day, lat, lon, P.coverage_radius_km):
            imaged += 1
            n += c
    return n, imaged


# ---------------------------------------------------------------------------
# Case-crossover
# ---------------------------------------------------------------------------


@dataclass
class CCResult:
    label: str
    n_events: int                     # events whose windows fall in the record
    n_testable: int
    rate_ratio: float | None
    ci: tuple | None
    p_value: float | None
    hazard_days: int
    per_event: pd.DataFrame
    note: str = ""

    @property
    def verdict(self) -> str:
        if not self.n_testable:
            return "No testable events yet."
        if self.rate_ratio is None or np.isnan(self.rate_ratio):
            return "No detections near any testable event."
        return ("Better than chance" if self.p_value < P.alpha else "Not distinguishable from chance") + \
            (" (p < 0.001)." if self.p_value < 0.001 else f" (p = {self.p_value:.3f}).")

    def summary(self) -> dict:
        return {"label": self.label, "n_events": self.n_events, "n_testable": self.n_testable,
                "rate_ratio": self.rate_ratio, "ci95": self.ci, "p_value": self.p_value,
                "hazard_days": self.hazard_days, "verdict": self.verdict, "note": self.note}


def _rr(h, c):
    sh, sc = float(np.sum(h)), float(np.sum(c))
    if sc == 0:
        return float("inf") if sh > 0 else float("nan")
    return sh / sc


def case_crossover(exposure: pd.DataFrame, coverage: pd.DataFrame, events: pd.DataFrame,
                   hazard_days: int = P.hazard_days, precisions=("named", "approx"),
                   label: str = "primary", n_perm: int = P.n_permutations,
                   n_boot: int = P.n_bootstrap, seed: int = P.seed) -> CCResult:
    exp = DayIndex(exposure)
    cov = DayIndex(pd.concat([coverage, exposure], ignore_index=True), thin_deg=0.1)
    empty = pd.DataFrame(columns=["event_id", "apprehension_date", "gazetteer_place", "set",
                                  "hazard_rate", "mean_control_rate", "imaged_controls"])
    if cov.first is None or events.empty:
        return CCResult(label, 0, 0, None, None, None, hazard_days, empty)

    ev = events[events["loc_precision"].isin(precisions)].dropna(subset=["lat", "lon"])
    if "date_precision" in ev.columns:  # an event needs a single interception date to be tested
        ev = ev[ev["date_precision"].fillna("day") == "day"]
    lo = cov.first + pd.Timedelta(days=-min(P.control_shifts_days) + hazard_days)
    hi = cov.last - pd.Timedelta(days=max(P.control_shifts_days))
    ev = ev[(ev["apprehension_date"] >= lo) & (ev["apprehension_date"] <= hi)]

    rows, rates = [], []
    for e in ev.itertuples():
        t = pd.Timestamp(e.apprehension_date).normalize()
        r = []
        for shift in (0,) + tuple(P.control_shifts_days):
            days = [t + pd.Timedelta(days=shift - k) for k in range(1, hazard_days + 1)]
            n, imaged = window_rate(exp, cov, e.lat, e.lon, days)
            r.append(n / imaged if imaged else np.nan)
        r = np.array(r)
        n_ctrl = int(np.isfinite(r[1:]).sum())
        testable = np.isfinite(r[0]) and n_ctrl >= P.min_imaged_controls
        rows.append({"event_id": e.event_id, "apprehension_date": t, "gazetteer_place": e.gazetteer_place,
                     "set": "confirmatory" if t >= pd.Timestamp(P.confirmatory_from) else "retrospective",
                     "hazard_rate": r[0], "mean_control_rate": np.nanmean(r[1:]) if n_ctrl else np.nan,
                     "imaged_controls": n_ctrl, "testable": testable})
        if testable:
            rates.append(r)
    per = pd.DataFrame(rows) if rows else empty
    if not rates:
        return CCResult(label, len(ev), 0, None, None, None, hazard_days, per)

    R = np.vstack(rates)
    h = R[:, 0]
    c = np.nanmean(R[:, 1:], axis=1)
    rr = _rr(h, c)

    # Within-event permutation: any imaged window could have been the hazard.
    rng = np.random.default_rng(seed)
    valid = np.isfinite(R)
    m = valid.sum(axis=1)
    V = np.full_like(R, np.nan)
    for i in range(len(R)):
        V[i, : m[i]] = R[i, valid[i]]
    S = np.nansum(V, axis=1)
    k = np.floor(rng.random((n_perm, len(R))) * m).astype(int)
    H = V[np.arange(len(R)), k]
    C = (S - H) / (m - 1)
    sh, sc = H.sum(axis=1), C.sum(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        rr_perm = np.where(sc > 0, sh / sc, np.where(sh > 0, np.inf, np.nan))
    if np.isnan(rr):
        p = 1.0
    else:
        p = float((1 + np.sum(np.nan_to_num(rr_perm, nan=-1) >= rr)) / (n_perm + 1))

    # Bootstrap over events.
    idx = rng.integers(0, len(R), (n_boot, len(R)))
    bh, bc = h[idx].sum(axis=1), c[idx].sum(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        brr = np.where(bc > 0, bh / bc, np.nan)
    brr = brr[np.isfinite(brr)]
    ci = (float(np.percentile(brr, 2.5)), float(np.percentile(brr, 97.5))) if len(brr) > 20 else None
    return CCResult(label, len(ev), len(R), rr, ci, p, hazard_days, per)


# ---------------------------------------------------------------------------
# Leads
# ---------------------------------------------------------------------------


def leads(exposure: pd.DataFrame, coverage: pd.DataFrame, gt: pd.DataFrame, month: str) -> pd.DataFrame:
    """Unexplained activity in one month: unusual against the cell's own last 12 months."""
    cols = ["month", "lat", "lon", "detections", "imaged_days", "expected", "p_value", "baseline_imaged_days"]
    if exposure.empty:
        return pd.DataFrame(columns=cols)
    m0 = pd.Period(month, "M")
    start, end = m0.start_time, m0.end_time.normalize()
    b_start = (m0 - 12).start_time
    cov = DayIndex(pd.concat([coverage, exposure], ignore_index=True), thin_deg=0.1)
    if cov.first is None or cov.first > b_start + pd.Timedelta(days=7):
        return pd.DataFrame(columns=cols)  # the record does not yet hold 12 months of baseline
    s = config.PARAMS.hotspot_cell_deg
    e = exposure.assign(cy=_cell(exposure["lat"], s).round(3), cx=_cell(exposure["lon"], s).round(3))
    now = e[(e["date"] >= start) & (e["date"] <= end)]
    counts = now.groupby(["cy", "cx"])["detections"].sum()
    counts = counts[counts >= P.lead_min_detections]
    out = []
    month_days = pd.date_range(start, end, freq="D")
    base_days = pd.date_range(b_start, start - pd.Timedelta(days=1), freq="D")
    for (cy, cx), n in counts.items():
        d_now = sum(cov.any_within(d, cy, cx, P.coverage_radius_km) for d in month_days)
        d_base = sum(cov.any_within(d, cy, cx, P.coverage_radius_km) for d in base_days)
        b = e[(e["cy"] == cy) & (e["cx"] == cx) & (e["date"] >= b_start) & (e["date"] < start)]["detections"].sum()
        lam = b / d_base if d_base else 0.0
        expected = lam * d_now
        p = analysis.poisson_upper_tail(int(n), expected)
        if p >= P.lead_p:
            continue
        g = gt.dropna(subset=["lat", "lon"])
        near = g[(haversine_km(g["lat"].values, g["lon"].values, cy, cx) <= P.lead_exclusion_km)
                 & (g["apprehension_date"] >= start - pd.Timedelta(days=P.lead_exclusion_days))
                 & (g["apprehension_date"] <= end + pd.Timedelta(days=P.lead_exclusion_days))]
        if len(near):
            continue
        out.append({"month": month, "lat": cy, "lon": cx, "detections": int(n), "imaged_days": int(d_now),
                    "expected": round(expected, 2), "p_value": p, "baseline_imaged_days": int(d_base)})
    return pd.DataFrame(out, columns=cols).sort_values("p_value") if out else pd.DataFrame(columns=cols)


# ---------------------------------------------------------------------------
# Everything, for the run log, dashboard and reports
# ---------------------------------------------------------------------------


def run_all(gt: pd.DataFrame, raw: Path = config.RAW, today: pd.Timestamp | None = None,
            require_eez: bool = True, n_perm: int = P.n_permutations) -> dict:
    today = today or pd.Timestamp.today().normalize()
    inp = load_inputs(raw, today)
    gt_pub = analysis.publishable(gt, "apprehension_date", today)
    res = {"registered": P.registered, "primary_exposure": inp["primary_label"],
           "fallback": inp["fallback"], "coverage_proxy": inp["coverage_proxy"],
           "eez_loaded": boundaries.au_eez() is not None, "ports": len(boundaries.ports())}
    if inp["primary"].empty:
        res["status"] = "no satellite data yet"
        return res
    try:
        prim = clean(inp["primary"], inp["cov_s2"], require_eez)
        s2c = clean(inp["s2"], inp["cov_s2"], require_eez)
        sarc = clean(inp["sar"], inp["cov_sar"], require_eez)
    except V2Unavailable as exc:
        res["status"] = f"not computed: {exc}"
        return res
    res["status"] = "computed"
    res["stages"] = {"primary": prim.stages, "s2_any_length": s2c.stages, "sar": sarc.stages}
    res["notes"] = sorted(set(prim.notes + s2c.notes + sarc.notes))

    main = case_crossover(prim.data, inp["cov_s2"], gt_pub, n_perm=n_perm)
    res["primary"] = main.summary()
    for name, subset in (("retrospective", "retrospective"), ("confirmatory", "confirmatory")):
        ids = set(main.per_event.loc[main.per_event["set"] == subset, "event_id"]) if len(main.per_event) else set()
        r = case_crossover(prim.data, inp["cov_s2"], gt_pub[gt_pub["event_id"].isin(ids)],
                           label=name, n_perm=n_perm)
        res[name] = r.summary()
    res["confirmatory"]["ready"] = res["confirmatory"]["n_testable"] >= P.confirmatory_min_events
    res["secondary"] = {
        "hazard_7_days": case_crossover(prim.data, inp["cov_s2"], gt_pub, hazard_days=P.secondary_hazard_days,
                                        label="7-day window", n_perm=n_perm).summary(),
        "named_only": case_crossover(prim.data, inp["cov_s2"], gt_pub, precisions=("named",),
                                     label="named locations only", n_perm=n_perm).summary(),
        "s2_any_length": case_crossover(s2c.data, inp["cov_s2"], gt_pub,
                                        label="optical, any length", n_perm=n_perm).summary(),
        "sar": case_crossover(sarc.data, inp["cov_sar"], gt_pub, label="radar", n_perm=n_perm).summary(),
    }
    binary = analysis.validate(
        prim.data.assign(date=pd.to_datetime(prim.data["date"])), gt_pub,
        config.AnalysisParams(hit_radius_km=P.radius_km, hit_window_days=P.hazard_days))
    res["secondary"]["v1_style_binary"] = binary.summary()
    res["_cleaned_primary"] = prim.data
    res["_coverage"] = inp["cov_s2"]
    res["_per_event"] = main.per_event
    return res


# Extra reference points used only to label leads (never ground truth).
# Approximate town-centre positions, for labels only.
LABEL_TOWNS = {
    "Darwin": (-12.4381, 130.8411),
    "Nhulunbuy": (-12.1816, 136.7784),
    "Broome": (-17.9614, 122.2359),
}


def near_place(lat: float, lon: float) -> str:
    """'38 km NE of Croker Island': the nearest gazetteer place, for readable lead locations."""
    import math
    from . import gazetteer
    refs = [(n, p.lat, p.lon) for n, p in gazetteer.PLACES.items() if p.precision != "region"]
    refs += [(p["name"], p["lat"], p["lon"]) for p in boundaries.ports()]  # towns like Darwin and Broome
    refs += [(n, la, lo) for n, (la, lo) in LABEL_TOWNS.items()]
    best = None
    for name, plat, plon in refs:
        d = float(haversine_km(plat, plon, lat, lon))
        if best is None or d < best[0]:
            best = (d, name, (plat, plon))
    if best is None:
        return f"{lat:.2f}, {lon:.2f}"
    d, name, (plat, plon) = best
    if d < 3:
        return f"at {name}"
    brg = (math.degrees(math.atan2((lon - plon) * math.cos(math.radians(lat)), lat - plat)) + 360) % 360
    pts = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return f"{d:.0f} km {pts[int((brg + 22.5) // 45) % 8]} of {name}"


def public_summary(res: dict) -> dict:
    """Drop the private frames before printing or saving."""
    return {k: v for k, v in res.items() if not k.startswith("_")}
