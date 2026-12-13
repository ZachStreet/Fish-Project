"""Forecast ledger: dated predictions, resolved against public releases, scored.

The ledger (data/forecasts/ledger.csv) is append-only. A forecast is never
edited after it is made: if your view changes, add a new forecast with a new
id. That is what makes the track record worth anything.

Brier score = mean of (probability - outcome)^2. 0 is perfect, 0.25 is what
always saying 50% earns, lower is better.
"""

from __future__ import annotations

from datetime import date

import pandas as pd

from . import config

LEDGER = config.FORECASTS / "ledger.csv"
COLUMNS = ["id", "created", "question", "probability", "resolve_by",
           "resolution_criteria", "outcome", "resolved_on", "notes"]


def load() -> pd.DataFrame:
    if not LEDGER.exists():
        return pd.DataFrame(columns=COLUMNS)
    df = pd.read_csv(LEDGER, dtype=str, keep_default_na=False)
    df["probability"] = pd.to_numeric(df["probability"], errors="coerce")
    return df


def _save(df: pd.DataFrame) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    df[COLUMNS].to_csv(LEDGER, index=False)


def add(question: str, probability: float, resolve_by: str, criteria: str,
        notes: str = "", today: str | None = None) -> str:
    if not 0.0 <= probability <= 1.0:
        raise ValueError("probability must be between 0 and 1")
    date.fromisoformat(resolve_by)
    df = load()
    created = today or date.today().isoformat()
    fid = f"F{created[:4]}-{len(df) + 1:03d}"
    row = {"id": fid, "created": created, "question": question, "probability": float(probability),
           "resolve_by": resolve_by, "resolution_criteria": criteria, "outcome": "",
           "resolved_on": "", "notes": notes}
    _save(pd.concat([df, pd.DataFrame([row])], ignore_index=True))
    return fid


def resolve(fid: str, outcome: bool, today: str | None = None, note: str = "") -> None:
    df = load()
    mask = df["id"] == fid
    if not mask.any():
        raise KeyError(fid)
    if str(df.loc[mask, "outcome"].iloc[0]).strip() not in ("", "nan", "None"):
        raise ValueError(f"{fid} is already resolved; forecasts are never edited")
    df.loc[mask, "outcome"] = str(int(outcome))
    df.loc[mask, "resolved_on"] = today or date.today().isoformat()
    if note:
        df.loc[mask, "notes"] = (str(df.loc[mask, "notes"].iloc[0]) + " " + note).strip()
    _save(df)


def score(df: pd.DataFrame | None = None) -> dict:
    df = load() if df is None else df
    res = df[pd.to_numeric(df["outcome"], errors="coerce").notna()].copy()
    if res.empty:
        return {"resolved": 0, "open": int(len(df)), "brier": None, "calibration": []}
    p = res["probability"].astype(float)
    o = res["outcome"].astype(float)
    brier = float(((p - o) ** 2).mean())
    bins = pd.cut(p, [0, 0.2, 0.4, 0.6, 0.8, 1.0], include_lowest=True)
    cal = (pd.DataFrame({"bin": bins.astype(str), "p": p, "o": o})
           .groupby("bin", observed=True)
           .agg(n=("o", "size"), mean_forecast=("p", "mean"), observed_rate=("o", "mean"))
           .reset_index())
    return {
        "resolved": int(len(res)),
        "open": int(len(df) - len(res)),
        "brier": round(brier, 4),
        "calibration": cal.round(3).to_dict("records"),
    }


def base_rates(gt: pd.DataFrame) -> pd.DataFrame:
    """Announced apprehended vessels per region per month, for setting priors.

    Includes months with zero announcements inside the observed range, so the
    rates are not inflated by only counting busy months.
    """
    if gt.empty:
        return pd.DataFrame()
    g = gt.assign(month=gt["apprehension_date"].dt.to_period("M"))
    months = pd.period_range(g["month"].min(), g["month"].max(), freq="M")
    rows = []
    for region in sorted(g["region"].dropna().unique()):
        counts = g[g["region"] == region].groupby("month")["vessels"].sum().reindex(months, fill_value=0)
        rows.append({
            "region": region,
            "months": len(months),
            "mean_vessels_per_month": round(float(counts.mean()), 2),
            "share_of_months_with_any": round(float((counts > 0).mean()), 2),
            "max_in_a_month": int(counts.max()),
        })
    return pd.DataFrame(rows)
