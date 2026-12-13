"""Version 2: cleaning, case-crossover and leads on synthetic data."""

import json

import numpy as np
import pandas as pd
import pytest

from daft import boundaries, v2


@pytest.fixture
def eez(tmp_path, monkeypatch):
    """A fake 'Australian EEZ': everything south of 10S in the study box."""
    f = tmp_path / "au_eez.json"
    f.write_text(json.dumps({"meta": {"selected": ["test"]}, "geometry": {
        "type": "Polygon", "coordinates": [[[118, -18.5], [144.5, -18.5], [144.5, -10], [118, -10], [118, -18.5]]]}}))
    ports = tmp_path / "ports.json"
    ports.write_text(json.dumps([{"name": "Darwin", "lat": -12.47, "lon": 130.855}]))
    monkeypatch.setattr(boundaries, "AU_EEZ_FILE", f)
    monkeypatch.setattr(boundaries, "PORTS_FILE", ports)
    boundaries.au_eez.cache_clear()
    boundaries.ports.cache_clear()
    monkeypatch.setattr(boundaries, "layers", lambda: {"mou_box": None, "eez_line": None})
    yield
    boundaries.au_eez.cache_clear()
    boundaries.ports.cache_clear()


def _det(rows):
    df = pd.DataFrame(rows, columns=["date", "lat", "lon", "detections"])
    df["date"] = pd.to_datetime(df["date"])
    return df.assign(matched=False, source="s2", aoi="arafura_nt")


def test_clean_stages(eez):
    days = pd.date_range("2025-01-01", "2025-12-31", freq="7D")
    rows = []
    for d in days:
        rows.append((d, -12.47, 130.86, 3))     # at Darwin port
        rows.append((d, -11.20, 133.00, 1))     # the same mooring every week: always busy
        rows.append((d, -9.50, 133.00, 1))      # north of the line
    rows.append((days[3], -11.80, 135.10, 2))   # a one-off: should survive
    df = _det(rows)
    out = v2.clean(df, df)
    labels = [s[0] for s in out.stages]
    counts = [s[1] for s in out.stages]
    assert counts[0] == df["detections"].sum()
    assert counts[1] == counts[0] - len(days)            # north of the line removed
    assert counts[3] == counts[2] - 3 * len(days)        # port removed
    assert len(out.data) == 1 and out.data.iloc[0]["lon"] == 135.10
    assert "always-busy" in labels[-1]
    assert any("MoU" in n for n in out.notes)


def test_clean_refuses_without_eez(monkeypatch, tmp_path):
    monkeypatch.setattr(boundaries, "AU_EEZ_FILE", tmp_path / "missing.json")
    boundaries.au_eez.cache_clear()
    df = _det([("2025-01-01", -12, 131, 1)])
    with pytest.raises(v2.V2Unavailable):
        v2.clean(df, df)
    boundaries.au_eez.cache_clear()


def _world(effect: float, n_events=30, seed=1):
    """Daily coverage everywhere; background boats; optional extra boats before seizures."""
    rng = np.random.default_rng(seed)
    days = pd.date_range("2024-01-01", "2025-12-31", freq="D")
    cov = _det([(d, -12.0, 133.0, 1) for d in days])           # one detection a day: imaged within 100 km
    events, rows = [], []
    for i in range(n_events):
        t = pd.Timestamp("2024-03-15") + pd.Timedelta(days=int(rng.integers(0, 600)))
        lat, lon = -11.5 - rng.random(), 132.5 + rng.random()
        events.append({"event_id": f"E{i}", "apprehension_date": t, "gazetteer_place": "x",
                       "lat": lat, "lon": lon, "loc_precision": "named"})
        for d in pd.date_range(t - pd.Timedelta(days=60), t + pd.Timedelta(days=60)):
            if rng.random() < 0.2:
                rows.append((d, lat + 0.05, lon, 1))
        for k in range(1, 4):
            if rng.random() < effect:
                rows.append((t - pd.Timedelta(days=k), lat, lon + 0.05, 2))
    return _det(rows), cov, pd.DataFrame(events)


def test_case_crossover_finds_planted_signal():
    exp, cov, ev = _world(effect=0.8)
    r = v2.case_crossover(exp, cov, ev, n_perm=2000, n_boot=500)
    assert r.n_testable == len(ev)
    assert r.rate_ratio > 2
    assert r.p_value < 0.01
    assert r.ci[0] > 1
    assert r.verdict.startswith("Better than chance")


def test_case_crossover_null_is_not_significant():
    exp, cov, ev = _world(effect=0.0, seed=7)
    r = v2.case_crossover(exp, cov, ev, n_perm=2000, n_boot=500)
    assert r.p_value > 0.05
    assert 0.4 < r.rate_ratio < 2.0


def test_unimaged_windows_are_missing_not_zero():
    exp, cov, ev = _world(effect=0.0, n_events=1, seed=3)
    t = ev.iloc[0]["apprehension_date"]
    hazard = [t - pd.Timedelta(days=k) for k in range(1, 4)]
    cov2 = cov[~cov["date"].isin(hazard)]
    exp2 = exp[~exp["date"].isin(hazard)]
    r = v2.case_crossover(exp2, cov2, ev, n_perm=200, n_boot=50)
    assert r.n_testable == 0
    assert r.verdict == "No testable events yet."


def test_leads_flags_new_activity_but_not_explained_activity():
    days = pd.date_range("2024-01-01", "2025-03-31", freq="D")
    cov = _det([(d, -12.0, 133.0, 1) for d in days])
    rows = [(d, -11.9, 133.1, 5) for d in pd.date_range("2025-03-01", "2025-03-10")]   # sudden activity
    rows += [(d, -11.0, 131.0, 4) for d in pd.date_range("2025-03-01", "2025-03-05")]  # near a seizure
    exp = _det(rows)
    gt = pd.DataFrame([{"event_id": "A", "apprehension_date": pd.Timestamp("2025-03-08"),
                        "lat": -11.05, "lon": 131.02}])
    out = v2.leads(exp, cov, gt, "2025-03")
    assert len(out) == 1
    assert abs(out.iloc[0]["lon"] - 133.125) < 1e-6
    assert out.iloc[0]["p_value"] < 0.01


def test_end_to_end_dashboard_with_v2(eez, tmp_path):
    from daft import cli
    exp, cov, ev = _world(effect=0.8, n_events=25, seed=11)
    raw = tmp_path / "raw"
    for kind, df in (("s2_small", exp), ("s2", exp), ("s2_all", cov)):
        for m, g in df.assign(m=df["date"].dt.strftime("%Y-%m")).groupby("m"):
            p = raw / kind / "arafura_nt" / f"{m}.csv.gz"
            p.parent.mkdir(parents=True, exist_ok=True)
            g.assign(date=g["date"].dt.strftime("%Y-%m-%d"), source=kind).drop(columns="m").to_csv(p, index=False)
    gt = ev.assign(place_text="near x", region="arafura_nt", vessels=1, crew=5, catch_notes=None,
                   operation=None, source_url="https://www.abf.gov.au/x")
    site = tmp_path / "index.html"
    summary = cli._build(cli.load_detections(raw), pd.DataFrame(), out_dir=tmp_path / "proc", site=site,
                         gt=gt, raw=raw)
    s2 = summary["version2"]
    assert s2["status"] == "computed"
    assert s2["primary"]["n_testable"] == 25
    assert s2["primary"]["p_value"] < 0.01
    assert s2["confirmatory"]["n_testable"] == 0 and not s2["confirmatory"]["ready"]
    html = site.read_text()
    assert "Version 2: rate ratio" in html and "Better than chance" in html
    assert "Unexplained activity" in html
    assert "Version 1 (retired" in html


def test_range_dated_events_are_not_tested():
    exp, cov, ev = _world(effect=0.8, n_events=10, seed=5)
    ev = ev.assign(date_precision=["range"] * 3 + ["day"] * 7)
    r = v2.case_crossover(exp, cov, ev, n_perm=200, n_boot=50)
    assert r.n_events == 7


def test_official_mou_box_contains_the_right_reefs():
    import shapely
    box = boundaries.mou_box_official()
    inside = {"Ashmore": (123.042, -12.258), "Cartier": (123.55, -12.53), "Scott": (121.78, -14.05)}
    outside = {"Adele": (123.16, -15.52), "Heywood": (124.05, -13.467), "Darwin": (130.84, -12.46)}
    assert all(shapely.contains_xy(box, x, y) for x, y in inside.values())
    assert not any(shapely.contains_xy(box, x, y) for x, y in outside.values())
    km2 = box.area * 111.32 ** 2 * 0.97
    assert 45_000 < km2 < 52_000  # "about 50,000 km2" (AFMA)
