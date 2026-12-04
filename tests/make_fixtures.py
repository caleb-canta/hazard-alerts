"""Write small FAKE feed samples (same structure as GDACS / USGS GeoJSON)
used by the tests. Not real events."""

import json
from pathlib import Path

HERE = Path(__file__).parent / "fixtures"


def gdacs_feature(etype, eid, ep, lon, lat, alert, country, iso3, start, end,
                  modified, severity=0.0, current="false"):
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": {
            "eventtype": etype, "eventid": eid, "episodeid": ep,
            "name": f"TEST {etype} in {country}", "description": f"TEST {etype}",
            "alertlevel": alert, "iscurrent": current, "country": country,
            "iso3": iso3, "fromdate": start, "todate": end, "datemodified": modified,
            "affectedcountries": ([{"iso2": "", "iso3": iso3, "countryname": country}]
                                  if iso3 else []),
            "severitydata": {"severity": severity, "severitytext": f"Magnitude {severity}M",
                             "severityunit": "M"},
            "url": {
                "report": f"https://www.gdacs.org/report.aspx?eventid={eid}&episodeid={ep}&eventtype={etype}",
                "details": f"https://www.gdacs.org/gdacsapi/api/events/geteventdata?eventtype={etype}&eventid={eid}",
            },
        },
    }


def usgs_feature(uid, lon, lat, depth, mag, place, t_ms, upd_ms, alert=None):
    return {
        "type": "Feature", "id": uid,
        "geometry": {"type": "Point", "coordinates": [lon, lat, depth]},
        "properties": {"mag": mag, "magType": "mb", "place": place, "time": t_ms,
                       "updated": upd_ms, "url": f"https://earthquake.usgs.gov/earthquakes/eventpage/{uid}",
                       "detail": "", "alert": alert, "type": "earthquake",
                       "title": f"M {mag} - {place}"},
    }


from datetime import datetime, timezone


def ms(iso):
    return int(datetime.fromisoformat(iso).replace(tzinfo=timezone.utc).timestamp() * 1000)


T0 = ms("2026-12-03T00:00:00")

run1 = {
    "gdacs": [
        gdacs_feature("EQ", 9000001, 1, 29.10, -2.30, "Green", "Democratic Republic of the Congo",
                      "COD", "2026-12-01T10:00:00", "2026-12-01T10:00:00", "2026-12-01T11:00:00", 4.6),
        gdacs_feature("FL", 9000002, 3, 23.50, -4.20, "Orange", "Democratic Republic of the Congo",
                      "COD", "2026-11-20T01:00:00", "2026-12-02T01:00:00", "2026-12-02T03:00:00",
                      current="true"),
        gdacs_feature("DR", 9000003, 7, 40.10, 2.50, "Red", "Somalia", "SOM",
                      "2026-08-01T01:00:00", "2026-11-30T01:00:00", "2026-11-30T05:00:00"),
        gdacs_feature("TC", 9000004, 2, 48.00, -20.0, "Orange", "Madagascar", "MDG",
                      "2026-11-28T00:00:00", "2026-12-01T00:00:00", "2026-12-01T06:00:00"),
        gdacs_feature("VO", 9000005, 1, 29.25, -1.52, "Green", "Democratic Republic of the Congo",
                      "COD", "2026-11-25T00:00:00", "2026-11-25T00:00:00", "2026-11-25T08:00:00"),
        gdacs_feature("FL", 9000006, 1, 78.61, 11.33, "Orange", "India", "IND",
                      "2026-11-25T00:00:00", "2026-11-29T00:00:00", "2026-11-29T00:00:00"),
        gdacs_feature("EQ", 9000007, 1, 147.0, -6.0, "Green", "Papua New Guinea", "PNG",
                      "2026-12-01T00:00:00", "2026-12-01T00:00:00", "2026-12-01T00:00:00", 5.0),
    ],
    "usgs": [
        usgs_feature("test0001", 29.101, -2.302, 10, 4.8,
                     "15 km SW of Bukavu, Democratic Republic of the Congo",
                     ms("2026-12-01T10:00:20"), ms("2026-12-01T12:00:00")),          # same quake as GDACS 9000001
        usgs_feature("test0002", 30.20, -1.80, 12, 3.1, "8 km N of Kigali, Rwanda",
                     T0 - 86400000, T0),
        usgs_feature("test0003", 140.0, 36.0, 30, 5.5, "Honshu, Japan", T0, T0),
        usgs_feature("test0004", 29.30, -6.50, 15, 4.2, "Lake Tanganyika", T0, T0),
    ],
}

# second run: the DRC flood is raised to red, one new small earthquake
run2 = json.loads(json.dumps(run1))
fl = run2["gdacs"][1]["properties"]
fl.update(alertlevel="Red", episodeid=4, datemodified="2026-12-03T09:00:00")
run2["usgs"].append(usgs_feature("test0005", 30.5, -2.6, 10, 3.4, "20 km E of Kirehe, Rwanda",
                                 T0 + 3600000, T0 + 3600000))

if __name__ == "__main__":
    HERE.mkdir(exist_ok=True)
    (HERE / "run1.json").write_text(json.dumps(run1, indent=1))
    (HERE / "run2.json").write_text(json.dumps(run2, indent=1))
    print("fixtures written")
