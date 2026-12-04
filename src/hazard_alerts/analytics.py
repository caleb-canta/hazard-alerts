"""Helpers for the analysis notebooks: load the saved tables, download a
five-year history once, and compute the summaries shown in the slides."""

from __future__ import annotations

import logging
import time
from datetime import timedelta

import numpy as np
import pandas as pd

from . import clean, collect, config, store

log = logging.getLogger(__name__)


def _dates(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for c in ("start_time", "end_time", "first_seen", "last_seen", "source_updated",
              "alert_changed_at", "notified_at"):
        if c in df:
            df[c] = pd.to_datetime(df[c], utc=True, format="ISO8601", errors="coerce")
    return df


def load_events() -> pd.DataFrame:
    """The table kept up to date by the script (outputs/events.*)."""
    if config.EVENTS_PARQUET.exists():
        try:
            return _dates(pd.read_parquet(config.EVENTS_PARQUET))
        except ImportError:
            pass
    return _dates(store.load_events())


def load_history() -> pd.DataFrame:
    if config.HISTORY_PARQUET.exists():
        try:
            return _dates(pd.read_parquet(config.HISTORY_PARQUET))
        except ImportError:
            pass
    if config.HISTORY_CSV.exists():
        return _dates(pd.read_csv(config.HISTORY_CSV, dtype={"event_id": str, "episode_id": str}))
    raise FileNotFoundError("No history yet. Run:  python -m hazard_alerts --backfill 5")


def backfill_history(years: int = 5, usgs_min_mag: float = 4.0) -> pd.DataFrame:
    """Download `years` of GDACS events (all types) and USGS earthquakes
    (M >= usgs_min_mag), keep the region, save outputs/history.csv/.parquet.

    Run once: it makes a few hundred polite requests (about 10 minutes)."""
    config.ensure_dirs()
    end = clean.now_utc()
    start = end - timedelta(days=365 * years)
    session = collect.make_session()
    gd, us = [], []
    t = start
    while t < end:                       # GDACS: three months at a time
        t2 = min(t + timedelta(days=91), end)
        try:
            gd += collect.fetch_gdacs(session, t, t2, save=False)
        except Exception as e:
            log.error("GDACS %s–%s failed: %s", t.date(), t2.date(), e)
        t = t2
        time.sleep(config.REQUEST_PAUSE_S)
    t = start
    while t < end:                       # USGS: one year at a time
        t2 = min(t + timedelta(days=365), end)
        try:
            us += collect.fetch_usgs_query(session, t, t2, min_magnitude=usgs_min_mag, save=False)
        except Exception as e:
            log.error("USGS %s–%s failed: %s", t.date(), t2.date(), e)
        t = t2
        time.sleep(config.REQUEST_PAUSE_S)

    df = pd.concat([clean.normalise_gdacs(gd), clean.normalise_usgs(us)], ignore_index=True)
    df = clean.latest_versions(clean.select_region(clean.add_geography(df)))
    df = clean.link_duplicates(df)
    df.to_csv(config.HISTORY_CSV, index=False)
    try:
        df.to_parquet(config.HISTORY_PARQUET, index=False)
    except ImportError:
        pass
    log.info("History saved: %d events (%s to %s)", len(df), start.date(), end.date())
    return df


def unique_events(df: pd.DataFrame) -> pd.DataFrame:
    """Drop GDACS copies of USGS earthquakes, so each event counts once."""
    if "duplicate_of" not in df:
        return df
    d = df["duplicate_of"].astype(str)
    return df[df["duplicate_of"].isna() | d.isin(["", "nan", "None"])]


def monthly_counts(df: pd.DataFrame, by: str = "event_type") -> pd.DataFrame:
    """Events per month (rows) and type (columns), months with no event = 0."""
    d = unique_events(df).dropna(subset=["start_time"]).copy()
    d["month"] = d["start_time"].dt.tz_localize(None).dt.to_period("M")
    tab = d.pivot_table(index="month", columns=by, values="event_uid",
                        aggfunc="count", fill_value=0)
    full = pd.period_range(tab.index.min(), tab.index.max(), freq="M") if len(tab) else tab.index
    return tab.reindex(full, fill_value=0)


def b_value(mags, mc: float, dm: float = 0.1) -> tuple[float, float, int]:
    """Gutenberg-Richter b-value by maximum likelihood (Aki 1965, Utsu 1966):

        b = log10(e) / ( mean(M) - (Mc - dm/2) ),   std error ~ b / sqrt(n)

    using only magnitudes M >= Mc (the completeness magnitude)."""
    m = np.asarray(pd.Series(mags).dropna(), dtype=float)
    m = m[m >= mc]
    n = len(m)
    if n < 10:
        return np.nan, np.nan, n
    b = np.log10(np.e) / (m.mean() - (mc - dm / 2))
    return float(b), float(b / np.sqrt(n)), n
