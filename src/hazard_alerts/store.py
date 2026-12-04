"""Keep one row per event, always its latest version (gold layer).

Events are updated many times and their alert level can change. upsert()
merges a new download into the saved table, records when an alert level
changed, and logs each change in outputs/alert_changes.csv.
"""

from __future__ import annotations

import json
import logging

import numpy as np
import pandas as pd

from . import config
from .clean import COLUMNS

log = logging.getLogger(__name__)

# Fields whose change counts as an update of the event
TRACKED = ["alert_level", "magnitude", "severity_text", "countries", "iso3",
           "latitude", "longitude", "depth_km", "start_time", "end_time",
           "is_current", "population_exposed", "episode_id", "source_updated"]
# Fields refreshed from every new download
FROM_FEED = [c for c in COLUMNS if c not in (
    "first_seen", "last_seen", "n_updates", "previous_alert", "alert_changed_at",
    "duplicate_of", "notified_level", "notified_at")]


def _norm(v):
    """Comparable form of a value (so 4.5 == '4.5' and NaN == None)."""
    if v is None:
        return None
    if isinstance(v, float) and np.isnan(v):
        return None
    if isinstance(v, str):
        v = v.strip()
        if v == "" or v.lower() == "nan":
            return None
        try:
            return round(float(v), 4)
        except ValueError:
            return v.lower()
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    if isinstance(v, (int, float, np.integer, np.floating)):
        return round(float(v), 4)
    return str(v)


def _empty() -> pd.DataFrame:
    return pd.DataFrame(columns=COLUMNS)


# ---------------------------------------------------------------------------
# Reading and writing
# ---------------------------------------------------------------------------
def load_events(path=None) -> pd.DataFrame:
    path = path or config.EVENTS_CSV
    if not path.exists():
        return _empty()
    df = pd.read_csv(path, dtype={"event_id": str, "episode_id": str})
    for c in COLUMNS:
        if c not in df:
            df[c] = None
    return df[COLUMNS]


def save_events(df: pd.DataFrame) -> None:
    """Save as CSV (always), Parquet (if pyarrow is installed) and GeoJSON."""
    config.ensure_dirs()
    df = df[COLUMNS].sort_values("start_time", ascending=False, na_position="last")
    df.to_csv(config.EVENTS_CSV, index=False)
    try:
        df.astype({"event_id": str}).to_parquet(config.EVENTS_PARQUET, index=False)
    except (ImportError, ValueError) as e:      # pyarrow missing
        log.warning("Parquet not written (%s). Install pyarrow.", e)
    save_geojson(df, config.EVENTS_GEOJSON)


def save_geojson(df: pd.DataFrame, path) -> None:
    """GeoJSON FeatureCollection. Note the order: [longitude, latitude]."""
    feats = []
    for rec in df.to_dict("records"):
        props = {k: (None if _norm(v) is None else v) for k, v in rec.items()
                 if k not in ("latitude", "longitude")}
        props = {k: (v.item() if hasattr(v, "item") else v) for k, v in props.items()}
        feats.append({
            "type": "Feature",
            "id": rec["event_uid"],
            "geometry": {"type": "Point",
                         "coordinates": [float(rec["longitude"]), float(rec["latitude"])]},
            "properties": props,
        })
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f, default=str)


def append_changes(changes: pd.DataFrame) -> None:
    if changes.empty:
        return
    header = not config.CHANGES_CSV.exists()
    changes.to_csv(config.CHANGES_CSV, mode="a", header=header, index=False)


def load_state() -> dict:
    if config.STATE_FILE.exists():
        return json.loads(config.STATE_FILE.read_text())
    return {}


def save_state(state: dict) -> None:
    config.ensure_dirs()
    config.STATE_FILE.write_text(json.dumps(state, indent=2))


# ---------------------------------------------------------------------------
# Merge
# ---------------------------------------------------------------------------
def upsert(existing: pd.DataFrame, incoming: pd.DataFrame, now: str):
    """Merge a new download into the saved table.

    Returns (table, changes, status) where status maps event_uid to
    'new', 'alert_changed', 'updated' or 'unchanged'.
    """
    table = {r["event_uid"]: r for r in existing.to_dict("records")}
    status: dict[str, str] = {}
    changes = []

    for new in incoming.to_dict("records"):
        uid = new["event_uid"]
        old = table.get(uid)

        if old is None:                                   # first time we see it
            row = {c: new.get(c) for c in COLUMNS}
            row.update(first_seen=now, last_seen=now, n_updates=0,
                       previous_alert=None, alert_changed_at=None)
            table[uid] = row
            status[uid] = "new"
            continue

        row = dict(old)
        row["last_seen"] = now
        changed = False
        for c in FROM_FEED:
            nv = new.get(c)
            if _norm(nv) is None and _norm(old.get(c)) is not None:
                continue                      # never erase a value we already have
            if c in TRACKED and _norm(nv) != _norm(old.get(c)):
                changed = True
            row[c] = nv

        old_alert, new_alert = _norm(old.get("alert_level")), _norm(new.get("alert_level"))
        if new_alert is not None and new_alert != old_alert:
            row["previous_alert"] = old.get("alert_level")
            row["alert_changed_at"] = now
            status[uid] = "alert_changed"
            changes.append({"event_uid": uid, "event_type": new.get("event_type"),
                            "name": new.get("name"), "old_alert": old.get("alert_level"),
                            "new_alert": new.get("alert_level"), "changed_at": now,
                            "source_updated": new.get("source_updated")})
        else:
            status[uid] = "updated" if changed else "unchanged"
        if changed or status[uid] == "alert_changed":
            row["n_updates"] = int(_norm(old.get("n_updates")) or 0) + 1
        table[uid] = row

    out = pd.DataFrame(list(table.values()), columns=COLUMNS) if table else _empty()
    return out, pd.DataFrame(changes), status
