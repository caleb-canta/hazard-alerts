"""One run of the pipeline: collect -> clean -> select -> store -> alert.

    python -m hazard_alerts              # normal run (the scheduler calls this)
    python -m hazard_alerts --dry-run    # everything, but save the email instead of sending
    python -m hazard_alerts --backfill 5 # one-off: 5 years of history for the notebooks
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import timedelta

import pandas as pd

from . import clean, collect, config, mapping, notify, store

log = logging.getLogger("hazard_alerts")


def setup_logging(verbose: bool = False) -> None:
    config.ensure_dirs()
    fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, format=fmt,
                        handlers=[logging.StreamHandler(sys.stdout),
                                  logging.FileHandler(config.LOG_DIR / "hazard_alerts.log")])


def _blank(v) -> bool:
    return v is None or (isinstance(v, float) and pd.isna(v)) or str(v).strip() in ("", "nan", "None")


# ---------------------------------------------------------------------------
# Alert rules
# ---------------------------------------------------------------------------
def select_alerts(df: pd.DataFrame) -> pd.DataFrame:
    """Events that need an email now and have not been emailed at this level:

    * orange or red alert (in Africa or within 1,500 km), or an alert that
      was raised to orange/red since the last email;
    * earthquake of magnitude >= 4.5 within 1,500 km of Kigali.
    GDACS copies of USGS earthquakes are skipped (the USGS row is used).
    """
    if df.empty:
        return df
    not_dup = df["duplicate_of"].apply(_blank)
    level = df["alert_level"].astype(str).str.lower()
    notified = df["notified_level"].astype(str).str.lower()
    serious = level.isin(config.SERIOUS_LEVELS) & (level != notified)
    quake = ((df["event_type"] == "Earthquake")
             & (pd.to_numeric(df["magnitude"], errors="coerce") >= config.QUAKE_ALERT_MAG)
             & (pd.to_numeric(df["distance_km"], errors="coerce") <= config.RADIUS_KM)
             & df["notified_at"].apply(_blank))
    return df[not_dup & (serious | quake)].copy()


def mark_notified(df: pd.DataFrame, uids, now: str) -> pd.DataFrame:
    df = df.copy()
    sel = df["event_uid"].isin(uids)
    df.loc[sel, "notified_level"] = df.loc[sel, "alert_level"].fillna("none")
    df.loc[sel, "notified_at"] = now
    return df


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------
def collect_all(now, state, since_days=None, payloads=None):
    """Download (or take given test payloads) and return tidy rows in the region."""
    if payloads is not None:
        gd, us = payloads.get("gdacs", []), payloads.get("usgs", [])
    else:
        if since_days is not None:
            start = now - timedelta(days=since_days)
        elif state.get("last_run"):
            start = pd.Timestamp(state["last_run"]).to_pydatetime() - timedelta(hours=config.OVERLAP_HOURS)
        else:
            start = now - timedelta(days=config.FIRST_RUN_LOOKBACK_DAYS)
        long_start = min(start, now - timedelta(days=config.LONG_EVENT_LOOKBACK_DAYS))
        log.info("Collecting events since %s (long-lasting hazards since %s)",
                 start.date(), long_start.date())
        session = collect.make_session()
        gd, us = [], []
        try:
            gd = collect.fetch_gdacs(session, start, now, ("EQ",))
            gd += collect.fetch_gdacs(session, long_start, now, ("FL", "DR", "TC", "VO"))
        except Exception as e:                 # one source down must not stop the other
            log.error("GDACS failed: %s", e)
        try:
            us = collect.fetch_usgs(session, start, now)
        except Exception as e:
            log.error("USGS failed: %s", e)
        if not gd and not us:
            raise RuntimeError("No source answered; nothing collected.")
    df = pd.concat([clean.normalise_gdacs(gd), clean.normalise_usgs(us)], ignore_index=True)
    df = clean.select_region(clean.add_geography(df))
    df = clean.latest_versions(df)
    log.info("%d events in Africa or within %d km of Kigali", len(df), config.RADIUS_KM)
    return df


def enrich_population(table: pd.DataFrame, status: dict, offline: bool) -> pd.DataFrame:
    """Read the GDACS details page of new/changed events to get exposed population."""
    if offline:
        return table
    todo = table[(table["source"] == "GDACS")
                 & table["event_uid"].map(lambda u: status.get(u) in ("new", "updated", "alert_changed"))
                 & table["population_exposed"].apply(_blank)
                 & table["details_url"].notna()]
    # most important first, then closest
    todo = todo.assign(_rank=todo["alert_level"].map({"red": 0, "orange": 1}).fillna(2))
    todo = todo.sort_values(["_rank", "distance_km"]).head(config.MAX_DETAIL_REQUESTS)
    if todo.empty:
        return table
    import time
    session = collect.make_session()
    table = table.copy()
    for idx, url in todo["details_url"].items():
        try:
            pop = clean.extract_population(collect.fetch_gdacs_details(session, url))
            table.at[idx, "population_exposed"] = pop
        except Exception as e:
            log.warning("Details failed for %s: %s", url, e)
        time.sleep(config.REQUEST_PAUSE_S)
    log.info("Exposed population looked up for %d events", len(todo))
    return table


def run(dry_run: bool = False, force_summary: bool = False, since_days=None,
        payloads=None, now=None) -> dict:
    config.ensure_dirs()
    now_dt = (now or clean.now_utc())
    now = now_dt.isoformat()
    state = store.load_state()
    first_run = not state.get("last_run")

    incoming = collect_all(now_dt, state, since_days, payloads)
    table, changes, status = store.upsert(store.load_events(), incoming, now)
    table = enrich_population(table, status, offline=payloads is not None)
    table = clean.link_duplicates(table)
    store.save_events(table)
    store.append_changes(changes)

    counts = pd.Series(status).value_counts().to_dict() if status else {}
    log.info("Status of downloaded events: %s", counts)

    alerts = select_alerts(table)
    stamp = now_dt.strftime("%Y-%m-%d %H:%M")
    recent = table[pd.to_datetime(table["start_time"], utc=True, format="ISO8601")
                   >= pd.Timestamp(now_dt) - pd.Timedelta(days=365)]
    highlight = set(alerts["event_uid"])
    map_html = mapping.interactive_map(recent, highlight, generated_at=stamp,
                                       title="Natural hazards around Rwanda (last 12 months)")
    attachments = [p for p in (map_html,) if p]
    result = {"collected": len(incoming), "stored": len(table), "status": counts,
              "alerts": len(alerts), "email": None, "first_run": first_run}

    if not alerts.empty:
        alerts = alerts.sort_values(["distance_km"])
        png = mapping.static_map_png(recent, highlight, title=f"New hazard alerts · {stamp} UTC")
        msg = notify.alert_message(alerts, stamp, png, attachments)
        result["email"] = notify.send(msg, dry_run)
        table = mark_notified(table, highlight, now)
        store.save_events(table)
    else:
        last_weekly = state.get("last_weekly_summary")
        due = force_summary or not last_weekly or (
            pd.Timestamp(now_dt) - pd.Timestamp(last_weekly) >= pd.Timedelta(days=config.WEEKLY_SUMMARY_DAYS))
        if due:
            since = pd.Timestamp(now_dt) - pd.Timedelta(days=config.WEEKLY_SUMMARY_DAYS)
            seen = pd.to_datetime(table["first_seen"], utc=True, format="ISO8601")
            started = pd.to_datetime(table["start_time"], utc=True, format="ISO8601")
            week = table[((seen >= since) | (started >= since))
                         & table["duplicate_of"].apply(_blank)].sort_values("start_time", ascending=False)
            png = mapping.static_map_png(recent, title=f"Hazards near Rwanda · week to {stamp} UTC")
            msg = notify.summary_message(week, stamp, png, attachments)
            result["email"] = notify.send(msg, dry_run)
            state["last_weekly_summary"] = now

    state["last_run"] = now
    state["last_result"] = {k: v for k, v in result.items() if k != "status"}
    store.save_state(state)
    log.info("Run finished: %s", result)
    return result


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="hazard_alerts", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dry-run", action="store_true", help="save the email as .eml instead of sending it")
    p.add_argument("--force-summary", action="store_true", help="send the weekly summary now")
    p.add_argument("--since-days", type=float, help="collect this many days back (ignores last run)")
    p.add_argument("--backfill", type=int, metavar="YEARS",
                   help="download YEARS of history to outputs/history.csv and stop")
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args(argv)
    setup_logging(a.verbose)
    if a.backfill:
        from .analytics import backfill_history
        backfill_history(years=a.backfill)
        return 0
    run(dry_run=a.dry_run, force_summary=a.force_summary, since_days=a.since_days)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
