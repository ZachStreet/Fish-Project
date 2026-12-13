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
        "mou_box": unary_union(mou) if mou else mou_box_official(),
        "eez_line": unary_union(eez) if eez else None,
    }


def _dms(d, m, s=0.0):
    return d + m / 60 + s / 3600


# The 1974 MoU Box, from the schedule of coordinates in "Australian Fisheries
# Enforcement Arrangements in the Timor and Arafura Seas" (AFMA / Geoscience
# Australia chartlet, 17 March 2020). Used when no MoU layer is found in the
# boundary files. The b-to-c edge runs north of Ashmore Island, 12 nautical
# miles from its territorial-sea base points; it is approximated here by an
# arc around the Ashmore Islands, so it may be a few km out near Ashmore.
MOU_VERTICES = {
    "a": (-_dms(12, 11, 50), _dms(123, 48)),
    "b": (-_dms(12, 19), _dms(123, 21)),
    "c": (-_dms(12, 30), _dms(123, 6)),
    "d": (-_dms(13, 15), _dms(121, 49)),
    "e": (-_dms(13, 22, 17), _dms(121, 30)),
    "f": (-_dms(14, 25), _dms(121, 30)),
    "g": (-_dms(14, 25), _dms(123, 48)),
}
ASHMORE_CENTRE = (-12.258, 123.042)  # Ashmore Islands, Wikipedia


@lru_cache(maxsize=1)
def mou_box_official():
    import math
    from shapely.geometry import Polygon
    v = MOU_VERTICES
    clat, clon = ASHMORE_CENTRE
    k = 111.32
    cosl = math.cos(math.radians(clat))

    def polar(lat, lon):
        dy, dx = (lat - clat) * k, (lon - clon) * k * cosl
        return math.hypot(dx, dy), math.degrees(math.atan2(dx, dy)) % 360  # km, bearing

    rb, bb = polar(*v["b"])
    rc, bc = polar(*v["c"])
    sweep = (bb - bc) % 360  # going north first: bearing decreases from b round to c
    arc = []
    for i in range(1, 60):
        t = i / 60
        brg, r = math.radians(bb - t * sweep), rb + t * (rc - rb)
        arc.append((clon + r * math.sin(brg) / (k * cosl), clat + r * math.cos(brg) / k))
    ring = ([(v["a"][1], v["a"][0]), (v["b"][1], v["b"][0])] + arc
            + [(v[x][1], v[x][0]) for x in ("c", "d", "e", "f", "g")])
    poly = Polygon(ring)
    return poly if poly.is_valid else poly.buffer(0)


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


# ---------------------------------------------------------------------------
# Version 2: Australia's side of the line, and ports
# ---------------------------------------------------------------------------

AU_EEZ_FILE = config.BOUNDARIES / "au_eez.json"      # .json, so _read_shapes() ignores it
PORTS_FILE = config.BOUNDARIES / "ports.json"


def _clip_box():
    from shapely.geometry import box
    w, s, e, n = config.STUDY_BOX
    return box(w, s, e, n)


def download_au_eez(timeout: int = 300) -> str:
    """Fetch Australia's EEZ polygon from Marine Regions, clipped to the study box.

    Selected by name, then by ISO code as a fallback; what was found is logged.
    Returns a one-line status for the run log.
    """
    if AU_EEZ_FILE.exists():
        meta = json.loads(AU_EEZ_FILE.read_text()).get("meta", {})
        return f"cached: {meta.get('selected', '?')}"
    config.BOUNDARIES.mkdir(parents=True, exist_ok=True)
    base = {"service": "WFS", "version": "1.0.0", "request": "GetFeature",
            "typeName": "MarineRegions:eez", "outputFormat": "application/json"}
    tried = []
    for cql in (f"geoname='{config.AU_EEZ_NAME}'", "iso_ter1='AUS'"):
        try:
            r = requests.get(config.MARINE_REGIONS_WFS, params={**base, "cql_filter": cql},
                             timeout=timeout, headers={"User-Agent": config.USER_AGENT})
            r.raise_for_status()
            feats = r.json().get("features", [])
        except (requests.RequestException, ValueError) as exc:
            tried.append(f"{cql}: {exc}")
            continue
        keep = []
        for f in feats:
            p = f.get("properties", {})
            name = str(p.get("geoname", ""))
            pol = str(p.get("pol_type", "200NM"))
            if pol.upper() == "200NM" and "australia" in name.lower() and "joint" not in name.lower():
                keep.append((name, shape(f["geometry"])))
        tried.append(f"{cql}: {len(feats)} features, kept {[k[0] for k in keep]}")
        if keep:
            geom = unary_union([g for _, g in keep]).intersection(_clip_box())
            if geom.is_empty:
                continue
            geom = geom.simplify(0.001, preserve_topology=True)
            from shapely.geometry import mapping
            AU_EEZ_FILE.write_text(json.dumps({
                "meta": {"source": "Marine Regions EEZ (CC BY 4.0), Flanders Marine Institute",
                         "selected": [k[0] for k in keep], "query": cql},
                "geometry": mapping(geom)}))
            return f"downloaded: {[k[0] for k in keep]}"
    return "UNAVAILABLE (" + "; ".join(tried) + ")"


@lru_cache(maxsize=1)
def au_eez():
    """Australia's EEZ within the study box, or None if it could not be loaded."""
    if not AU_EEZ_FILE.exists():
        return None
    import shapely
    geom = shape(json.loads(AU_EEZ_FILE.read_text())["geometry"])
    shapely.prepare(geom)
    return geom


def in_au_eez(lon, lat):
    """Vectorised: True where the point lies in Australia's EEZ. None if unavailable."""
    import numpy as np
    import shapely
    geom = au_eez()
    if geom is None:
        return None
    return shapely.contains_xy(geom, np.asarray(lon, float), np.asarray(lat, float))


def in_mou_box_xy(lon, lat):
    """Vectorised MoU Box test. None if the box is not loaded."""
    import numpy as np
    import shapely
    box = layers()["mou_box"]
    if box is None:
        return None
    if box.geom_type in ("LineString", "MultiLineString"):
        from shapely.ops import polygonize
        polys = list(polygonize(box))
        if not polys:
            return None
        box = unary_union(polys)
    return shapely.contains_xy(box, np.asarray(lon, float), np.asarray(lat, float))


def download_ports(timeout: int = 120) -> str:
    if PORTS_FILE.exists():
        return f"cached: {len(ports())} ports"
    try:
        r = requests.get(config.NATURAL_EARTH_PORTS, timeout=timeout,
                         headers={"User-Agent": config.USER_AGENT})
        r.raise_for_status()
        w, s, e, n = config.STUDY_BOX
        out = []
        for f in r.json().get("features", []):
            lon, lat = f["geometry"]["coordinates"][:2]
            if w <= lon <= e and s <= lat <= n:
                out.append({"name": f["properties"].get("name"), "lat": lat, "lon": lon})
        config.BOUNDARIES.mkdir(parents=True, exist_ok=True)
        PORTS_FILE.write_text(json.dumps(out))
        ports.cache_clear()
        return f"downloaded: {len(out)} ports ({', '.join(p['name'] for p in out)})"
    except (requests.RequestException, ValueError, KeyError) as exc:
        return f"UNAVAILABLE ({exc})"


@lru_cache(maxsize=1)
def ports() -> list[dict]:
    return json.loads(PORTS_FILE.read_text()) if PORTS_FILE.exists() else []
