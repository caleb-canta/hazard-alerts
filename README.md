# hazard-alerts

**Early warning of natural hazards near Rwanda.** An emergency response team in Kigali
wants to hear about a new earthquake, flood, drought, tropical cyclone or volcanic
eruption near Rwanda quickly, and to see it on a map.

Every six hours this project:

1. reads the **GDACS** (all five hazard types) and **USGS** (earthquakes) GeoJSON feeds;
2. keeps the events **in Africa or within 1,500 km of Kigali** (distance computed by us, haversine);
3. stores **each event once**, always its **latest version**, and records **when its alert level changed**;
4. sends an **email with a map** for every new orange/red event or earthquake of magnitude ≥ 4.5
   within 1,500 km, and otherwise a **weekly summary**.

Course: *Big Data Analytics with Python*, AIMS Rwanda, Project P10 (Chapter 4: APIs and web scraping).

---

## Project structure

The layout follows the [World Bank template](https://github.com/worldbank/template).

```
hazard-alerts/
├── .github/workflows/
│   ├── hazard-alerts.yml     # scheduler: runs every 6 hours, commits outputs/
│   └── tests.yml             # runs pytest on every push
├── _static/                  # images for the docs / slides
├── data/                     # git-ignored: raw downloads (bronze) and logs
├── docs/                     # Jupyter Book config, bibliography, contributing
├── notebooks/
│   ├── 01_explore_feeds.ipynb      # what the feeds contain, lon/lat check
│   ├── 02_current_events.ipynb     # analysis of what the script collected
│   ├── 03_five_year_trends.ipynb   # events by type and month, 5 years (optional task)
│   └── 04_maps.ipynb               # interactive and animated maps
├── outputs/                  # files made by the script (handed in)
│   ├── events.csv / events.parquet / events.geojson
│   ├── alert_changes.csv     # every alert level change, with its time
│   ├── hazard_map.html       # interactive map (attached to the emails)
│   ├── hazard_map.png        # static preview (shown inside the emails)
│   ├── state.json            # time of the last run and last weekly summary
│   └── figures/              # charts made by the notebooks
├── src/hazard_alerts/
│   ├── config.py             # Kigali, 1,500 km, thresholds, URLs, paths
│   ├── collect.py            # requests session, retries, User-Agent, raw saving
│   ├── clean.py              # GDACS + USGS -> one tidy table
│   ├── geo.py                # haversine, "in Africa?" test, circles
│   ├── store.py              # upsert: one row per event, alert-change log
│   ├── mapping.py            # folium map + static PNG
│   ├── notify.py             # HTML email, Gmail SMTP, dry-run .eml files
│   ├── analytics.py          # five-year download and statistics for notebooks
│   └── main.py               # one run: collect -> clean -> store -> alert
├── tests/                    # offline tests on fake feed samples
├── .env.example              # copy to .env and fill in (never committed)
├── .gitignore  .pre-commit-config.yaml  CITATION.cff  LICENSE
├── environment.yml (conda)  pyproject.toml  requirements.txt
└── README.md
```

---

## Quick start

```bash
git clone https://github.com/<your-account>/hazard-alerts.git
cd hazard-alerts

# conda: create the environment once (or add the packages to your existing "bda" env)
conda env create -f environment.yml          # or: conda env update -n bda -f environment.yml
conda activate bda
pip install -e . --no-deps                   # makes `hazard_alerts` importable everywhere

cp .env.example .env                         # Windows: copy .env.example .env  - then fill it in

python -m hazard_alerts --dry-run            # full run, email saved in outputs/emails/
python -m hazard_alerts                      # real run, email sent
```

Other options:

| Command | What it does |
|---|---|
| `python -m hazard_alerts --since-days 60` | collect 60 days back instead of "since the last run" |
| `python -m hazard_alerts --force-summary` | send the weekly summary now |
| `python -m hazard_alerts --backfill 5` | one-off download of 5 years of history (for notebook 03) |
| `pytest` | offline tests (fake data, no internet needed) |

Without email settings in `.env`, the script still works: it saves each email as a `.eml`
file in `outputs/emails/`, which any mail program can open.

### Email (Gmail)

Use an **app password**, not your real password: turn on 2-step verification, create an app
password at <https://myaccount.google.com/apppasswords>, and put it in `.env` as `SMTP_PASSWORD`.

---

## How it works

```
GDACS SEARCH API ─┐                         ┌─ outputs/events.csv/.parquet/.geojson
                  ├─ collect ─ clean ─ geo ─┤─ outputs/alert_changes.csv
USGS GeoJSON feeds┘  (bronze)   (silver)    └─ alert rules ─► email (PNG map in body
                                                               + hazard_map.html attached)
```

**Collect.** One `requests.Session` with retries (429/5xx, exponential back-off,
`Retry-After` respected), timeouts, a User-Agent that names the project and a contact
address, and a one-second pause between pages. We use the providers' APIs rather than
scraping their websites. Raw answers are saved as JSON in `data/bronze/source=…/ingest_date=…/`.

**Sources.** GDACS (<https://www.gdacs.org/>) through its GeoJSON event API, which covers all five
hazard types, and the USGS real-time GeoJSON feeds
(<https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson.php>). Each run reads the shortest
feed that reaches back to the last run (`all_day`, `all_week` or `all_month`); the five-year
history uses the USGS query service, because the feeds stop at 30 days.

**What is collected each run.** Earthquakes since the last run (minus 24 h of overlap, so a
failed run loses nothing). Floods, droughts, cyclones and volcanoes over the last 180 days,
because they last long and are updated while they go on. Duplicates are removed when merging.

**Fields kept** (one row per event):

| Field | GDACS | USGS |
|---|---|---|
| `event_id`, `source`, `event_uid` | `eventid` (+ `episode_id`) | feature `id` |
| `event_type` | EQ, FL, DR, TC, VO | Earthquake |
| `alert_level` / `magnitude` | `alertlevel`; `severitydata.severity` for earthquakes | PAGER `alert`; `mag` |
| `countries`, `iso3` | `affectedcountries`, else `country` | text after the last comma of `place` |
| `latitude`, `longitude` | GeoJSON `[lon, lat]` | GeoJSON `[lon, lat, depth]` |
| `start_time`, `end_time` | `fromdate`, `todate` (empty if still going on) | `time` (no end) |
| `population_exposed` | details page (`shakepop` for earthquakes, `population` fields otherwise) | not given |
| `url` | GDACS report page | USGS event page |

Bookkeeping fields: `first_seen`, `last_seen`, `n_updates`, `previous_alert`,
`alert_changed_at`, `duplicate_of` (GDACS copy of a USGS earthquake), `notified_level`, `notified_at`.

**Region.** `distance_km` is the great-circle (haversine) distance to Kigali,
$d = 2R \arcsin\sqrt{\sin^2\frac{\Delta\varphi}{2} + \cos\varphi_1\cos\varphi_2\sin^2\frac{\Delta\lambda}{2}}$,
with $R = 6371$ km. "In Africa" means an African ISO3 code, else an African country name in
the place text, else a point inside a simplified outline of the continent and Madagascar.

**Latest version.** Each run merges the download into `events.csv` by `event_uid`. When the
alert level differs, `previous_alert` and `alert_changed_at` are filled and a row is added to
`alert_changes.csv`. A value we already have is never overwritten by an empty one.

**Alert rules.** An email is sent when, since the last email about that event:
* its alert level is orange or red (new, or raised), or
* it is an earthquake of magnitude ≥ 4.5 within 1,500 km of Kigali.

Otherwise a summary of the last 7 days is sent once a week.

**The map.** Email programs do not run JavaScript, so the email shows a static PNG map plus a
table, and attaches `hazard_map.html` (folium): one layer per hazard type, colour = alert level,
circle size = magnitude, the 1,500 km circle around Kigali, pop-ups with every field and a link,
marker clustering, a heat-map layer, satellite/dark/street base maps, full screen, a mini-map and
a distance-measuring tool.

---

## Scheduling: why GitHub Actions

`.github/workflows/hazard-alerts.yml` runs the script every six hours on GitHub's servers and
commits the updated `outputs/` back to the repository.

* It runs even when our laptops are off or asleep, which cron and Task Scheduler cannot do.
* Email settings are stored as encrypted repository secrets, not on any laptop.
* Every run is logged in the Actions tab, and each commit of `outputs/` is a history of the data.

Set it up: **Settings → Secrets and variables → Actions**, add `SMTP_HOST`, `SMTP_PORT`,
`SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`, `EMAIL_TO` and `CONTACT_EMAIL`, then
**Actions → hazard-alerts → Run workflow** to test it. Limits: GitHub may start scheduled runs a
few minutes late, and it pauses schedules in repositories with no activity for 60 days (our
commits of `outputs/` keep it active).

Alternatives:

```bash
# Linux / macOS: crontab -e
17 */6 * * * cd /path/to/hazard-alerts && /path/to/python -m hazard_alerts >> data/logs/cron.log 2>&1
```

```powershell
# Windows (PowerShell): every 6 hours with Task Scheduler
schtasks /Create /SC HOURLY /MO 6 /TN "hazard-alerts" /TR "cmd /c cd /d C:\path\to\hazard-alerts && C:\path\to\python.exe -m hazard_alerts"
```

---

## What it can and cannot do yet

| Asked in the brief | Status |
|---|---|
| Collect earthquakes, floods, droughts, cyclones, volcanoes since the last run | ✅ |
| All fields (id, source, type, alert/magnitude, countries, lat/lon, start/end, exposure, link) | ✅ exposure only where GDACS gives it |
| Africa or within 1,500 km, distance computed ourselves | ✅ |
| CSV / GeoJSON, each event once, latest version, alert changes noted | ✅ plus Parquet |
| Email with map for orange/red or M ≥ 4.5 within 1,500 km; weekly summary otherwise | ✅ |
| Every six hours | ✅ GitHub Actions |
| Interactive folium map attached (optional) | ✅ |
| Counts by type and month over five years (optional) | ✅ notebook 03 |

Known limits: the Africa outline is simplified (about 50–100 km accuracy at the coast);
USGS gives no exposed population; GDACS floods and droughts are located at one centre point,
not their full area; some email providers block HTML attachments (Gmail accepts them).

---

## Team

| Member | Main part |
|---|---|
| … | USGS collection and cleaning |
| … | GDACS collection, updates and de-duplication |
| … | Email and maps |
| … | Scheduling, README, slides and notebooks 02–03 |

Data: GDACS (European Commission JRC and UN OCHA) and USGS Earthquake Hazards Program.
