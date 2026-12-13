"""Monthly assessment draft: evidence filled in automatically, judgements left
for the analyst.

The pipeline never writes judgements. It assembles the numbers, maps and
caveats, then leaves clearly marked sections for you to write. Publishing
machine-written "assessments" would defeat the point of the project.
"""

from __future__ import annotations

import calendar
from datetime import date

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from . import analysis, boundaries, config, forecasts, v2  # noqa: E402

REGION_NAMES = {k: v.name for k, v in config.AOIS.items()}

UNTOUCHED_MARKER = "_One or two sentences: the single most important judgement this month, with a confidence term._"

ESTIMATIVE_LANGUAGE = """| Term | Probability |
| --- | --- |
| Almost certain | 95-99% |
| Very likely | 80-95% |
| Likely | 55-80% |
| Roughly even chance | 45-55% |
| Unlikely | 20-45% |
| Very unlikely | 5-20% |
| Remote | 1-5% |"""


def month_is_publishable(month: str, today: date | None = None) -> bool:
    y, m = (int(x) for x in month.split("-"))
    end = date(y, m, calendar.monthrange(y, m)[1])
    today = today or date.today()
    return (today - end).days >= config.PUBLICATION_LAG_DAYS


def _map(cands: pd.DataFrame, gt: pd.DataFrame, month_ts: pd.Timestamp, path) -> None:
    west, south, east, north = 118.0, -18.5, 144.5, -8.5
    fig, ax = plt.subplots(figsize=(11, 4.6), dpi=150)
    for ring in boundaries.land_clip(west, south, east, north):
        xs, ys = zip(*ring)
        ax.fill(xs, ys, color="#e6e4df", lw=0.4, ec="#b9b6ae")
    for aoi in config.AOIS.values():
        xs, ys = zip(*aoi.polygon_coords())
        ax.plot(xs, ys, color="#8a8780", lw=0.8, ls="--")
        ax.text(aoi.west + 0.2, aoi.north - 0.45, aoi.name, fontsize=7, color="#5f5c56")
    m = cands[cands["month"] == month_ts] if not cands.empty else cands
    if not m.empty:
        ax.scatter(m["lon"], m["lat"], s=4 + 3 * m["detections"], color="#2a6fdb", alpha=0.45,
                   lw=0, label="Dark-vessel candidates")
    g = gt[gt["apprehension_date"].dt.to_period("M").dt.to_timestamp() == month_ts]
    g = g[g["loc_precision"] != "region"]
    if not g.empty:
        ax.scatter(g["lon"], g["lat"], marker="D", s=36, color="#c2410c", label="Announced apprehensions")
    ax.set_xlim(west, east)
    ax.set_ylim(south, north)
    ax.set_aspect("equal")
    ax.set_xlabel("Longitude")
    ax.set_ylabel("Latitude")
    ax.legend(loc="lower right", fontsize=7, frameon=False)
    ax.set_title(f"Northern waters, {month_ts:%B %Y}", fontsize=10, loc="left")
    fig.text(0.01, 0.01, "Powered by Global Fishing Watch. Coastline: Natural Earth. "
             "Apprehensions: ABF and AFMA releases.", fontsize=6, color="#6b6b6b")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def _fmt(x, digits=0):
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return "n/a"
    return f"{x:,.{digits}f}"


def build(month: str, detections: pd.DataFrame, events: pd.DataFrame, gt: pd.DataFrame,
          force: bool = False) -> str:
    """Write reports/YYYY-MM/assessment.md (+ map) and return the path."""
    if not force and not month_is_publishable(month):
        raise ValueError(
            f"{month} is inside the {config.PUBLICATION_LAG_DAYS}-day publication lag. "
            "Wait, or pass force=True for a private draft that must not be published.")
    month_ts = pd.Timestamp(month + "-01")
    out_dir = config.REPORTS / month
    out_dir.mkdir(parents=True, exist_ok=True)

    cands = analysis.dark_candidates(detections)
    mon = analysis.monthly(cands, events, gt)
    cov = analysis.coverage(detections)
    hot = analysis.hotspots(cands[cands["month"] == month_ts] if not cands.empty else cands, top=5)
    val = analysis.validate(cands[cands["date"] <= month_ts + pd.offsets.MonthEnd(0)] if not cands.empty else cands,
                            gt[gt["apprehension_date"] <= month_ts + pd.offsets.MonthEnd(0)])
    _map(cands, gt, month_ts, out_dir / "map.png")

    rows = mon[mon["month"] == month_ts] if not mon.empty else mon
    table = ["| Region | Radar candidates | Optical candidates | Expected (12-mo mean) | Unusually high? "
             "| AIS gaps | Encounters | Loitering | Announced apprehended vessels |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for _, r in rows.iterrows():
        table.append(
            f"| {REGION_NAMES.get(r['region'], r['region'])} | {_fmt(r['sar_candidates'])} | "
            f"{_fmt(r['optical_candidates'])} | {_fmt(r.get('expected_candidates'), 1)} | "
            f"{'n/a' if pd.isna(r.get('p_high')) else ('Yes' if r.get('unusually_high') else 'No')} | {_fmt(r['ais_gaps'])} | "
            f"{_fmt(r['encounters'])} | {_fmt(r['loitering'])} | {_fmt(r['apprehended_vessels'])} |")
    if rows.empty:
        table.append("| No data for this month | | | | | | | | |")

    cov_m = cov[cov["month"] == month_ts] if not cov.empty else cov
    cov_lines = [f"- {REGION_NAMES.get(r.aoi, r.aoi)}, {r.source.upper()}: {r.days_with_data} days with imagery"
                 for r in cov_m.itertuples()] or ["- No coverage data for this month."]

    hot_lines = [f"- {r.cell_lat:.2f}, {r.cell_lon:.2f} ({REGION_NAMES.get(r.region, r.region)}): "
                 f"{int(r.candidates)} candidates" for r in hot.itertuples()] or ["- None."]

    # Version 2 (registered 14 December 2026): the primary test, and this month's leads.
    try:
        r2 = v2.run_all(gt)
    except Exception as exc:  # never block a report draft
        r2 = {"status": f"not computed: {exc}"}
    if r2.get("status") == "computed":
        pr = r2["primary"]
        rr = pr["rate_ratio"]
        rr_txt = "n/a" if rr is None else ("inf" if rr == float("inf") else f"{rr:.2f}x")
        ci = f" (95% interval {pr['ci95'][0]:.2f} to {pr['ci95'][1]:.2f})" if pr.get("ci95") else ""
        v2_line = (f"Rate ratio {rr_txt}{ci} over {pr['n_testable']} testable apprehensions. {pr['verdict']} "
                   f"Exposure: {r2['primary_exposure']}. Confirmatory set: {r2['confirmatory']['n_testable']} testable "
                   f"(verdict once {config.V2.confirmatory_min_events}).")
        L = v2.leads(r2["_cleaned_primary"], r2["_coverage"], analysis.publishable(gt, "apprehension_date"), month)
        lead_lines = [f"- {v2.near_place(r.lat, r.lon)} (cell {r.lat:.3f}, {r.lon:.3f}): {int(r.detections)} small dark "
                      f"boats against {r.expected:.1f} expected, {int(r.imaged_days)} imaged days, p "
                      f"{'< 0.001' if r.p_value < 0.001 else f'= {r.p_value:.3f}'}" for r in L.itertuples()] \
            or ["- None flagged this month."]
    else:
        v2_line = f"Not computed: {r2.get('status')}"
        lead_lines = ["- Version 2 has not run."]

    v = val.summary()
    val_line = (f"{v['hits']} of {v['n_events']} announced apprehensions had a candidate within "
                f"{v['hit_radius_km']:.0f} km in the {v['hit_window_days']} days before "
                f"(hit rate {_fmt((v['hit_rate'] or 0) * 100)}%, chance rate "
                f"{_fmt((v['null_hit_rate'] or 0) * 100)}%, lift {_fmt(v['lift'], 2)}). {v['verdict']}") \
        if v["n_events"] else "Not enough overlapping data yet."

    ledger = forecasts.load()
    made = ledger[ledger["created"].astype(str).str.startswith(month)] if not ledger.empty else ledger
    fc_lines = [f"- {r.id}: {r.question} **{float(r.probability):.0%}** (resolves {r.resolve_by})"
                for r in made.itertuples()] or ["- None logged yet. Add with `python -m daft forecast add`."]
    sc = forecasts.score(ledger)

    md = f"""# DAFT monthly assessment: {month_ts:%B %Y}

> **Status: DRAFT.** Evidence sections are generated by the pipeline. Sections marked
> ANALYST are yours to write. Publish only after you have written them.

## Bottom line (ANALYST)

_One or two sentences: the single most important judgement this month, with a confidence term._

## Evidence

![Map]({'map.png'})

{chr(10).join(table)}

**Satellite coverage** (a quiet month with few imaged days is a data gap, not a quiet sea):

{chr(10).join(cov_lines)}

**Densest candidate cells** ({config.PARAMS.hotspot_cell_deg} degree grid):

{chr(10).join(hot_lines)}

**Version 2 test (primary):** {v2_line}

**Version 1 test (retired, for the record):** {val_line}

**Unexplained activity (leads):** small dark boats far above the cell's own previous 12 months, with no announced
apprehension within 50 km within 14 days. Leads to examine, not findings.

{chr(10).join(lead_lines)}

## Key judgements (ANALYST)

1. _Judgement, confidence term, and the evidence it rests on._
2. _..._
3. _..._

DAFT's house scale for estimative language (adapted from the UK PHIA probability yardstick and
US ICD 203; use it consistently):

{ESTIMATIVE_LANGUAGE}

## What changed since last month (ANALYST)

## Indicators to watch (ANALYST)

## Forecasts made this month

{chr(10).join(fc_lines)}

Track record to date: {sc['resolved']} resolved, Brier score {sc['brier'] if sc['brier'] is not None else 'n/a'}.

## Caveats

- A detection is a dark-vessel candidate, not evidence of illegal fishing. All Global Fishing Watch events are
  algorithmic estimates of apparent activity.
- Indonesian traditional fishers may legally fish in the MoU Box using non-motorised vessels. MoU Box detections
  are reported separately where boundary data is loaded.
- Announced apprehensions are a subset of all interceptions; they are not a complete record.
- Radar tends to miss wooden and fibreglass hulls; optical imagery cannot see through cloud.
- Published at least {config.PUBLICATION_LAG_DAYS} days after the period ends, aggregated, with no information about
  enforcement patrol patterns.

_Powered by Global Fishing Watch. Data used under their non-commercial terms._
"""
    path = out_dir / "assessment.md"
    path.write_text(md)
    return str(path)
