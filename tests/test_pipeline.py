"""Tests that run offline on fake feed samples (tests/fixtures)."""

import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

FIX = Path(__file__).parent / "fixtures"


@pytest.fixture()
def project(tmp_path, monkeypatch):
    """Point every output path to a temporary folder."""
    from hazard_alerts import config
    for name in ("DATA_DIR", "BRONZE_DIR", "LOG_DIR", "OUTPUT_DIR", "FIG_DIR", "EMAIL_DIR"):
        rel = getattr(config, name).relative_to(config.ROOT)
        monkeypatch.setattr(config, name, tmp_path / rel)
    for name in ("EVENTS_CSV", "EVENTS_PARQUET", "EVENTS_GEOJSON", "CHANGES_CSV",
                 "STATE_FILE", "MAP_HTML", "MAP_PNG"):
        rel = getattr(config, name).relative_to(config.ROOT)
        monkeypatch.setattr(config, name, tmp_path / rel)
    for var in ("SMTP_USER", "SMTP_PASSWORD", "EMAIL_TO"):
        monkeypatch.delenv(var, raising=False)
    config.ensure_dirs()
    return config


def load(name):
    return json.loads((FIX / name).read_text())


# ---------------------------------------------------------------- geography
def test_kigali_nairobi_distance():
    from hazard_alerts.geo import haversine_km
    d = haversine_km(-1.9441, 30.0619, -1.2864, 36.8172)
    assert 740 < d < 770


def test_africa_tests():
    from hazard_alerts.geo import is_in_africa, african_by_text
    assert is_in_africa(-4.32, 15.31)                     # Kinshasa, by outline
    assert is_in_africa(-18.9, 47.5)                      # Antananarivo
    assert not is_in_africa(48.85, 2.35)                  # Paris
    assert african_by_text("15 km SW of Bukavu, Democratic Republic of the Congo")
    assert not african_by_text("Papua New Guinea")
    assert african_by_text("Nigeria") and not african_by_text("Honshu, Japan")


def test_swapped_coordinates_detected():
    """If lon/lat were swapped, Kigali (-1.94, 30.06) would be read as
    (30.06, -1.94): in the Sahara/Algeria, ~3,600 km away."""
    from hazard_alerts.clean import normalise_usgs, add_geography
    f = {"type": "Feature", "id": "x",
         "geometry": {"type": "Point", "coordinates": [30.0619, -1.9441, 5]},
         "properties": {"mag": 3, "place": "Kigali, Rwanda", "time": 0, "updated": 0,
                        "type": "earthquake"}}
    df = add_geography(normalise_usgs([f]))
    assert df["distance_km"].iloc[0] < 1


# ---------------------------------------------------------------- pipeline
def test_two_runs(project):
    from hazard_alerts import main, store

    now1 = datetime(2026, 12, 3, 6, tzinfo=timezone.utc)
    r1 = main.run(dry_run=True, payloads=load("run1.json"), now=now1)
    ev = store.load_events()

    # India flood, Papua New Guinea quake and Japan quake are dropped
    assert not ev["countries"].astype(str).str.contains("India|Japan|Papua").any()
    assert len(ev) == 8
    assert ev["event_uid"].is_unique
    # GDACS copy of the Bukavu quake is linked to the USGS record
    assert ev.set_index("event_uid").loc["GDACS:EQ:9000001", "duplicate_of"] == "USGS:test0001"
    # alerts: DRC flood (orange), Somalia drought (red), Madagascar cyclone
    # (orange, in Africa), Bukavu quake M4.8 within 1,500 km
    assert r1["alerts"] == 4
    assert r1["email"].endswith(".eml")
    assert project.EVENTS_GEOJSON.exists() and project.STATE_FILE.exists()
    gj = json.loads(project.EVENTS_GEOJSON.read_text())
    lon, lat = gj["features"][0]["geometry"]["coordinates"]
    assert -40 <= lat <= 40                              # [lon, lat] order kept

    # run 2: flood raised to red -> one alert; nothing else re-sent
    now2 = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
    r2 = main.run(dry_run=True, payloads=load("run2.json"), now=now2)
    assert r2["alerts"] == 1
    ev = store.load_events().set_index("event_uid")
    fl = ev.loc["GDACS:FL:9000002"]
    assert fl["alert_level"] == "red" and fl["previous_alert"] == "orange"
    assert fl["alert_changed_at"] == now2.isoformat()
    assert len(ev) == 9
    ch = pd.read_csv(project.CHANGES_CSV)
    assert list(ch["new_alert"]) == ["red"]

    # run 3: nothing new. No summary was sent yet (runs 1-2 sent alerts),
    # so the first weekly summary goes out now; run 4 sends nothing.
    r3 = main.run(dry_run=True, payloads=load("run2.json"),
                  now=datetime(2026, 12, 3, 18, tzinfo=timezone.utc))
    assert r3["alerts"] == 0 and r3["email"] is not None
    r4 = main.run(dry_run=True, payloads=load("run2.json"),
                  now=datetime(2026, 12, 4, 0, tzinfo=timezone.utc))
    assert r4["email"] is None                          # next summary in 7 days


def test_usgs_feed_choice(monkeypatch):
    """The shortest USGS feed that covers the gap is used, and only
    quakes in the Africa box, above the magnitude and after `start` are kept."""
    from datetime import timedelta
    from hazard_alerts import collect
    asked = []
    end = datetime(2026, 12, 4, tzinfo=timezone.utc)

    def fake_get(session, url, params=None):
        asked.append(url)
        t = int((end - timedelta(hours=3)).timestamp() * 1000)
        old = int((end - timedelta(days=3)).timestamp() * 1000)
        q = lambda lon, lat, mag, tm: {"geometry": {"coordinates": [lon, lat, 10]},
                                       "properties": {"mag": mag, "time": tm}}
        return {"features": [q(29.2, -2.0, 4.0, t),     # kept
                             q(140, 36, 6.0, t),        # Japan: outside box
                             q(29.2, -2.0, 1.0, t),     # too small
                             q(29.2, -2.0, 4.0, old)]}  # before start

    monkeypatch.setattr(collect, "_get_json", fake_get)
    f = collect.fetch_usgs(None, end - timedelta(hours=30), end, save=False)
    assert asked[-1].endswith("all_week.geojson") and len(f) == 1
    collect.fetch_usgs(None, end - timedelta(hours=7), end, save=False)
    assert asked[-1].endswith("all_day.geojson")
