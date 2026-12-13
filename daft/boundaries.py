"""Maritime boundaries and coastline.

Boundaries come from Geoscience Australia's Australian Maritime Boundaries
2020 (AMB2020). The pipeline downloads the treaties dataset (which includes
the Australia-Indonesia MoU Box) and reads any extra shapefiles you place in
data/boundaries/, such as the Seas and Submerged Lands Act dataset that holds
the EEZ outer limit.

Layer roles are found from attribute text, because the dataset schema can
change between releases:
    "MOU" or "Memorandum"          -> the MoU Box (traditional fishing area)
    "Exclusive Economic Zone"/EEZ  -> EEZ outer limit

If nothing is found, the analysis still runs; MoU and distance-to-line fields
are left empty and the report says so. Geometry is never invented.
"""

from __future__ import annotations

import io
import json
import zipfile
from functools import lru_cache

import requests
from pyproj import Transformer
from shapely.geometry import Point, shape
from shapely.ops import transform, unary_union

from . import config

# GDA94 / Australian Albers: equal-area, metres, suited to distances here.
_TO_ALBERS = Transformer.from_crs("EPSG:4326", "EPSG:3577", always_xy=True).transform


def download(timeout: int = 120) -> list[str]:
    """Fetch boundary archives into data/boundaries/. Returns what was saved."""
    saved = []
    config.BOUNDARIES.mkdir(parents=True, exist_ok=True)
    for key, src in config.BOUNDARY_SOURCES.items():
        target = config.BOUNDARIES / key
        if target.exists() and any(target.rglob("*.shp")):
            continue
        try:
            r = requests.get(src["zip"], timeout=timeout, headers={"User-Agent": config.USER_AGENT})
            r.raise_for_status()
            zipfile.ZipFile(io.BytesIO(r.content)).extractall(target)
            saved.append(key)
        except (requests.RequestException, zipfile.BadZipFile) as exc:
            print(f"[boundaries] could not download {key}: {exc}. See {src['page']}")
    return saved


def _read_shapes():
    """Yield (properties, geometry) from every shapefile or GeoJSON present."""
    try:
        import geopandas as gpd
    except ImportError:  # geopandas is optional
        gpd = None
    for path in list(config.BOUNDARIES.rglob("*.shp")) + list(config.BOUNDARIES.rglob("*.geojson")):
        if gpd is not None:
            try:
                gdf = gpd.read_file(path).to_crs("EPSG:4326")
            except Exception as exc:  # unreadable or projection-less file
                print(f"[boundaries] skipped {path.name}: {exc}")
                continue
            for _, row in gdf.iterrows():
                props = {k: v for k, v in row.items() if k != "geometry"}
                yield props, row.geometry
        elif path.suffix == ".geojson":
            data = json.loads(path.read_text())
            for f in data.get("features", []):
                yield f.get("properties", {}), shape(f["geometry"])


def _text(props: dict) -> str:
    return " ".join(str(v) for v in props.values() if isinstance(v, str)).lower()


@lru_cache(maxsize=1)
def layers() -> dict:
    """{'mou_box': polygon or None, 'eez_line': geometry or None} in WGS84."""
    mou, eez = [], []
    for props, geom in _read_shapes():
        if geom is None:
            continue
        t = _text(props)
        if "mou" in t or "memorandum" in t:
            mou.append(geom)
        elif "exclusive economic zone" in t or " eez" in f" {t}":
            eez.append(geom.boundary if geom.geom_type in ("Polygon", "MultiPolygon") else geom)
    return {
        "mou_box": unary_union(mou) if mou else None,
        "eez_line": unary_union(eez) if eez else None,
    }


def in_mou_box(lon: float, lat: float) -> bool | None:
    box = layers()["mou_box"]
    if box is None:
        return None
    if box.geom_type in ("LineString", "MultiLineString"):
        from shapely.ops import polygonize
        polys = list(polygonize(box))
        if not polys:
            return None
        box = unary_union(polys)
    return box.contains(Point(lon, lat))


@lru_cache(maxsize=1)
def _eez_albers():
    line = layers()["eez_line"]
    return transform(_TO_ALBERS, line) if line is not None else None


def km_to_eez_line(lon: float, lat: float) -> float | None:
    line = _eez_albers()
    if line is None:
        return None
    return transform(_TO_ALBERS, Point(lon, lat)).distance(line) / 1000.0


LAND_FILE = config.BOUNDARIES / "ne_50m_land.geojson"


def land_geojson() -> dict | None:
    """Natural Earth 1:50m land (public domain), cached, for maps."""
    if not LAND_FILE.exists():
        try:
            r = requests.get(config.NATURAL_EARTH_LAND, timeout=120)
            r.raise_for_status()
            LAND_FILE.parent.mkdir(parents=True, exist_ok=True)
            LAND_FILE.write_text(r.text)
        except requests.RequestException as exc:
            print(f"[boundaries] no coastline available: {exc}")
            return None
    return json.loads(LAND_FILE.read_text())


def land_clip(west: float, south: float, east: float, north: float,
              simplify: float = 0.0) -> list:
    """Land polygons clipped to a box, as lists of [lon, lat] rings (for maps)."""
    from shapely.geometry import box as sbox

    data = land_geojson()
    if not data:
        return []
    frame = sbox(west, south, east, north)
    rings = []
    for f in data["features"]:
        g = shape(f["geometry"])
        if not g.intersects(frame):
            continue
        clipped = g.intersection(frame)
        if simplify:
            clipped = clipped.simplify(simplify, preserve_topology=True)
        polys = [clipped] if clipped.geom_type == "Polygon" else getattr(clipped, "geoms", [])
        for p in polys:
            if p.geom_type == "Polygon" and not p.is_empty:
                rings.append([[round(x, 3), round(y, 3)] for x, y in p.exterior.coords])
    return rings
