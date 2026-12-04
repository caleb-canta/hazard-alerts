"""Collect raw events from GDACS and USGS (bronze layer).

Follows Chapter 4: one requests.Session with retries and a clear
User-Agent, timeouts on every call, a pause between requests, and every
raw answer saved as JSON with a collection timestamp before cleaning.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from . import config

log = logging.getLogger(__name__)


def make_session() -> requests.Session:
    """Session with retries (429 and 5xx, honouring Retry-After) and our User-Agent."""
    retry = Retry(
        total=5,
        backoff_factor=1.5,                      # 0, 1.5, 3, 6, 12 s
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
        respect_retry_after_header=True,
    )
    s = requests.Session()
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.headers.update({"User-Agent": config.USER_AGENT, "Accept": "application/json"})
    return s


def save_raw(source: str, name: str, payload) -> None:
    """Write a raw answer to data/bronze/source=<source>/ingest_date=<day>/<name>.json."""
    now = datetime.now(timezone.utc)
    folder = config.BRONZE_DIR / f"source={source}" / f"ingest_date={now:%Y-%m-%d}"
    folder.mkdir(parents=True, exist_ok=True)
    record = {"collected_at": now.isoformat(), "source": source, "payload": payload}
    with open(folder / f"{name}.json", "w", encoding="utf-8") as f:
        json.dump(record, f)


def _get_json(session: requests.Session, url: str, params: dict | None = None):
    r = session.get(url, params=params, timeout=config.TIMEOUT)
    if r.status_code == 204 or not r.content.strip():   # GDACS: "no events"
        return None
    r.raise_for_status()
    return r.json()


# ---------------------------------------------------------------------------
# GDACS
# ---------------------------------------------------------------------------
def fetch_gdacs(session, start: datetime, end: datetime,
                event_types=("EQ", "FL", "DR", "TC", "VO"),
                save: bool = True) -> list[dict]:
    """All GDACS events of the given types between start and end (all
    alert levels), reading every page. Returns a list of GeoJSON features."""
    features: list[dict] = []
    seen = set()
    page = 1
    while True:
        params = {
            "eventlist": ";".join(event_types),
            "alertlevel": "Green;Orange;Red",
            "fromDate": start.strftime("%Y-%m-%d"),
            "toDate": end.strftime("%Y-%m-%d"),
            "pageSize": config.GDACS_PAGE_SIZE,
            "pageNumber": page,
        }
        data = _get_json(session, config.GDACS_SEARCH_URL, params)
        batch = (data or {}).get("features", []) or []
        if save and batch:
            save_raw("gdacs", f"{'-'.join(event_types)}_{start:%Y%m%d}_{end:%Y%m%d}_p{page}", data)
        keys = {(f["properties"].get("eventtype"), f["properties"].get("eventid"),
                 f["properties"].get("episodeid")) for f in batch}
        if not batch or keys <= seen:        # empty page, or the API repeats itself
            break
        seen |= keys
        features.extend(batch)
        log.info("GDACS %s page %d: %d events", ",".join(event_types), page, len(batch))
        if len(batch) < config.GDACS_PAGE_SIZE or page >= 200:
            break
        page += 1
        time.sleep(config.REQUEST_PAUSE_S)
    return features


def fetch_gdacs_details(session, details_url: str, save: bool = True):
    """The detail record of one GDACS event (holds exposed population)."""
    data = _get_json(session, details_url)
    if save and data is not None:
        props = data.get("properties", {})
        save_raw("gdacs_details", f"{props.get('eventtype')}_{props.get('eventid')}", data)
    return data


# ---------------------------------------------------------------------------
# USGS
# ---------------------------------------------------------------------------
def _in_box(feature) -> bool:
    lon, lat = (feature.get("geometry") or {}).get("coordinates", [None, None])[:2]
    b = config.AFRICA_BBOX
    return (lat is not None and lon is not None
            and b["minlatitude"] <= lat <= b["maxlatitude"]
            and b["minlongitude"] <= lon <= b["maxlongitude"])


def fetch_usgs_feed(session, start: datetime, end: datetime,
                    min_magnitude: float = config.USGS_MIN_MAG,
                    save: bool = True) -> list[dict]:
    """USGS earthquakes from the real-time GeoJSON summary feeds
    (https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson.php).

    The feeds cover the past hour/day/week/month, so we pick the shortest
    one that reaches back to `start`. Longer gaps (or the five-year history)
    use the USGS query service instead (fetch_usgs_query)."""
    gap_days = (end - start).total_seconds() / 86400
    period = next((p for p, d in (("day", 1), ("week", 7), ("month", 30)) if gap_days <= d), None)
    if period is None:
        return fetch_usgs_query(session, start, end, min_magnitude, save)
    url = f"{config.USGS_FEED_BASE}/all_{period}.geojson"
    data = _get_json(session, url) or {}
    if save and data:
        save_raw("usgs", f"feed_all_{period}_{end:%Y%m%dT%H%M}", data)
    start_ms = start.timestamp() * 1000
    features = [f for f in data.get("features", [])
                if _in_box(f)
                and (f["properties"].get("mag") or 0) >= min_magnitude
                and (f["properties"].get("time") or 0) >= start_ms]
    log.info("USGS feed all_%s: %d earthquakes in the Africa box", period, len(features))
    return features


def fetch_usgs(session, start: datetime, end: datetime,
               min_magnitude: float = config.USGS_MIN_MAG,
               save: bool = True) -> list[dict]:
    """Default USGS route used by each run: the GeoJSON feeds."""
    return fetch_usgs_feed(session, start, end, min_magnitude, save)


def fetch_usgs_query(session, start: datetime, end: datetime,
                     min_magnitude: float = config.USGS_MIN_MAG,
                     save: bool = True) -> list[dict]:
    """USGS earthquakes in a box around Africa (FDSN event service, GeoJSON),
    for periods longer than the feeds (backfill). The exact Africa /
    1,500 km selection is done afterwards, by us."""
    params = {
        "format": "geojson",
        "eventtype": "earthquake",
        "starttime": start.strftime("%Y-%m-%dT%H:%M:%S"),
        "endtime": end.strftime("%Y-%m-%dT%H:%M:%S"),
        "minmagnitude": min_magnitude,
        "orderby": "time",
        "limit": 20000,
        **config.AFRICA_BBOX,
    }
    data = _get_json(session, config.USGS_QUERY_URL, params)
    features = (data or {}).get("features", []) or []
    if save and data is not None:
        save_raw("usgs", f"eq_{start:%Y%m%dT%H%M}_{end:%Y%m%dT%H%M}", data)
    log.info("USGS: %d earthquakes", len(features))
    return features
