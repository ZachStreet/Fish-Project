"""Global Fishing Watch data collection.

Uses the official client (gfw-api-python-client) where it supports a dataset,
and a direct HTTPS call for Sentinel-2 optical detections, which the client's
dataset list does not include yet.

Every request is chunked by calendar month and cached under data/raw/, so a
weekly run only downloads the months that are still changing. A month is
treated as final once it ended more than GFW_DELAY_DAYS + 7 days ago.

Licence: GFW data is free for non-commercial use only and must be credited
("Powered by Global Fishing Watch"). DAFT is non-commercial by design.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

import pandas as pd
import requests

from . import config

GATEWAY = "https://gateway.api.globalfishingwatch.org/v3"


class MissingTokenError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------


def month_chunks(start: str, end: str) -> list[tuple[str, str]]:
    """Split [start, end) into calendar-month pieces (end exclusive)."""
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    out = []
    cur = s
    while cur < e:
        nxt = (cur.replace(day=1) + timedelta(days=32)).replace(day=1)
        out.append((cur.isoformat(), min(nxt, e).isoformat()))
        cur = nxt
    return out


def _is_final(chunk_end: str) -> bool:
    return date.fromisoformat(chunk_end) <= date.today() - timedelta(days=config.GFW_DELAY_DAYS + 7)


def _cache_path(kind: str, aoi: str, chunk_start: str, variant: str = "") -> Path:
    suffix = f"_{variant}" if variant else ""
    return config.RAW / kind / aoi / f"{chunk_start[:7]}{suffix}.csv.gz"


def _cached(path: Path, chunk_end: str, refresh: bool) -> pd.DataFrame | None:
    if path.exists() and _is_final(chunk_end) and not refresh:
        return pd.read_csv(path)
    return None


def _store(df: pd.DataFrame, path: Path) -> pd.DataFrame:
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)
    return df


def _retry(fn: Callable, attempts: int = 5, base_wait: float = 20.0):
    """Retry on rate limits (one concurrent report per token) and timeouts."""
    for i in range(attempts):
        try:
            return fn()
        except Exception as exc:  # the client raises several error types
            msg = str(exc)
            transient = any(code in msg for code in ("429", "503", "524", "timed out", "Timeout", "Connection error",
                                                     "SSLError", "SSL", "EOF", "Max retries exceeded",
                                                     "Connection aborted", "RemoteDisconnected"))
            if not transient or i == attempts - 1:
                raise
            time.sleep(base_wait * (i + 1))
    return None


# ---------------------------------------------------------------------------
# Fetcher
# ---------------------------------------------------------------------------


class FilterUnsupported(Exception):
    """The API rejected a filter (for example, an unsupported length class)."""


class BudgetExceeded(RuntimeError):
    pass


class GFWFetcher:
    def __init__(self, token: str | None = None, refresh: bool = False,
                 budget_minutes: float | None = None):
        token = token or config.RunConfig(start="", end="").token
        if not token:
            raise MissingTokenError(
                f"No Global Fishing Watch token. Set {config.GFW_TOKEN_ENV} "
                "(locally: export it; on GitHub: add it as a repository secret)."
            )
        self.token = token
        self.refresh = refresh
        # A time budget lets a long first backfill stop cleanly, so the run
        # still finishes and caches what it has; the next run carries on.
        self.deadline = time.time() + budget_minutes * 60 if budget_minutes else None
        self._fake = None  # tests put a fake client here

    def _new_client(self):
        """A fresh client per call: each asyncio.run() gets its own event loop,
        and an HTTP client bound to a closed loop would fail on the next call."""
        if self._fake is not None:
            return self._fake
        import gfwapiclient as gfw  # imported lazily so tests run without it

        return gfw.Client(access_token=self.token)

    def _check_budget(self) -> None:
        if self.deadline is not None and time.time() > self.deadline:
            raise BudgetExceeded("fetch time budget used up; the next run continues from the cache")

    # -- 4Wings reports through the official client -------------------------

    def _report(self, method: str, **kwargs) -> pd.DataFrame:
        async def run():
            fn = getattr(self._new_client().fourwings, method)
            result = await fn(**kwargs)
            return result.df()

        return _retry(lambda: asyncio.run(run()))

    def sar(self, aoi: config.AOI, start: str, end: str) -> pd.DataFrame:
        """Sentinel-1 radar detections, split into AIS-matched and unmatched."""
        frames = []
        for cs, ce in month_chunks(start, end):
            for matched in ("false", "true"):
                path = _cache_path("sar", aoi.key, cs, f"matched-{matched}")
                df = _cached(path, ce, self.refresh)
                if df is None:
                    self._check_budget()
                    df = self._report(
                        "create_sar_presence_report",
                        spatial_resolution="HIGH",
                        temporal_resolution="DAILY",
                        filters=[f"matched='{matched}'"],
                        start_date=cs,
                        end_date=ce,
                        geojson=aoi.geojson(),
                    )
                    df = _normalise_detections(df, "sar", aoi.key, matched == "true")
                    _store(df, path)
                frames.append(df)
        return pd.concat(frames, ignore_index=True) if frames else _empty_detections()

    def effort(self, aoi: config.AOI, start: str, end: str) -> pd.DataFrame:
        """AIS apparent fishing hours by flag and month (tracked fleets)."""
        frames = []
        for cs, ce in month_chunks(start, end):
            path = _cache_path("effort", aoi.key, cs)
            df = _cached(path, ce, self.refresh)
            if df is None:
                self._check_budget()
                raw = self._report(
                    "create_fishing_effort_report",
                    spatial_resolution="LOW",
                    temporal_resolution="MONTHLY",
                    group_by="FLAG",
                    spatial_aggregation=True,
                    start_date=cs,
                    end_date=ce,
                    geojson=aoi.geojson(),
                )
                df = pd.DataFrame({
                    "month": cs[:7],
                    "flag": raw.get("flag", pd.Series(dtype=str)),
                    "hours": raw.get("hours", pd.Series(dtype=float)),
                    "aoi": aoi.key,
                })
                _store(df, path)
            frames.append(df)
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(
            columns=["month", "flag", "hours", "aoi"])

    # -- Sentinel-2 optical detections (direct API call) --------------------

    def s2(self, aoi: config.AOI, start: str, end: str) -> pd.DataFrame:
        """Optical detections not matched to AIS: small wooden and fibreglass boats radar misses."""
        return self.s2_variant(aoi, start, end, "s2", "matched='false'", variant="matched-false")

    def s2_small(self, aoi: config.AOI, start: str, end: str) -> pd.DataFrame:
        """Version 2 primary exposure: unmatched optical detections, estimated length under 20 m."""
        return self.s2_variant(aoi, start, end, "s2_small", "matched='false' AND length='<20'")

    def s2_all(self, aoi: config.AOI, start: str, end: str) -> pd.DataFrame:
        """Every optical detection, matched or not. Used only to tell imaged days from empty ones."""
        return self.s2_variant(aoi, start, end, "s2_all", None)

    def s2_variant(self, aoi: config.AOI, start: str, end: str, kind: str,
                   filt: str | None, variant: str = "") -> pd.DataFrame:
        frames = []
        for cs, ce in month_chunks(start, end):
            path = _cache_path(kind, aoi.key, cs, variant)
            df = _cached(path, ce, self.refresh)
            if df is None:
                self._check_budget()
                params = {
                    "spatial-resolution": "HIGH",
                    "temporal-resolution": "DAILY",
                    "datasets[0]": config.DATASET_S2,
                    "date-range": f"{cs},{ce}",
                    "format": "JSON",
                }
                if filt:
                    params["filters[0]"] = filt

                def call():
                    r = requests.post(
                        f"{GATEWAY}/4wings/report",
                        params=params,
                        json={"geojson": aoi.geojson()},
                        headers={"Authorization": f"Bearer {self.token}"},
                        timeout=180,
                    )
                    if r.status_code in (429, 503, 524):
                        raise RuntimeError(f"{r.status_code} transient")
                    if r.status_code in (400, 422) and filt:
                        raise FilterUnsupported(f"{kind}: API rejected filter {filt!r}: {r.text[:200]}")
                    r.raise_for_status()
                    return r.json()

                payload = _retry(call)
                df = _normalise_detections(_flatten_report(payload), kind, aoi.key, False)
                _store(df, path)
            frames.append(df)
        return pd.concat(frames, ignore_index=True) if frames else _empty_detections()

    # -- Events (AIS gaps, encounters, loitering) ---------------------------

    def events(self, aoi: config.AOI, start: str, end: str) -> pd.DataFrame:
        frames = []
        datasets = [config.DATASET_GAPS, config.DATASET_ENCOUNTERS, config.DATASET_LOITERING]
        for cs, ce in month_chunks(start, end):
            path = _cache_path("events", aoi.key, cs)
            df = _cached(path, ce, self.refresh)
            if df is None:
                self._check_budget()
                parts = []
                for ds in datasets:
                    parts.append(self._events_one(ds, aoi, cs, ce))
                df = pd.concat(parts, ignore_index=True) if parts else _empty_events()
                _store(df, path)
            frames.append(df)
        return pd.concat(frames, ignore_index=True) if frames else _empty_events()

    def _events_one(self, dataset: str, aoi: config.AOI, cs: str, ce: str) -> pd.DataFrame:
        limit, offset, pages = 500, 0, []

        async def page(off: int):
            res = await self._new_client().events.get_all_events(
                datasets=[dataset], start_date=cs, end_date=ce,
                geometry=aoi.geojson(), limit=limit, offset=off,
            )
            return res.df()

        while True:
            df = _retry(lambda: asyncio.run(page(offset)))
            if df is None or df.empty:
                break
            pages.append(df)
            if len(df) < limit:
                break
            offset += limit
        if not pages:
            return _empty_events()
        return _normalise_events(pd.concat(pages, ignore_index=True), aoi.key)


# ---------------------------------------------------------------------------
# Normalisation: whatever the API returns, downstream code sees fixed columns
# ---------------------------------------------------------------------------

DETECTION_COLUMNS = ["date", "lat", "lon", "detections", "matched", "source", "aoi"]
EVENT_COLUMNS = ["event_id", "type", "start", "end", "lat", "lon", "vessel_id", "flag",
                 "vessel_type", "gap_hours", "gap_distance_km", "intentional", "aoi"]


def _empty_detections() -> pd.DataFrame:
    return pd.DataFrame(columns=DETECTION_COLUMNS)


def _empty_events() -> pd.DataFrame:
    return pd.DataFrame(columns=EVENT_COLUMNS)


def _flatten_report(payload: dict) -> pd.DataFrame:
    """4Wings JSON: {"entries": [{"<dataset:version>": [rows...]}]} -> rows."""
    rows = []
    for entry in payload.get("entries", []) or []:
        for value in entry.values():
            if isinstance(value, list):
                rows.extend(value)
    return pd.DataFrame(rows)


def _normalise_detections(df: pd.DataFrame, source: str, aoi: str, matched: bool) -> pd.DataFrame:
    if df is None or df.empty:
        return _empty_detections()
    out = pd.DataFrame({
        "date": pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d"),
        "lat": pd.to_numeric(df["lat"], errors="coerce"),
        "lon": pd.to_numeric(df["lon"], errors="coerce"),
        "detections": pd.to_numeric(df.get("detections", 1), errors="coerce").fillna(1).astype(int),
    })
    out["matched"] = matched
    out["source"] = source
    out["aoi"] = aoi
    return out.dropna(subset=["lat", "lon"])[DETECTION_COLUMNS]


def _get_nested(row, *keys):
    cur = row
    for k in keys:
        if isinstance(cur, str):
            try:
                cur = json.loads(cur.replace("'", '"'))
            except ValueError:
                return None
        if not isinstance(cur, dict):
            return None
        cur = cur.get(k)
    return cur


def _normalise_events(df: pd.DataFrame, aoi: str) -> pd.DataFrame:
    if df.empty:
        return _empty_events()
    rows = []
    for _, r in df.iterrows():
        rd = r.to_dict()
        rows.append({
            "event_id": rd.get("id"),
            "type": rd.get("type"),
            "start": str(rd.get("start"))[:19],
            "end": str(rd.get("end"))[:19],
            "lat": _get_nested(rd, "position", "lat"),
            "lon": _get_nested(rd, "position", "lon"),
            "vessel_id": _get_nested(rd, "vessel", "id"),
            "flag": _get_nested(rd, "vessel", "flag"),
            "vessel_type": _get_nested(rd, "vessel", "type"),
            "gap_hours": _get_nested(rd, "gap", "duration_hours") or _get_nested(rd, "gap", "durationHours"),
            "gap_distance_km": _get_nested(rd, "gap", "distance_km") or _get_nested(rd, "gap", "distanceKm"),
            "intentional": _get_nested(rd, "gap", "intentional_disabling")
            if _get_nested(rd, "gap", "intentional_disabling") is not None
            else _get_nested(rd, "gap", "intentionalDisabling"),
            "aoi": aoi,
        })
    return pd.DataFrame(rows, columns=EVENT_COLUMNS)
