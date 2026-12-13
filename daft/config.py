"""DAFT (Darwin Adjacent Fish Thieves) configuration.

Every analytic threshold lives here so it can be published and pre-registered.
Change a threshold only with a dated note in docs/METHODS.md, never silently.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = DATA / "raw"
PROCESSED = DATA / "processed"
GROUNDTRUTH = DATA / "groundtruth"
FORECASTS = DATA / "forecasts"
BOUNDARIES = DATA / "boundaries"
SITE = ROOT / "docs" / "site"
REPORTS = ROOT / "reports"

GFW_TOKEN_ENV = "GFW_API_ACCESS_TOKEN"

# ---------------------------------------------------------------------------
# Areas of interest. Simple lon/lat boxes; they include some land, which is
# harmless because the satellite datasets only contain detections at sea.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AOI:
    key: str
    name: str
    west: float
    south: float
    east: float
    north: float

    def polygon_coords(self) -> list[list[float]]:
        return [
            [self.west, self.south],
            [self.east, self.south],
            [self.east, self.north],
            [self.west, self.north],
            [self.west, self.south],
        ]

    def geojson(self) -> dict:
        """A GeoJSON FeatureCollection, the shape the GFW API accepts."""
        return {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"name": self.key},
                    "geometry": {"type": "Polygon", "coordinates": [self.polygon_coords()]},
                }
            ],
        }

    def contains(self, lon: float, lat: float) -> bool:
        return self.west <= lon <= self.east and self.south <= lat <= self.north


AOIS: dict[str, AOI] = {
    a.key: a
    for a in [
        AOI("arafura_nt", "Arafura Sea and NT coast", 129.0, -14.5, 138.5, -8.8),
        AOI("torres_capeyork", "Torres Strait and Cape York", 141.0, -11.6, 144.2, -9.0),
        AOI("timor_kimberley", "Timor Sea, MoU Box and Kimberley", 118.5, -18.0, 129.0, -10.5),
    ]
}


def region_for(lon: float, lat: float) -> str | None:
    for aoi in AOIS.values():
        if aoi.contains(lon, lat):
            return aoi.key
    return None


# ---------------------------------------------------------------------------
# Global Fishing Watch datasets (ids checked against the API docs, Dec 2026).
# ---------------------------------------------------------------------------

DATASET_SAR = "public-global-sar-presence:latest"
DATASET_S2 = "public-global-sentinel2-presence:latest"
DATASET_EFFORT = "public-global-fishing-effort:latest"
DATASET_GAPS = "public-global-gaps-events:latest"
DATASET_ENCOUNTERS = "public-global-encounters-events:latest"
DATASET_LOITERING = "public-global-loitering-events:latest"

# SAR coverage of good quality starts 2022 (GFW technical docs).
EARLIEST_DATE = "2022-01-01"

# GFW data runs about 72-96 hours behind real time.
GFW_DELAY_DAYS = 4


# ---------------------------------------------------------------------------
# Pre-registered analysis parameters.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AnalysisParams:
    # Validation: a ground-truth apprehension counts as "anticipated" when at
    # least one dark-vessel candidate lies within this radius in the window
    # of days before (and including) the apprehension date.
    hit_radius_km: float = 50.0
    hit_window_days: int = 7
    # Null model for validation: the same test repeated with dates shifted by
    # these offsets, to estimate how often a hit happens by chance.
    null_shifts_days: tuple[int, ...] = (-90, -60, -45, 45, 60, 90)
    # Grid size for hotspot maps, in degrees.
    hotspot_cell_deg: float = 0.25
    # Distance from the EEZ outer limit treated as "at the line".
    boundary_buffer_km: float = 25.0
    # Anomaly flag: Poisson tail probability below this marks an unusual month.
    anomaly_p: float = 0.05
    # Location precisions used in validation ("region" centroids are too vague).
    validation_precisions: tuple[str, ...] = ("named", "approx")


PARAMS = AnalysisParams()


# ---------------------------------------------------------------------------
# Publication guardrail: never publish anything newer than this many days.
# Detection data can help the people being watched if it is published in
# near real time, so public outputs always lag.
# ---------------------------------------------------------------------------

PUBLICATION_LAG_DAYS = int(os.environ.get("DAFT_PUBLICATION_LAG_DAYS", "30"))


# ---------------------------------------------------------------------------
# Boundaries (Geoscience Australia, Australian Maritime Boundaries 2020).
# The download links are on these data.gov.au pages; the pipeline tries the
# URLs below and carries on without boundaries if they fail.
# ---------------------------------------------------------------------------

BOUNDARY_SOURCES = {
    "treaties": {
        "page": "https://data.gov.au/data/dataset/9331a81f-eeb2-4343-bbf8-b146f9af35f5",
        "zip": "https://d28rz98at9flks.cloudfront.net/140090/140090_00_0.zip",
    },
}

# Version 2: Australia's EEZ polygon (Marine Regions, CC BY) and port locations.
MARINE_REGIONS_WFS = "https://geo.vliz.be/geoserver/MarineRegions/wfs"
AU_EEZ_NAME = "Australian Exclusive Economic Zone"
NATURAL_EARTH_PORTS = (
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_ports.geojson"
)
STUDY_BOX = (118.0, -18.5, 144.5, -8.5)  # west, south, east, north: covers every AOI


@dataclass(frozen=True)
class V2Params:
    """Version 2 test, registered 14 December 2026 (docs/METHODS.md). Do not edit casually."""
    registered: str = "2026-12-14"
    confirmatory_from: str = "2026-12-15"
    radius_km: float = 20.0
    hazard_days: int = 3
    secondary_hazard_days: int = 7
    control_shifts_days: tuple[int, ...] = (-35, -28, -21, -14, 14, 21, 28, 35)
    min_imaged_controls: int = 2
    coverage_radius_km: float = 100.0
    port_buffer_km: float = 5.0
    persist_cell_deg: float = 0.05
    persist_share: float = 0.75
    persist_min_months: int = 6
    n_permutations: int = 10_000
    n_bootstrap: int = 5_000
    alpha: float = 0.05
    seed: int = 20261214
    lead_p: float = 0.01
    lead_min_detections: int = 3
    lead_exclusion_km: float = 50.0
    lead_exclusion_days: int = 14
    confirmatory_min_events: int = 20


V2 = V2Params()

NATURAL_EARTH_LAND = (
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_land.geojson"
)

USER_AGENT = "DAFT-research-bot/1.0 (open-source fisheries OSINT project; contact via GitHub repo)"


@dataclass
class RunConfig:
    start: str
    end: str
    aois: list[str] = field(default_factory=lambda: list(AOIS))
    token: str | None = field(default_factory=lambda: os.environ.get(GFW_TOKEN_ENV))
