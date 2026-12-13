"""Place-name lookup for ground-truth events.

Border Force releases give places, not coordinates. This module turns a place
name into a point and records how much to trust it:

    named   coordinates from a cited gazetteer entry (within ~2 km)
    approx  coordinates from charts or knowledge, within roughly 15 km
    region  a centroid for a sea or area; too vague for validation

Validation only uses "named" and "approx" points (see config.PARAMS).
Unknown places can be resolved at runtime through OpenStreetMap Nominatim,
politely (1 request per second, cached to disk), and are marked "approx".
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
import requests

from . import config


@dataclass(frozen=True)
class Place:
    lat: float
    lon: float
    precision: str
    note: str = ""


# Coordinates are WGS84 decimal degrees.
PLACES: dict[str, Place] = {
    # Northern Territory, Arafura Sea
    "Cape Wessel": Place(-10.98, 136.75, "approx", "northern tip of the Wessel Islands"),
    "Wessel Islands": Place(-11.35, 136.45, "approx", "island chain centroid"),
    "Croker Island": Place(-11.133, 132.55, "named", "Croker Group, Wikipedia gazetteer table"),
    "Oxley Island": Place(-11.00, 132.826, "named", "Croker Group, Wikipedia gazetteer table"),
    "Gove": Place(-12.18, 136.78, "approx", "Gove Peninsula / Nhulunbuy"),
    "East Arnhem Land": Place(-12.18, 136.78, "region", "treated as Gove Peninsula"),
    "Port Essington": Place(-11.27, 132.15, "approx", "Cobourg Peninsula"),
    "Vashon Head": Place(-11.12, 131.98, "approx", "Cobourg Peninsula"),
    "Junction Bay": Place(-11.85, 133.92, "approx", "west of Maningrida"),
    "West Arnhem": Place(-11.80, 133.00, "region", "coastline centroid"),
    "Groote Eylandt": Place(-13.98, 136.60, "approx", "island centroid"),
    "Arafura Sea": Place(-10.00, 135.00, "region", "sea centroid"),
    # Torres Strait and Cape York
    "Prince of Wales Island": Place(-10.682, 142.189, "named", "Muralag, Queensland Place Names via Wikipedia"),
    "Thursday Island": Place(-10.58, 142.22, "approx", ""),
    "Mount Adolphus Island": Place(-10.63, 142.65, "approx", ""),
    "Little Adolphus Island": Place(-10.64, 142.62, "approx", "beside Mount Adolphus Island"),
    "Escape River": Place(-10.95, 142.64, "approx", "river mouth, Newcastle Bay"),
    "Trochus Island": Place(-10.922, 142.630, "named", "NGA GeoNames 10:55:19S 142:37:49E"),
    "Albany Island": Place(-10.73, 142.60, "approx", "off Somerset, Cape York"),
    "Uluf Island": Place(-10.80, 142.50, "region", "not found in gazetteers; Cape York tip used"),
    "Cape York": Place(-10.69, 142.53, "approx", "tip of the peninsula"),
    "Torres Strait": Place(-10.30, 142.20, "region", "strait centroid"),
    # Timor Sea, MoU Box, Kimberley
    "Scott Reef": Place(-14.05, 121.78, "approx", "inside the MoU Box"),
    "Cartier Island": Place(-12.53, 123.55, "approx", ""),
    "Ashmore Reef": Place(-12.25, 123.05, "approx", ""),
    "Rowley Shoals": Place(-17.35, 119.35, "approx", "three-reef group centroid"),
    "Cassini Island": Place(-13.95, 125.62, "approx", "Kimberley Marine Park"),
    "Augustus Island": Place(-15.33, 124.55, "approx", "Kimberley Marine Park"),
    "Sahul Banks": Place(-11.60, 125.50, "approx", "AU charts 312124/312125 cover 125-126E"),
}

CACHE_FILE = config.DATA / "geocode_cache.json"


def _load_cache() -> dict:
    if CACHE_FILE.exists():
        return json.loads(CACHE_FILE.read_text())
    return {}


def _save_cache(cache: dict) -> None:
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    CACHE_FILE.write_text(json.dumps(cache, indent=2, sort_keys=True))


def lookup(name: str, allow_network: bool = False) -> Place | None:
    """Return a Place for a gazetteer name, or None if unknown."""
    if not name:
        return None
    if name in PLACES:
        return PLACES[name]
    cache = _load_cache()
    if name in cache:
        c = cache[name]
        return Place(c["lat"], c["lon"], c["precision"], c.get("note", "nominatim"))
    if not allow_network:
        return None
    return _nominatim(name, cache)


def _nominatim(name: str, cache: dict) -> Place | None:
    """Resolve a name with OpenStreetMap Nominatim, restricted to Australia."""
    try:
        time.sleep(1.1)  # Nominatim usage policy: max 1 request per second
        r = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": name, "countrycodes": "au", "format": "json", "limit": 1},
            headers={"User-Agent": config.USER_AGENT},
            timeout=30,
        )
        r.raise_for_status()
        hits = r.json()
    except (requests.RequestException, ValueError):
        return None
    if not hits:
        return None
    place = Place(float(hits[0]["lat"]), float(hits[0]["lon"]), "approx", "nominatim")
    cache[name] = {"lat": place.lat, "lon": place.lon, "precision": place.precision, "note": place.note}
    _save_cache(cache)
    return place


def find_places(text: str) -> list[str]:
    """Return known place names mentioned in free text, longest first."""
    lowered = text.lower()
    hits = [p for p in PLACES if p.lower() in lowered]
    # Prefer specific names: drop a hit contained inside a longer hit.
    hits.sort(key=len, reverse=True)
    kept: list[str] = []
    for h in hits:
        if not any(h.lower() in k.lower() for k in kept):
            kept.append(h)
    return kept
