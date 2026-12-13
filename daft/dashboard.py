"""Build the public dashboard: one self-contained HTML file in docs/.

Only data older than the publication lag goes in. Satellite candidates are
aggregated to 0.25 degree cells per month before they leave the pipeline.
"""

from __future__ import annotations

import html
import json
from datetime import date

import pandas as pd

from . import analysis, boundaries, config, forecasts

TEMPLATE = config.ROOT / "daft" / "templates" / "dashboard.html"
OUT = config.ROOT / "docs" / "index.html"

MAP_BOX = (118.0, -18.5, 144.5, -8.5)  # west, south, east, north
SHORT = {"arafura_nt": "Arafura", "torres_capeyork": "Torres Strait", "timor_kimberley": "Timor Sea"}


def _e(s) -> str:
    return html.escape("" if s is None or (isinstance(s, float) and pd.isna(s)) else str(s))


def _month_range(start: pd.Timestamp, end: pd.Timestamp) -> list[str]:
    return [p.strftime("%Y-%m") for p in pd.period_range(start, end, freq="M")]


def build(detections: pd.DataFrame, events: pd.DataFrame, gt: pd.DataFrame,
          today: date | None = None, out_path=OUT) -> str:
    today = today or date.today()
    today_ts = pd.Timestamp(today)
    cutoff = today_ts - pd.Timedelta(days=config.PUBLICATION_LAG_DAYS)

    gt_pub = analysis.publishable(gt, "apprehension_date", today_ts)
    det_pub = analysis.publishable(detections, "date", today_ts) if not detections.empty else detections
    ev_pub = analysis.publishable(events, "start", today_ts) if not events.empty else events
    cands = analysis.dark_candidates(det_pub) if not det_pub.empty else pd.DataFrame()
    has_sat = not cands.empty

    # Candidate cells (aggregated, never individual detections).
    cells = []
    if has_sat:
        s = config.PARAMS.hotspot_cell_deg
        c = cands.assign(
            clat=((cands["lat"] // s) * s + s / 2).round(3),
            clon=((cands["lon"] // s) * s + s / 2).round(3),
            m=cands["month"].dt.strftime("%Y-%m"),
        )
        agg = c.groupby(["m", "clat", "clon"])["detections"].sum().reset_index()
        cells = [{"month": r.m, "lat": r.clat, "lon": r.clon, "count": int(r.detections)}
                 for r in agg.itertuples()]

    mon = analysis.monthly(cands, ev_pub, gt_pub) if (has_sat or not gt_pub.empty) else pd.DataFrame()
    monthly = []
    if not mon.empty:
        for r in mon.itertuples():
            monthly.append({"month": r.month.strftime("%Y-%m"), "region": r.region,
                            "apprehended": int(r.apprehended_vessels), "candidates": int(r.candidates)})

    first = gt_pub["apprehension_date"].min() if not gt_pub.empty else cutoff
    if has_sat:
        first = min(first, cands["date"].min())
    month_range = _month_range(first, cutoff)

    appr = [{
        "id": r.event_id, "date": r.apprehension_date.strftime("%Y-%m-%d"),
        "place": r.gazetteer_place, "text": r.place_text, "lat": r.lat, "lon": r.lon,
        "precision": r.loc_precision, "region": r.region, "vessels": int(r.vessels),
        "crew": None if pd.isna(r.crew) else int(r.crew),
        "catch": None if pd.isna(r.catch_notes) else r.catch_notes,
        "operation": None if pd.isna(r.operation) else r.operation, "url": r.source_url,
    } for r in gt_pub.dropna(subset=["lat", "lon"]).itertuples()]

    data = {
        "generated": today.isoformat(),
        "cutoff": cutoff.strftime("%Y-%m-%d"),
        "has_satellite": has_sat,
        "aois": [{"key": a.key, "name": a.name, "short": SHORT.get(a.key, a.name),
                  "w": a.west, "s": a.south, "e": a.east, "n": a.north}
                 for a in config.AOIS.values()],
        "land": boundaries.land_clip(*MAP_BOX, simplify=0.03),
        "apprehensions": appr,
        "cells": cells,
        "monthly": monthly,
        "monthRange": month_range,
    }

    # ---- Headline text, computed so it always matches the data -------------
    n_vessels = int(gt_pub["vessels"].sum()) if not gt_pub.empty else 0
    n_events = len(gt_pub)
    by_region = gt_pub.groupby("region")["vessels"].sum().sort_values(ascending=False) if n_events else pd.Series(dtype=int)
    top_share = (by_region.iloc[0] / n_vessels) if n_vessels else 0
    span = (f"{gt_pub['apprehension_date'].min():%B %Y} to {gt_pub['apprehension_date'].max():%B %Y}"
            if n_events else "the period")
    busiest = (gt_pub.assign(m=gt_pub["apprehension_date"].dt.to_period("M"))
               .groupby("m")["vessels"].sum().sort_values(ascending=False)) if n_events else pd.Series(dtype=int)

    title = (f"{n_vessels} foreign fishing vessels seized in announced operations since "
             f"{gt_pub['apprehension_date'].min():%B %Y}") if n_events else "Northern waters monitor"
    if len(by_region):
        leaders = [k for k, v in by_region.items() if v == by_region.iloc[0]]
        names = " and ".join(SHORT.get(k, k) for k in leaders)
        lead_txt = (f"The {names} regions each account for {top_share:.0%} of them" if len(leaders) > 1
                    else f"The {names} region accounts for {top_share:.0%} of them")
    else:
        lead_txt = "No seizures announced yet"
    lede = (f"{lead_txt}. Satellite dark-vessel candidates are layered on "
            f"the same map {'below' if has_sat else 'once the first Global Fishing Watch run completes'}, "
            "and checked against these seizures.")

    val = analysis.validate(cands, gt_pub) if has_sat else None
    vs = val.summary() if val else None
    sc = forecasts.score()

    place_counts = gt_pub[gt_pub["loc_precision"] != "region"]["gazetteer_place"].value_counts()
    top_place = (place_counts.index[0], int(place_counts.iloc[0])) if len(place_counts) else (None, 0)
    figs = [
        ("", f"{n_vessels}", f"vessels in {n_events} announced apprehensions, {span}"),
        ("", f"{int(busiest.iloc[0]) if len(busiest) else 0}",
         f"vessels in the busiest month, {busiest.index[0].strftime('%B %Y')}" if len(busiest) else "no busy month yet"),
        ("", f"{top_place[1]}", f"separate seizures near {top_place[0]}, more than any other place"
         if top_place[0] else "no repeated place yet"),
        ("hi", f"{vs['hit_rate']:.0%} vs {vs['null_hit_rate']:.0%}" if vs and vs["n_events"] else "pending",
         f"of seizures had a satellite candidate nearby in the week before, against chance alone. {vs['verdict']}"
         if vs and vs["n_events"] else "satellite validation starts with the first data run"),
    ]
    figs_html = "\n".join(f'<div class="fig {c}"><b>{_e(v)}</b><span>{_e(t)}</span></div>' for c, v, t in figs)

    if vs and vs["n_events"]:
        val_title = (f"{vs['hit_rate']:.0%} of seizures had a candidate nearby, against "
                     f"{vs['null_hit_rate']:.0%} by chance. {vs['verdict']}")
        val_text = (f"Test fixed in advance: a radar or optical candidate within {vs['hit_radius_km']:.0f} km in the "
                    f"{vs['hit_window_days']} days before an announced apprehension. The chance rate repeats the test "
                    f"with dates shifted by {', '.join(str(abs(s)) for s in vs['null_shifts_days'][:3])} days either way. "
                    f"Lift: {vs['lift']:.2f}x." if vs["lift"] else "")
    else:
        val_title = "Validation: waiting for satellite data"
        val_text = (f"Each seizure will be checked for a radar or optical dark-vessel candidate within "
                    f"{config.PARAMS.hit_radius_km:.0f} km in the {config.PARAMS.hit_window_days} days before it, "
                    "and compared with the rate expected by chance. The test is fixed in advance so it cannot be tuned "
                    "to look good.")
    if sc["resolved"]:
        fc_title = f"Forecast record: Brier score {sc['brier']:.3f} over {sc['resolved']} resolved"
        fc_text = "Lower is better; 0.25 is what always answering 50% earns. Open forecasts: " + str(sc["open"]) + "."
    else:
        fc_title = "Forecast record: starts in 2027"
        fc_text = ("Monthly forecasts are logged before the event, resolved against public releases and scored "
                   f"with Brier scores. Logged so far: {sc['open']}.")

    rows = []
    for a in sorted(appr, key=lambda x: x["date"], reverse=True):
        rows.append(
            f"<tr><td class=\"d\">{_e(pd.Timestamp(a['date']).strftime('%-d %b %Y'))}</td><td>{_e(a['text'])}</td><td class=\"n\">{_e(a['vessels'])}</td>"
            f"<td class=\"n\">{_e(a['crew'])}</td><td>{_e(a['catch'])}</td><td>{_e(a['operation'])}</td>"
            f"<td><a href=\"{_e(a['url'])}\" target=\"_blank\" rel=\"noopener\">"
            f"{'AFMA' if 'afma.gov.au' in a['url'] else 'ABF'}</a></td></tr>")

    region_totals = "; ".join(f"{config.AOIS[k].name} {int(v)}" for k, v in by_region.items())
    chart_title = (f"Seizures by region: {region_totals}" if n_events else "Monthly activity by region")
    chart_note = ("Dark-vessel candidates are added as a second series once satellite data is loaded."
                  if not has_sat else "Yellow: dark-vessel candidates.")

    attrib = "Powered by Global Fishing Watch (non-commercial use)." if has_sat else ""

    page = TEMPLATE.read_text()
    replacements = {
        "__TITLE__": _e(title), "__LEDE__": _e(lede), "__CUTOFF__": _e(data["cutoff"]),
        "__GENERATED__": _e(data["generated"]), "__FIGS__": figs_html,
        "__CHART_TITLE__": _e(chart_title), "__CHART_NOTE__": _e(chart_note),
        "__VAL_TITLE__": _e(val_title), "__VAL_TEXT__": _e(val_text),
        "__FC_TITLE__": _e(fc_title), "__FC_TEXT__": _e(fc_text),
        "__ROWS__": "\n".join(rows), "__LAG__": str(config.PUBLICATION_LAG_DAYS),
        "__ATTRIB__": _e(attrib),
        "__DATA__": json.dumps(data, separators=(",", ":")).replace("</", "<\\/"),
    }
    for k, v in replacements.items():
        page = page.replace(k, v)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(page)
    return str(out_path)
