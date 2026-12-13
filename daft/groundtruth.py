"""Ground truth: publicly announced foreign fishing apprehensions.

Two parts:

1. load()  - the curated apprehension list (data/groundtruth/*.csv), geocoded.
2. scrape() - a scraper for AFMA and Border Force media releases that writes
   *candidates* to data/groundtruth/scraped_candidates.csv for human review.

Scraped rows are never merged automatically. Releases are inconsistent (one
event can appear in an ABF interception release and again in an AFMA court
release with a different date), so a person checks each candidate, removes
duplicates, and copies confirmed rows into apprehensions_reviewed.csv.

Important limitation: this is the *announced* subset of apprehensions, not
all of them. For example, the ABF reported 23 interceptions off northern
Queensland and the Torres Strait by 21 May 2026, while the releases found for
that period describe 11 vessels. Treat ground truth as a sample.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime

import pandas as pd
import requests
from bs4 import BeautifulSoup

from . import config, gazetteer

SEED_FILE = config.GROUNDTRUTH / "apprehensions_seed.csv"
REVIEWED_FILE = config.GROUNDTRUTH / "apprehensions_reviewed.csv"
CANDIDATES_FILE = config.GROUNDTRUTH / "scraped_candidates.csv"
EXTRA_URLS_FILE = config.GROUNDTRUTH / "urls_to_check.txt"

AFMA_LIST_URL = "https://www.afma.gov.au/news?page={page}"
AFMA_BASE = "https://www.afma.gov.au"

# The ABF newsroom has no public listing page or feed, so Border Force
# releases cannot be discovered automatically. AFMA's listing (scraped below)
# carries most joint ABF/AFMA releases. Paste any other ABF release URLs into
# data/groundtruth/urls_to_check.txt, one per line, and the scraper parses them.
ABF_SEED_URLS: list[str] = []

ENFORCEMENT_KEYWORDS = (
    "foreign fish", "illegal fish", "illegally fish", "fishers", "apprehend",
    "intercept", "seize", "foreign vessel", "ffv",
)

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"], start=1)}
WORD_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                "seven": 7, "eight": 8, "nine": 9, "ten": 10}
OPERATIONS = ("LUNAR", "BROADSTAFF", "RESOLUTE", "PRISTIS")

DATE_RE = re.compile(
    r"\b(\d{1,2})\s+(January|February|March|April|May|June|July|August|September|"
    r"October|November|December)(?:\s+(\d{4}))?\b",
    re.IGNORECASE,
)
SLASH_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
VESSEL_RE = re.compile(
    r"\b(one|two|three|four|five|six|seven|eight|nine|ten|\d+|a|an)\s+"
    r"(?:suspected\s+)?(?:illegal\s+)?(?:indonesian\s+)?(?:foreign\s+)?(?:fishing\s+)?vessels?\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Loading the curated list
# ---------------------------------------------------------------------------


def load(allow_network: bool = False) -> pd.DataFrame:
    """Curated apprehensions with coordinates, precision and region."""
    frames = [pd.read_csv(SEED_FILE)]
    if REVIEWED_FILE.exists():
        frames.append(pd.read_csv(REVIEWED_FILE))
    df = pd.concat(frames, ignore_index=True).drop_duplicates("event_id", keep="last")
    df["apprehension_date"] = pd.to_datetime(df["apprehension_date"])
    lats, lons, precs = [], [], []
    for name in df["gazetteer_place"].fillna(""):
        p = gazetteer.lookup(name, allow_network=allow_network)
        lats.append(p.lat if p else None)
        lons.append(p.lon if p else None)
        precs.append(p.precision if p else "unknown")
    df["lat"], df["lon"], df["loc_precision"] = lats, lons, precs
    df["region"] = [
        config.region_for(lo, la) if pd.notna(lo) and pd.notna(la) else None
        for lo, la in zip(df["lon"], df["lat"])
    ]
    df["vessels"] = pd.to_numeric(df["vessels"], errors="coerce").fillna(1).astype(int)
    return df.sort_values("apprehension_date").reset_index(drop=True)


def monthly_counts(gt: pd.DataFrame) -> pd.DataFrame:
    """Announced apprehensions (vessels) per month and region."""
    g = gt.assign(month=gt["apprehension_date"].dt.to_period("M").dt.to_timestamp())
    return (g.groupby(["month", "region"], dropna=False)["vessels"].sum()
             .rename("vessels").reset_index())


# ---------------------------------------------------------------------------
# Scraping candidates
# ---------------------------------------------------------------------------


@dataclass
class Candidate:
    source_url: str
    title: str
    published: str
    event_dates: str
    places: str
    vessels_mentioned: str
    operation: str
    status: str = "needs_review"


def _get(url: str, session: requests.Session) -> str | None:
    try:
        r = session.get(url, timeout=45, headers={"User-Agent": config.USER_AGENT})
        r.raise_for_status()
        return r.text
    except requests.RequestException:
        return None


def _main_text(html: str) -> tuple[str, str]:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer", "form"]):
        tag.decompose()
    title = ""
    h1 = soup.find("h1")
    if h1:
        title = h1.get_text(" ", strip=True)
    elif soup.title:
        title = soup.title.get_text(" ", strip=True)
    main = soup.find("main") or soup.find("article") or soup.body or soup
    text = re.sub(r"\s+", " ", main.get_text(" ", strip=True))
    return title, text


def parse_release(html: str, url: str) -> Candidate:
    """Pull dates, places, vessel counts and operation names out of a release."""
    title, text = _main_text(html)
    published = ""
    m = SLASH_DATE_RE.search(text)
    if m:
        d, mo, y = (int(x) for x in m.groups())
        try:
            published = date(y, mo, d).isoformat()
        except ValueError:
            published = ""
    pub_year = int(published[:4]) if published else datetime.now().year
    dates = []
    for d, mon, y in DATE_RE.findall(text):
        try:
            dates.append(date(int(y) if y else pub_year, MONTHS[mon.lower()], int(d)).isoformat())
        except ValueError:
            continue
    places = gazetteer.find_places(text)
    vessels = []
    for word in VESSEL_RE.findall(text):
        w = word.lower()
        vessels.append(str(WORD_NUMBERS.get(w, 1 if w in ("a", "an") else w)))
    ops = [op for op in OPERATIONS if re.search(rf"\b{op}\b", text, re.IGNORECASE)]
    return Candidate(
        source_url=url,
        title=title,
        published=published,
        event_dates=";".join(sorted(set(dates))),
        places=";".join(places),
        vessels_mentioned=";".join(vessels[:6]),
        operation=";".join(ops),
    )


def _afma_listing_links(html: str) -> list[tuple[str, str]]:
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for a in soup.find_all("a", href=True):
        href, text = a["href"].split("#")[0], a.get_text(" ", strip=True)
        if href.startswith(AFMA_BASE):
            href = href[len(AFMA_BASE):]
        if href.startswith("/news/") and "?" not in href and text:
            out.append((AFMA_BASE + href, text))
    return out


def _is_enforcement(title: str) -> bool:
    t = title.lower()
    return any(k in t for k in ENFORCEMENT_KEYWORDS)


def scrape(max_afma_pages: int = 5, session: requests.Session | None = None) -> pd.DataFrame:
    """Collect candidate releases and write them for review. Returns new rows."""
    session = session or requests.Session()
    known = set()
    for f in (SEED_FILE, REVIEWED_FILE, CANDIDATES_FILE):
        if f.exists():
            known |= set(pd.read_csv(f)["source_url"].dropna())

    urls: list[str] = []
    for page in range(max_afma_pages):
        html = _get(AFMA_LIST_URL.format(page=page), session)
        if not html:
            break
        for url, title in _afma_listing_links(html):
            if _is_enforcement(title):
                urls.append(url)
    urls += ABF_SEED_URLS
    if EXTRA_URLS_FILE.exists():
        urls += [u.strip() for u in EXTRA_URLS_FILE.read_text().splitlines()
                 if u.strip() and not u.startswith("#")]

    rows = []
    for url in dict.fromkeys(urls):  # keeps order, drops repeats
        if url in known:
            continue
        html = _get(url, session)
        if html:
            rows.append(parse_release(html, url).__dict__)

    new = pd.DataFrame(rows)
    if not new.empty:
        if CANDIDATES_FILE.exists():
            new = pd.concat([pd.read_csv(CANDIDATES_FILE), new], ignore_index=True)
        new.drop_duplicates("source_url").to_csv(CANDIDATES_FILE, index=False)
    return pd.DataFrame(rows)
