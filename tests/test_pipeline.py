"""Tests for DAFT. Run with: python -m pytest -q"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from daft import analysis, config, dashboard, forecasts, gazetteer, gfw, groundtruth, report

FIX = Path(__file__).parent / "fixtures"


# ---------------------------------------------------------------- gazetteer

def test_every_seed_place_is_in_the_gazetteer():
    seed = pd.read_csv(groundtruth.SEED_FILE)
    missing = set(seed["gazetteer_place"]) - set(gazetteer.PLACES)
    assert not missing, missing


def test_find_places_prefers_specific_names():
    hits = gazetteer.find_places("near Little Adolphus Island in the Torres Strait")
    assert hits[0] == "Little Adolphus Island"
    assert "Torres Strait" in hits


def test_every_gazetteer_point_falls_in_a_monitored_region():
    for name, p in gazetteer.PLACES.items():
        assert config.region_for(p.lon, p.lat), name


# -------------------------------------------------------------- ground truth

def test_seed_loads_with_coordinates_and_unique_ids():
    gt = groundtruth.load()
    assert len(gt) >= 84
    assert gt["event_id"].is_unique
    assert set(gt["date_precision"]) <= {"day", "range", "month"}
    assert gt["source_url"].str.startswith("https://").all()
    assert gt["lat"].notna().all() and gt["region"].notna().all()
    assert set(gt["loc_precision"]) <= {"named", "approx", "region"}


def test_parse_release_extracts_dates_places_vessels_and_operation():
    c = groundtruth.parse_release((FIX / "abf_release.html").read_text(), "https://example.org/x")
    assert c.published == "2027-03-06"
    assert "2027-03-02" in c.event_dates and "2027-03-04" in c.event_dates
    assert c.places.split(";")[:2] == ["Trochus Island", "Escape River"] or set(c.places.split(";")) >= {
        "Trochus Island", "Escape River"}
    assert "2" in c.vessels_mentioned.split(";")
    assert c.operation == "BROADSTAFF"


# -------------------------------------------------------------------- gfw io

def test_month_chunks_split_on_calendar_months():
    assert gfw.month_chunks("2026-01-15", "2026-03-10") == [
        ("2026-01-15", "2026-02-01"), ("2026-02-01", "2026-03-01"), ("2026-03-01", "2026-03-10")]


def test_flatten_and_normalise_report_payload():
    payload = {"entries": [{"public-global-sentinel2-presence:v1.0": [
        {"date": "2026-09-22", "lat": -14.0, "lon": 121.8, "detections": 2},
        {"date": "2026-09-23", "lat": -14.1, "lon": 121.7, "detections": 1}]}]}
    df = gfw._normalise_detections(gfw._flatten_report(payload), "s2", "timor_kimberley", False)
    assert list(df.columns) == gfw.DETECTION_COLUMNS
    assert df["detections"].sum() == 3 and not df["matched"].any()


def test_normalise_events_handles_nested_fields_in_both_cases():
    raw = pd.DataFrame([
        {"id": "a", "type": "gap", "start": "2026-05-01T03:00:00Z", "end": "2026-05-01T20:00:00Z",
         "position": {"lat": -10.9, "lon": 136.8}, "vessel": {"id": "v1", "flag": "IDN", "type": "fishing"},
         "gap": {"durationHours": 17.0, "distanceKm": "40.2", "intentionalDisabling": True}},
        {"id": "b", "type": "encounter", "start": "2026-05-02", "end": "2026-05-02",
         "position": {"lat": -11.0, "lon": 136.9}, "vessel": {"id": "v2", "flag": "IDN", "type": "carrier"},
         "gap": None},
    ])
    ev = gfw._normalise_events(raw, "arafura_nt")
    assert ev.loc[0, "gap_hours"] == 17.0 and ev.loc[0, "intentional"] is True
    assert ev.loc[1, "flag"] == "IDN" and pd.isna(ev.loc[1, "gap_hours"])


def test_fetcher_refuses_to_run_without_a_token(monkeypatch):
    monkeypatch.delenv(config.GFW_TOKEN_ENV, raising=False)
    with pytest.raises(gfw.MissingTokenError):
        gfw.GFWFetcher(token=None)


# ------------------------------------------------------------------ analysis

def test_haversine_matches_a_known_distance():
    # One degree of latitude is about 111.2 km.
    assert abs(analysis.haversine_km(-10.0, 140.0, -11.0, 140.0) - 111.2) < 0.5


def test_poisson_tail():
    assert analysis.poisson_upper_tail(0, 3.0) == 1.0
    assert abs(analysis.poisson_upper_tail(1, 2.0) - (1 - np.exp(-2))) < 1e-9
    assert analysis.poisson_upper_tail(12, 3.0) < 0.001


def _gt_one(day="2026-05-10", lat=-11.0, lon=136.8):
    return pd.DataFrame([{"event_id": "E1", "apprehension_date": pd.Timestamp(day), "lat": lat, "lon": lon,
                          "loc_precision": "approx", "gazetteer_place": "Cape Wessel", "region": "arafura_nt",
                          "vessels": 1}])


def _det(rows):
    return pd.DataFrame(rows, columns=["date", "lat", "lon", "detections", "matched", "source", "aoi"])


def test_validation_hit_inside_radius_and_window_and_miss_outside():
    background = [(f"2026-0{m}-15", -9.0, 130.0, 1, False, "sar", "arafura_nt") for m in range(1, 10)]
    near = _det(background + [("2026-05-07", -11.1, 136.9, 1, False, "s2", "arafura_nt")])
    res = analysis.validate(analysis.dark_candidates(near, with_boundaries=False), _gt_one())
    assert res.n_events == 1 and res.hits == 1
    far = _det(background + [("2026-05-07", -9.0, 131.0, 1, False, "s2", "arafura_nt")])
    res2 = analysis.validate(analysis.dark_candidates(far, with_boundaries=False), _gt_one())
    assert res2.hits == 0
    late = _det(background + [("2026-05-12", -11.0, 136.8, 1, False, "s2", "arafura_nt")])
    res3 = analysis.validate(analysis.dark_candidates(late, with_boundaries=False), _gt_one())
    assert res3.hits == 0, "a detection after the apprehension must not count"


def test_matched_detections_are_not_candidates():
    d = _det([("2026-05-07", -11.0, 136.8, 3, True, "sar", "arafura_nt"),
              ("2026-05-07", -11.0, 136.8, 2, False, "sar", "arafura_nt")])
    c = analysis.dark_candidates(d, with_boundaries=False)
    assert c["detections"].sum() == 2


def test_monthly_flags_an_unusual_month():
    rows = []
    for m in range(1, 7):
        n = 3 if m < 6 else 15
        rows += [(f"2026-0{m}-10", -11.0, 136.0, 1, False, "sar", "arafura_nt")] * n
    c = analysis.dark_candidates(_det(rows), with_boundaries=False)
    mon = analysis.monthly(c, pd.DataFrame(), _gt_one())
    june = mon[mon["month"] == pd.Timestamp("2026-06-01")].iloc[0]
    assert june["unusually_high"] and june["expected_candidates"] == 3.0


def test_publication_lag_drops_recent_rows():
    df = pd.DataFrame({"d": pd.to_datetime(["2026-10-01", "2026-12-01"])})
    out = analysis.publishable(df, "d", pd.Timestamp("2026-12-12"), lag_days=30)
    assert list(out["d"].dt.strftime("%Y-%m-%d")) == ["2026-10-01"]


# ----------------------------------------------------------------- forecasts

def test_forecast_ledger_add_resolve_score(tmp_path, monkeypatch):
    monkeypatch.setattr(forecasts, "LEDGER", tmp_path / "ledger.csv")
    a = forecasts.add("Q1?", 0.8, "2027-02-01", "ABF release", today="2027-01-05")
    b = forecasts.add("Q2?", 0.3, "2027-02-01", "ABF release", today="2027-01-05")
    forecasts.resolve(a, True, today="2027-02-02")
    forecasts.resolve(b, False, today="2027-02-02")
    s = forecasts.score()
    assert s["resolved"] == 2 and abs(s["brier"] - ((0.2 ** 2 + 0.3 ** 2) / 2)) < 1e-9
    with pytest.raises(ValueError):
        forecasts.resolve(a, False)


def test_forecast_probability_must_be_valid(tmp_path, monkeypatch):
    monkeypatch.setattr(forecasts, "LEDGER", tmp_path / "ledger.csv")
    with pytest.raises(ValueError):
        forecasts.add("Q?", 1.4, "2027-02-01", "x")


# ------------------------------------------------------------- report & site

def test_report_refuses_months_inside_the_lag():
    assert not report.month_is_publishable("2026-12", today=date(2026, 12, 20))
    assert report.month_is_publishable("2026-10", today=date(2026, 12, 20))


def test_dashboard_builds_with_ground_truth_only(tmp_path):
    gt = groundtruth.load()
    out = tmp_path / "index.html"
    dashboard.build(pd.DataFrame(columns=gfw.DETECTION_COLUMNS), pd.DataFrame(), gt,
                    today=date(2026, 12, 12), out_path=out)
    html = out.read_text()
    assert "__" not in html.split("<script>")[0], "an unreplaced placeholder remains"
    assert "foreign fishing vessels seized" in html
    # Events after the 30-day cutoff (Nov 17 and Nov 22) must not be published.
    assert "2026-11-22" not in html and "2026-11-17" not in html
    assert "2026-10-06" in html


# ------------------------------------------------- fetcher with a fake API

class _Res:
    def __init__(self, df):
        self._df = df

    def df(self):
        return self._df


class _FakeFourWings:
    def __init__(self):
        self.calls = []

    async def create_sar_presence_report(self, **kw):
        self.calls.append(kw)
        matched = "true" in kw["filters"][0]
        return _Res(pd.DataFrame([{"date": kw["start_date"], "lat": -11.0, "lon": 136.8,
                                   "detections": 2 if matched else 1}]))

    async def create_fishing_effort_report(self, **kw):
        return _Res(pd.DataFrame([{"flag": "IDN", "hours": 12.5}]))


class _FakeEvents:
    async def get_all_events(self, **kw):
        if kw["offset"] > 0:
            return _Res(pd.DataFrame())
        return _Res(pd.DataFrame([{"id": kw["datasets"][0][:20], "type": "gap", "start": kw["start_date"],
                                   "end": kw["start_date"], "position": {"lat": -11.0, "lon": 136.8},
                                   "vessel": {"id": "v", "flag": "IDN", "type": "fishing"},
                                   "gap": {"durationHours": 9.0}}]))


class _FakeClient:
    def __init__(self):
        self.fourwings = _FakeFourWings()
        self.events = _FakeEvents()


def _fake_fetcher(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RAW", tmp_path / "raw")
    f = gfw.GFWFetcher.__new__(gfw.GFWFetcher)
    f.token, f.refresh, f.deadline, f._fake = "t", False, None, _FakeClient()
    return f


def test_fetcher_end_to_end_with_fake_api(tmp_path, monkeypatch):
    f = _fake_fetcher(tmp_path, monkeypatch)
    aoi = config.AOIS["arafura_nt"]
    sar = f.sar(aoi, "2025-01-01", "2025-03-01")
    assert len(sar) == 4 and set(sar["matched"]) == {True, False}
    assert f._fake.fourwings.calls[0]["geojson"]["type"] == "FeatureCollection"

    class _Resp:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"entries": [{"public-global-sentinel2-presence:v1": [
                {"date": "2025-01-05", "lat": -10.9, "lon": 136.7, "detections": 1}]}]}

    monkeypatch.setattr(gfw.requests, "post", lambda *a, **k: _Resp())
    s2 = f.s2(aoi, "2025-01-01", "2025-02-01")
    assert s2.iloc[0]["source"] == "s2"
    ev = f.events(aoi, "2025-01-01", "2025-02-01")
    assert len(ev) == 3 and ev["gap_hours"].iloc[0] == 9.0
    eff = f.effort(aoi, "2025-01-01", "2025-02-01")
    assert eff.iloc[0]["hours"] == 12.5
    # Finished months are cached: a second call makes no new API request.
    n = len(f._fake.fourwings.calls)
    f.sar(aoi, "2025-01-01", "2025-03-01")
    assert len(f._fake.fourwings.calls) == n


def test_fetch_budget_stops_cleanly(tmp_path, monkeypatch):
    f = _fake_fetcher(tmp_path, monkeypatch)
    f.deadline = 0  # already expired
    with pytest.raises(gfw.BudgetExceeded):
        f.sar(config.AOIS["arafura_nt"], "2025-01-01", "2025-02-01")


def test_afma_listing_links_relative_and_absolute():
    html = ('<a href="/news/six-foreign-fishers-found-guilty">Six foreign fishers found guilty</a>'
            '<a href="https://www.afma.gov.au/news/ten-foreign-fishers">Ten foreign fishers</a>'
            '<a href="/news?page=2">Next</a><a href="/about">About</a>')
    links = groundtruth._afma_listing_links(html)
    assert [u for u, _ in links] == ["https://www.afma.gov.au/news/six-foreign-fishers-found-guilty",
                                     "https://www.afma.gov.au/news/ten-foreign-fishers"]
    assert all(groundtruth._is_enforcement(t) for _, t in links)


def test_binomial_tail_and_verdict():
    from daft import analysis
    assert abs(analysis.binom_upper_tail(21, 28, 0.6547619) - 0.196) < 0.002
    assert abs(analysis.binom_upper_tail(0, 10, 0.3) - 1.0) < 1e-9
    assert analysis.verdict(None).startswith("Not enough")
    assert analysis.verdict(0.01).startswith("Better than chance")
    assert analysis.verdict(0.2).startswith("Not yet distinguishable")
