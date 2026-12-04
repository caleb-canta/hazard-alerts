"""Turn raw GDACS and USGS features into one tidy table (silver layer).

Every event becomes one row with the same columns, whatever its source.
"""

from __future__ import annotations

from datetime import datetime, timezone

import numpy as np
import pandas as pd

from . import config, geo

# Final column order of the events table
COLUMNS = [
    "event_uid", "source", "event_id", "episode_id", "event_type", "name",
    "alert_level", "magnitude", "severity_text", "countries", "iso3",
    "latitude", "longitude", "depth_km", "distance_km", "in_africa",
    "start_time", "end_time", "is_current", "population_exposed", "url",
    "details_url", "source_updated",
    # bookkeeping added by store.py / main.py
    "first_seen", "last_seen", "n_updates", "previous_alert", "alert_changed_at",
    "duplicate_of", "notified_level", "notified_at",
]


def _utc(value) -> str | None:
    """Any date (text, epoch ms) -> ISO 8601 text in UTC, or None."""
    if value is None or value == "" or (isinstance(value, float) and np.isnan(value)):
        return None
    if isinstance(value, (int, float)):                 # USGS: epoch milliseconds
        ts = pd.Timestamp(value, unit="ms", tz="UTC")
    else:
        ts = pd.Timestamp(value)
        ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
    return ts.isoformat()


def _num(value):
    try:
        v = float(value)
        return None if np.isnan(v) else v
    except (TypeError, ValueError):
        return None


def _point(geometry) -> tuple[float | None, float | None]:
    """(lat, lon) from a GeoJSON geometry. GeoJSON order is [lon, lat]."""
    if not geometry:
        return None, None
    coords = geometry.get("coordinates")
    gtype = geometry.get("type")
    if gtype == "Point" and coords:
        lon, lat = coords[0], coords[1]            # <-- the swap happens here, once
        return float(lat), float(lon)
    # Polygon / MultiPolygon: use the mean of the vertices as the centre
    flat = np.array(_flatten(coords), dtype=float)
    if flat.size == 0:
        return None, None
    return float(flat[:, 1].mean()), float(flat[:, 0].mean())


def _flatten(c):
    if isinstance(c, (list, tuple)) and c and isinstance(c[0], (int, float)):
        return [c[:2]]
    out = []
    for item in c or []:
        out.extend(_flatten(item))
    return out


# ---------------------------------------------------------------------------
# GDACS
# ---------------------------------------------------------------------------
def normalise_gdacs(features: list[dict]) -> pd.DataFrame:
    rows = []
    for f in features:
        p = f.get("properties", {}) or {}
        etype = p.get("eventtype")
        if etype not in config.GDACS_EVENT_TYPES:
            continue
        lat, lon = _point(f.get("geometry"))
        sev = p.get("severitydata") or {}
        affected = p.get("affectedcountries") or []
        countries = "; ".join(sorted({a.get("countryname", "") for a in affected
                                      if a.get("countryname")})) or p.get("country") or None
        iso3 = ";".join(sorted({a.get("iso3", "") for a in affected
                                if a.get("iso3")})) or p.get("iso3") or None
        urls = p.get("url") or {}
        if isinstance(urls, str):
            urls = {"report": urls}
        is_current = str(p.get("iscurrent", "")).lower() == "true"
        start, end = _utc(p.get("fromdate")), _utc(p.get("todate"))
        if etype == "EQ" or is_current or end == start:
            end = None          # an earthquake has no end; an ongoing event has not ended
        rows.append({
            "event_uid": f"GDACS:{etype}:{p.get('eventid')}",
            "source": "GDACS",
            "event_id": str(p.get("eventid")),
            "episode_id": str(p.get("episodeid")) if p.get("episodeid") is not None else None,
            "event_type": config.GDACS_EVENT_TYPES[etype],
            "name": p.get("name") or p.get("eventname") or p.get("description"),
            "alert_level": (p.get("alertlevel") or "").lower() or None,
            "magnitude": _num(sev.get("severity")) if etype == "EQ" else None,
            "severity_text": (sev.get("severitytext") or "").strip() or None,
            "countries": countries,
            "iso3": iso3,
            "latitude": lat,
            "longitude": lon,
            "depth_km": None,
            "start_time": start,
            "end_time": end,
            "is_current": is_current,
            "population_exposed": None,         # filled from the details page
            "url": urls.get("report"),
            "details_url": urls.get("details"),
            "source_updated": _utc(p.get("datemodified")),
        })
    return pd.DataFrame(rows)


def extract_population(details) -> float | None:
    """Exposed population from a GDACS details record, if given.

    Earthquakes: properties.earthquakedetails.shakepop (people in the
    shaking area), else rapidpop. Other hazards: the largest number found
    under a key containing 'pop' (for example 'population')."""
    if not isinstance(details, dict):
        return None
    props = details.get("properties", details)
    eq = props.get("earthquakedetails") or {}
    for key in ("shakepop", "rapidpop"):
        v = _num(eq.get(key))
        if v is not None:
            return v
    found = []

    def walk(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                kl = str(k).lower()
                if "pop" in kl and "popup" not in kl and "description" not in kl:
                    n = _num(v)
                    if n is not None:
                        found.append(n)
                walk(v)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(props)
    return max(found) if found else None


# ---------------------------------------------------------------------------
# USGS
# ---------------------------------------------------------------------------
def _country_from_place(place) -> str | None:
    """'12 km SW of Goma, Democratic Republic of the Congo' -> the part after
    the last comma. Without a comma, the whole text (e.g. 'Lake Tanganyika')."""
    if not isinstance(place, str) or not place.strip():
        return None
    return place.rsplit(",", 1)[-1].strip()


def normalise_usgs(features: list[dict]) -> pd.DataFrame:
    rows = []
    for f in features:
        p = f.get("properties", {}) or {}
        if p.get("type") not in (None, "earthquake"):
            continue
        coords = (f.get("geometry") or {}).get("coordinates") or [None, None, None]
        lon, lat = coords[0], coords[1]                 # GeoJSON: [lon, lat, depth]
        depth = coords[2] if len(coords) > 2 else None
        rows.append({
            "event_uid": f"USGS:{f.get('id')}",
            "source": "USGS",
            "event_id": str(f.get("id")),
            "episode_id": None,
            "event_type": "Earthquake",
            "name": p.get("title") or p.get("place"),
            "alert_level": (p.get("alert") or "").lower() or None,   # PAGER level
            "magnitude": _num(p.get("mag")),
            "severity_text": f"M {p.get('mag')} ({p.get('magType')})" if p.get("mag") is not None else None,
            "countries": _country_from_place(p.get("place")),
            "iso3": None,
            "latitude": _num(lat),
            "longitude": _num(lon),
            "depth_km": _num(depth),
            "start_time": _utc(p.get("time")),
            "end_time": None,
            "is_current": False,
            "population_exposed": None,         # USGS feed gives no exposure figure
            "url": p.get("url"),
            "details_url": p.get("detail"),
            "source_updated": _utc(p.get("updated")),
        })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Geography and selection
# ---------------------------------------------------------------------------
def add_geography(df: pd.DataFrame) -> pd.DataFrame:
    """Add distance_km and in_africa; drop rows with impossible coordinates."""
    if df.empty:
        return df.assign(distance_km=pd.Series(dtype=float), in_africa=pd.Series(dtype=bool))
    df = df.copy()
    ok = [geo.valid_coordinates(a, b) for a, b in zip(df["latitude"], df["longitude"])]
    df = df[ok].copy()
    df["distance_km"] = geo.distance_to_kigali(df["latitude"].astype(float),
                                               df["longitude"].astype(float)).round(1)
    df["in_africa"] = [geo.is_in_africa(a, b, c, i) for a, b, c, i in
                       zip(df["latitude"], df["longitude"], df["countries"], df["iso3"])]
    return df


def select_region(df: pd.DataFrame) -> pd.DataFrame:
    """Keep events in Africa OR within RADIUS_KM of Kigali."""
    if df.empty:
        return df
    keep = df["in_africa"].astype(bool) | (df["distance_km"] <= config.RADIUS_KM)
    return df[keep].copy()


def latest_versions(df: pd.DataFrame) -> pd.DataFrame:
    """If one event comes several times in one download, keep its newest version."""
    if df.empty:
        return df
    return (df.sort_values(["source_updated", "episode_id"], na_position="first")
              .drop_duplicates("event_uid", keep="last")
              .reset_index(drop=True))


def link_duplicates(df: pd.DataFrame, max_seconds: float = 120,
                    max_km: float = 100) -> pd.DataFrame:
    """Mark GDACS earthquakes that are the same quake as a USGS one
    (within 2 minutes and 100 km). They stay in the file, but the map and
    the emails show the event once."""
    df = df.copy()
    if "duplicate_of" not in df:
        df["duplicate_of"] = None
    gd = df[(df["source"] == "GDACS") & (df["event_type"] == "Earthquake")]
    us = df[df["source"] == "USGS"]
    if gd.empty or us.empty:
        return df
    us_t = pd.to_datetime(us["start_time"], utc=True, format="ISO8601")
    for idx, row in gd.iterrows():
        t = pd.to_datetime(row["start_time"], utc=True, format="ISO8601")
        close_t = (us_t - t).abs().dt.total_seconds() <= max_seconds
        if not close_t.any():
            continue
        cand = us[close_t.values]
        d = geo.haversine_km(row["latitude"], row["longitude"],
                             cand["latitude"].astype(float), cand["longitude"].astype(float))
        d = np.asarray(d)
        if (d <= max_km).any():
            df.at[idx, "duplicate_of"] = cand.iloc[int(d.argmin())]["event_uid"]
    return df


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)
