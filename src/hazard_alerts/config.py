"""Project settings: where Kigali is, the alert thresholds, the feed
addresses and where every file is saved.

Change values here, not inside the other modules.
"""

from __future__ import annotations

import os
from pathlib import Path

try:  # python-dotenv is optional: the script still runs without a .env file
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None


# ---------------------------------------------------------------------------
# Project folders
# ---------------------------------------------------------------------------
def _find_root() -> Path:
    """Return the project root (the folder that holds pyproject.toml)."""
    env = os.getenv("HAZARD_ALERTS_HOME")
    if env:
        return Path(env).resolve()
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").exists():
            return parent
    return Path.cwd()


ROOT = _find_root()

if load_dotenv is not None:
    load_dotenv(ROOT / ".env")

DATA_DIR = ROOT / "data"
BRONZE_DIR = DATA_DIR / "bronze"          # raw API answers (JSON), as in Chapter 4
LOG_DIR = DATA_DIR / "logs"
OUTPUT_DIR = ROOT / "outputs"
FIG_DIR = OUTPUT_DIR / "figures"
EMAIL_DIR = OUTPUT_DIR / "emails"         # emails saved here in --dry-run mode

EVENTS_CSV = OUTPUT_DIR / "events.csv"
EVENTS_PARQUET = OUTPUT_DIR / "events.parquet"
EVENTS_GEOJSON = OUTPUT_DIR / "events.geojson"
CHANGES_CSV = OUTPUT_DIR / "alert_changes.csv"
STATE_FILE = OUTPUT_DIR / "state.json"
MAP_HTML = OUTPUT_DIR / "hazard_map.html"
MAP_PNG = OUTPUT_DIR / "hazard_map.png"
HISTORY_CSV = OUTPUT_DIR / "history.csv"
HISTORY_PARQUET = OUTPUT_DIR / "history.parquet"

# ---------------------------------------------------------------------------
# Area of interest and alert rules
# ---------------------------------------------------------------------------
KIGALI_LAT = -1.9441
KIGALI_LON = 30.0619
RADIUS_KM = 1500.0               # keep events within this distance of Kigali
QUAKE_ALERT_MAG = 4.5            # email for earthquakes >= this, within RADIUS_KM
SERIOUS_LEVELS = ("orange", "red")
WEEKLY_SUMMARY_DAYS = 7

# ---------------------------------------------------------------------------
# Collection windows
# ---------------------------------------------------------------------------
FIRST_RUN_LOOKBACK_DAYS = 30     # first run: look this far back
OVERLAP_HOURS = 24               # re-read a little before the last run (no gaps)
LONG_EVENT_LOOKBACK_DAYS = 180   # floods, droughts, cyclones, volcanoes last long
USGS_MIN_MAG = 2.5               # smallest earthquake we store
MAX_DETAIL_REQUESTS = 60         # GDACS detail pages per run (politeness)

# Box that contains Africa and the 1,500 km circle (USGS query filter only;
# the exact selection is done in geo.py).
AFRICA_BBOX = {
    "minlatitude": -40.0,
    "maxlatitude": 40.0,
    "minlongitude": -30.0,
    "maxlongitude": 65.0,
}

# ---------------------------------------------------------------------------
# Data sources
# ---------------------------------------------------------------------------
GDACS_SEARCH_URL = "https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH"
GDACS_PAGE_SIZE = 100
GDACS_EVENT_TYPES = {
    "EQ": "Earthquake",
    "FL": "Flood",
    "DR": "Drought",
    "TC": "Tropical cyclone",
    "VO": "Volcano",
}
USGS_FEED_BASE = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary"   # real-time feeds
USGS_QUERY_URL = "https://earthquake.usgs.gov/fdsnws/event/1/query"              # history (backfill)

CONTACT_EMAIL = os.getenv("CONTACT_EMAIL", "hazard-alerts@example.org")
USER_AGENT = (
    "hazard-alerts/1.0 (AIMS Rwanda Big Data Analytics student project; "
    f"contact: {CONTACT_EMAIL})"
)
REQUEST_PAUSE_S = 1.0            # pause between requests to the same site
TIMEOUT = (10, 60)               # (connect, read) seconds


def ensure_dirs() -> None:
    """Create the output folders if they do not exist yet."""
    for d in (DATA_DIR, BRONZE_DIR, LOG_DIR, OUTPUT_DIR, FIG_DIR, EMAIL_DIR):
        d.mkdir(parents=True, exist_ok=True)
