"""Command line: python -m daft <command>.

Typical weekly run (what the GitHub Action does):
    python -m daft run

Other commands:
    fetch       download satellite detections and events for a date range
    scrape      collect new Border Force / AFMA releases for review
    build       rebuild processed tables and the public dashboard from cache
    report      draft a monthly assessment (e.g. --month 2027-01)
    forecast    add, resolve and score forecasts; show base rates
    demo        run the whole pipeline on synthetic data (never published)
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from . import analysis, boundaries, config, dashboard, forecasts, groundtruth, report, v2

DEFAULT_SINCE = "2024-03-01"  # 60+ days before the earliest testable seizure (18 Jun 2024)


# ---------------------------------------------------------------------------
# Cache loading
# ---------------------------------------------------------------------------


def _read_all(pattern_dir: Path) -> pd.DataFrame:
    files = sorted(pattern_dir.rglob("*.csv.gz")) if pattern_dir.exists() else []
    frames = [pd.read_csv(f) for f in files]
    frames = [f for f in frames if not f.empty]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def load_detections(raw: Path = config.RAW) -> pd.DataFrame:
    df = pd.concat([_read_all(raw / "sar"), _read_all(raw / "s2")], ignore_index=True)
    if df.empty:
        return pd.DataFrame(columns=["date", "lat", "lon", "detections", "matched", "source", "aoi"])
    df["matched"] = df["matched"].astype(str).str.lower().isin(["true", "1"])
    return df


def load_events(raw: Path = config.RAW) -> pd.DataFrame:
    return _read_all(raw / "events")


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_fetch(args) -> None:
    from .gfw import BudgetExceeded, GFWFetcher

    end = args.end or (date.today() - timedelta(days=config.GFW_DELAY_DAYS)).isoformat()
    f = GFWFetcher(refresh=args.refresh, budget_minutes=getattr(args, "budget", None))
    try:
        _fetch_all(f, args, end)
    except BudgetExceeded as exc:
        print(f"[fetch] stopped early: {exc}")


def _fetch_all(f, args, end: str) -> None:
    for key in args.aoi or list(config.AOIS):
        aoi = config.AOIS[key]
        print(f"[fetch] {aoi.name}: radar {args.start} to {end}")
        f.sar(aoi, args.start, end)
        if not args.skip_s2:
            print(f"[fetch] {aoi.name}: optical")
            try:
                f.s2(aoi, args.start, end)
            except Exception as exc:  # optical dataset is newer; never block the run
                if type(exc).__name__ == "BudgetExceeded":
                    raise
                print(f"[fetch] optical detections unavailable: {exc}")
            _fetch_v2_optical(f, aoi, args.start, end)
        if not args.skip_events:
            print(f"[fetch] {aoi.name}: AIS gaps, encounters, loitering")
            f.events(aoi, args.start, end)
        if not args.skip_effort:
            f.effort(aoi, args.start, end)


def _fetch_v2_optical(f, aoi, start: str, end: str) -> None:
    """Version 2 inputs: small unmatched boats (primary) and all detections (coverage)."""
    from .gfw import FilterUnsupported
    flag = config.RAW / "s2_small" / v2.LENGTH_FILTER_FLAG
    if not flag.exists():
        print(f"[fetch] {aoi.name}: optical, boats under 20 m")
        try:
            f.s2_small(aoi, start, end)
        except FilterUnsupported as exc:
            flag.parent.mkdir(parents=True, exist_ok=True)
            flag.write_text(str(exc))
            print(f"[fetch] length filter rejected; version 2 uses its registered fallback. {exc}")
        except Exception as exc:
            if type(exc).__name__ == "BudgetExceeded":
                raise
            print(f"[fetch] small-boat optical detections unavailable: {exc}")
    print(f"[fetch] {aoi.name}: optical, all detections (coverage)")
    try:
        f.s2_all(aoi, start, end)
    except Exception as exc:
        if type(exc).__name__ == "BudgetExceeded":
            raise
        print(f"[fetch] all-detections optical unavailable: {exc}")


def cmd_scrape(args) -> None:
    new = groundtruth.scrape(max_afma_pages=args.pages)
    print(f"[scrape] {len(new)} new candidate releases written to {groundtruth.CANDIDATES_FILE}")
    if len(new):
        print("[scrape] Review them, then copy confirmed events into apprehensions_reviewed.csv")


def _build(detections: pd.DataFrame, events: pd.DataFrame, out_dir: Path = config.PROCESSED,
           site: Path = dashboard.OUT, gt: pd.DataFrame | None = None, raw: Path = config.RAW) -> dict:
    gt = groundtruth.load(allow_network=False) if gt is None else gt
    out_dir.mkdir(parents=True, exist_ok=True)
    cands = analysis.dark_candidates(detections)
    mon = analysis.monthly(cands, events, gt)
    val = analysis.validate(cands, gt)
    if not cands.empty:
        cands.to_csv(out_dir / "dark_candidates.csv.gz", index=False)
    mon.to_csv(out_dir / "monthly.csv", index=False)
    analysis.coverage(detections).to_csv(out_dir / "coverage.csv", index=False)
    analysis.hotspots(cands).to_csv(out_dir / "hotspots.csv", index=False)
    val.per_event.to_csv(out_dir / "validation_events.csv", index=False)
    forecasts.base_rates(gt).to_csv(out_dir / "base_rates.csv", index=False)
    v2res = v2.run_all(gt, raw=raw)
    summary = {"validation_v1": val.summary(), "version2": v2.public_summary(v2res),
               "forecasts": forecasts.score(),
               "candidates": int(cands["detections"].sum()) if not cands.empty else 0,
               "apprehensions": int(len(gt))}
    if "_per_event" in v2res:
        v2res["_per_event"].to_csv(out_dir / "v2_events.csv", index=False)
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    dashboard.build(detections, events, gt, out_path=site, v2res=v2res)
    return summary


def cmd_build(args) -> None:
    summary = _build(load_detections(), load_events())
    print(json.dumps(summary, indent=2, default=str))


def cmd_report(args) -> None:
    path = report.build(args.month, load_detections(), load_events(),
                        groundtruth.load(), force=args.draft)
    print(f"[report] draft written to {path}")


def cmd_run(args) -> None:
    boundaries.download()
    boundaries.land_geojson()
    print(f"[boundaries] Australia's EEZ: {boundaries.download_au_eez()}")
    print(f"[boundaries] ports: {boundaries.download_ports()}")
    lay = boundaries.layers()
    print(f"[boundaries] MoU Box loaded: {lay['mou_box'] is not None}; EEZ line loaded: {lay['eez_line'] is not None}")
    args.start, args.end = args.since, None
    args.aoi, args.refresh = None, False
    args.skip_s2 = args.skip_events = args.skip_effort = False
    args.budget = float(__import__("os").environ.get("DAFT_FETCH_BUDGET_MIN", "60"))
    try:
        cmd_fetch(args)
    except Exception as exc:
        # Missing token or an API outage should not stop the dashboard update.
        print(f"[run] satellite fetch skipped: {exc}")
    try:
        cmd_scrape(argparse.Namespace(pages=args.pages))
    except Exception as exc:
        print(f"[run] scrape skipped: {exc}")
    summary = _build(load_detections(), load_events())
    # Draft the latest publishable month's assessment if it doesn't exist yet.
    last = (date.today().replace(day=1) - timedelta(days=1))
    for back in range(0, 3):
        y, m = last.year, last.month - back
        while m <= 0:
            y, m = y - 1, m + 12
        month = f"{y}-{m:02d}"
        draft = config.REPORTS / month / "assessment.md"
        untouched = draft.exists() and report.UNTOUCHED_MARKER in draft.read_text()
        if report.month_is_publishable(month) and (not draft.exists() or untouched):
            # Redraft until you start writing, so late satellite data still lands.
            report.build(month, load_detections(), load_events(), groundtruth.load())
            print(f"[run] drafted reports/{month}/assessment.md")
            break
    print(json.dumps(summary, indent=2, default=str))


def cmd_forecast(args) -> None:
    if args.action == "add":
        fid = forecasts.add(args.question, args.probability, args.resolve_by, args.criteria, args.notes or "")
        print(f"[forecast] logged {fid}")
    elif args.action == "resolve":
        forecasts.resolve(args.id, args.outcome.lower() in ("yes", "true", "1"), note=args.notes or "")
        print(f"[forecast] resolved {args.id}")
    elif args.action == "score":
        print(json.dumps(forecasts.score(), indent=2))
    elif args.action == "base-rates":
        print(forecasts.base_rates(groundtruth.load()).to_string(index=False))


# ---------------------------------------------------------------------------
# Demo: synthetic data that exercises every step, written outside docs/
# ---------------------------------------------------------------------------


def synthetic_detections(gt: pd.DataFrame, start: str, end: str, seed: int = 7) -> pd.DataFrame:
    """Background noise plus clusters before some real apprehensions.

    Used only to test the code path. Never presented as real data.
    """
    rng = np.random.default_rng(seed)
    days = pd.date_range(start, end, freq="D")
    rows = []
    for aoi in config.AOIS.values():
        for d in days:
            for _ in range(rng.poisson(1.2)):
                rows.append((d, rng.uniform(aoi.south, aoi.north), rng.uniform(aoi.west, aoi.east),
                             1, bool(rng.random() < 0.6), "sar" if rng.random() < 0.7 else "s2", aoi.key))
    usable = gt[gt["loc_precision"].isin(["named", "approx"])]
    for _, ev in usable.sample(frac=0.6, random_state=seed).iterrows():
        for k in range(rng.integers(1, 4)):
            d = ev["apprehension_date"] - pd.Timedelta(days=int(rng.integers(0, 6)))
            rows.append((d, ev["lat"] + rng.normal(0, 0.15), ev["lon"] + rng.normal(0, 0.15),
                         int(rng.integers(1, 3)), False, "s2", config.region_for(ev["lon"], ev["lat"])))
    df = pd.DataFrame(rows, columns=["date", "lat", "lon", "detections", "matched", "source", "aoi"])
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    return df[(df["date"] >= start) & (df["date"] < end)]


def cmd_demo(args) -> None:
    gt = groundtruth.load()
    det = synthetic_detections(gt, DEFAULT_SINCE, date.today().isoformat())
    out = config.ROOT / "build" / "demo"
    summary = _build(det, pd.DataFrame(), out_dir=out / "processed", site=out / "index.html", gt=gt,
                     raw=out / "raw")
    print("[demo] SYNTHETIC DATA. Outputs in build/demo/ (git-ignored, never publish).")
    print(json.dumps(summary, indent=2, default=str))


# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="daft", description="Darwin Adjacent Fish Thieves monitor")
    sub = p.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch")
    f.add_argument("--start", default=DEFAULT_SINCE)
    f.add_argument("--end")
    f.add_argument("--aoi", nargs="*", choices=list(config.AOIS))
    f.add_argument("--refresh", action="store_true")
    f.add_argument("--skip-s2", action="store_true")
    f.add_argument("--skip-events", action="store_true")
    f.add_argument("--skip-effort", action="store_true")
    f.set_defaults(func=cmd_fetch)

    s = sub.add_parser("scrape")
    s.add_argument("--pages", type=int, default=5)
    s.set_defaults(func=cmd_scrape)

    b = sub.add_parser("build")
    b.set_defaults(func=cmd_build)

    r = sub.add_parser("report")
    r.add_argument("--month", required=True)
    r.add_argument("--draft", action="store_true", help="allow a month inside the lag (private only)")
    r.set_defaults(func=cmd_report)

    run = sub.add_parser("run")
    run.add_argument("--since", default=DEFAULT_SINCE)
    run.add_argument("--pages", type=int, default=5)
    run.set_defaults(func=cmd_run)

    fc = sub.add_parser("forecast")
    fc.add_argument("action", choices=["add", "resolve", "score", "base-rates"])
    fc.add_argument("--question")
    fc.add_argument("--probability", type=float)
    fc.add_argument("--resolve-by")
    fc.add_argument("--criteria")
    fc.add_argument("--id")
    fc.add_argument("--outcome")
    fc.add_argument("--notes")
    fc.set_defaults(func=cmd_forecast)

    d = sub.add_parser("demo")
    d.set_defaults(func=cmd_demo)

    args = p.parse_args(argv)
    args.func(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
