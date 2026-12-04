"""Maps: an interactive folium map (attached to the email as an HTML
file) and a static PNG preview (shown inside the email body, because
email programs do not run JavaScript)."""

from __future__ import annotations

import html
import logging

import numpy as np
import pandas as pd

from . import config, geo

log = logging.getLogger(__name__)

ALERT_HEX = {"green": "#2e7d32", "yellow": "#f9a825", "orange": "#ef6c00",
             "red": "#c62828", None: "#546e7a"}
FOLIUM_ICON_COLOR = {"green": "green", "yellow": "beige", "orange": "orange",
                     "red": "red", None: "gray"}
TYPE_ICON = {"Earthquake": "bullseye", "Flood": "tint", "Drought": "leaf",
             "Tropical cyclone": "cloud", "Volcano": "fire"}
TYPE_ORDER = ["Earthquake", "Flood", "Drought", "Tropical cyclone", "Volcano"]


def _alert(v):
    return v if isinstance(v, str) and v in ALERT_HEX else None


def _fmt(v, nd=1):
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "—"
    if isinstance(v, (int, float, np.floating)):
        return f"{v:,.{nd}f}" if nd else f"{int(v):,}"
    return html.escape(str(v))


def _visible(df: pd.DataFrame) -> pd.DataFrame:
    """Events to draw: one per real event (GDACS copies of USGS quakes hidden)."""
    if "duplicate_of" in df:
        dup = df["duplicate_of"].astype(str).str.len().gt(0) & df["duplicate_of"].notna() \
              & (df["duplicate_of"].astype(str) != "nan")
        df = df[~dup]
    return df.dropna(subset=["latitude", "longitude"])


# ---------------------------------------------------------------------------
# Background maps
# ---------------------------------------------------------------------------
# CARTO (Light/Dark/Voyager) now stamps "API KEY REQUIRED" on tiles requested
# without a key, so by default we use Esri's tiles, which need no key.
# With a free CARTO key in .env (CARTO_API_KEY=...) the CARTO styles are used.
_ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services/{}/MapServer/tile/{{z}}/{{y}}/{{x}}"
_ESRI_ATTR = "Tiles &copy; Esri"
BASEMAPS = {
    "Light": (_ESRI.format("Canvas/World_Light_Gray_Base"), _ESRI_ATTR + " — Esri, HERE, Garmin, OpenStreetMap", 16),
    "Dark": (_ESRI.format("Canvas/World_Dark_Gray_Base"), _ESRI_ATTR + " — Esri, HERE, Garmin, OpenStreetMap", 16),
    "Streets": (_ESRI.format("World_Street_Map"), _ESRI_ATTR + " — Esri, HERE, Garmin, OpenStreetMap", 19),
    "Terrain": (_ESRI.format("World_Topo_Map"), _ESRI_ATTR + " — Esri, HERE, Garmin, FAO, NOAA, USGS", 19),
    "Satellite": (_ESRI.format("World_Imagery"), _ESRI_ATTR + " — Esri, Maxar, Earthstar Geographics", 19),
}
_CARTO = {"Light": "light_all", "Dark": "dark_all", "Streets": "rastertiles/voyager"}


def add_basemaps(m, first: str = "Light") -> None:
    """Add the background layers to a folium map; `first` is shown at start."""
    import os
    import folium
    key = os.getenv("CARTO_API_KEY", "").strip()
    for name in [first] + [n for n in BASEMAPS if n != first]:
        url, attr, maxz = BASEMAPS[name]
        if key and name in _CARTO:
            url = f"https://basemaps.cartocdn.com/{_CARTO[name]}/{{z}}/{{x}}/{{y}}.png?key={key}"
            attr = "&copy; OpenStreetMap contributors &copy; CARTO"
            maxz = 20
        folium.TileLayer(tiles=url, attr=attr, name=name, max_zoom=maxz,
                         max_native_zoom=maxz).add_to(m)


# ---------------------------------------------------------------------------
# Interactive map (folium)
# ---------------------------------------------------------------------------
def _popup_html(r) -> str:
    alert = _alert(r.get("alert_level"))
    badge = (f'<span style="background:{ALERT_HEX[alert]};color:white;padding:1px 6px;'
             f'border-radius:8px;font-weight:600">{(alert or "n/a").upper()}</span>')
    rows = [
        ("Type", _fmt(r.get("event_type"))),
        ("Alert", badge),
        ("Magnitude", _fmt(r.get("magnitude"))),
        ("Severity", _fmt(r.get("severity_text"))),
        ("Countries", _fmt(r.get("countries"))),
        ("Distance to Kigali", f"{_fmt(r.get('distance_km'), 0)} km"),
        ("Started (UTC)", _fmt(str(r.get("start_time"))[:16].replace("T", " "))),
        ("Ended (UTC)", _fmt(str(r.get("end_time"))[:16].replace("T", " ")
                              if isinstance(r.get("end_time"), str) else
                              ("ongoing" if r.get("is_current") in (True, "True") else None))),
        ("People exposed", _fmt(r.get("population_exposed"), 0)),
        ("Source", f"{_fmt(r.get('source'))} · {_fmt(r.get('event_id'))}"),
    ]
    if isinstance(r.get("previous_alert"), str):
        rows.append(("Alert changed", f"{_fmt(r.get('previous_alert'))} → {alert} "
                                      f"({str(r.get('alert_changed_at'))[:16]})"))
    body = "".join(f"<tr><td style='color:#555;padding-right:8px'>{k}</td><td>{v}</td></tr>"
                   for k, v in rows)
    link = (f"<a href='{html.escape(str(r.get('url')))}' target='_blank'>Open event page ↗</a>"
            if isinstance(r.get("url"), str) else "")
    return (f"<div style='font-family:Arial;font-size:12px;width:270px'>"
            f"<b style='font-size:13px'>{_fmt(r.get('name'))}</b>"
            f"<table style='margin:6px 0'>{body}</table>{link}</div>")


def interactive_map(df: pd.DataFrame, highlight: set | None = None,
                    path=None, title: str = "Natural hazards around Rwanda",
                    generated_at: str = "") -> str | None:
    """Build the folium map and save it as one HTML file. Returns the path."""
    try:
        import folium
        from folium import plugins
    except ImportError:
        log.warning("folium is not installed: interactive map skipped")
        return None

    highlight = highlight or set()
    path = path or config.MAP_HTML
    df = _visible(df)

    m = folium.Map(location=[config.KIGALI_LAT, config.KIGALI_LON], zoom_start=5,
                   tiles=None, control_scale=True, prefer_canvas=True)
    add_basemaps(m)

    # Kigali and the 1,500 km zone
    zone = folium.FeatureGroup(name=f"{int(config.RADIUS_KM):,} km zone around Kigali", show=True)
    folium.Circle([config.KIGALI_LAT, config.KIGALI_LON], radius=config.RADIUS_KM * 1000,
                  color="#1565c0", weight=2, dash_array="8 6", fill=True,
                  fill_opacity=0.04, tooltip=f"{int(config.RADIUS_KM):,} km from Kigali").add_to(zone)
    for r_km in (500, 1000):
        folium.Circle([config.KIGALI_LAT, config.KIGALI_LON], radius=r_km * 1000,
                      color="#1565c0", weight=1, opacity=0.4, fill=False,
                      tooltip=f"{r_km} km").add_to(zone)
    folium.Marker([config.KIGALI_LAT, config.KIGALI_LON], tooltip="Kigali",
                  icon=folium.Icon(color="darkblue", icon="star", prefix="fa")).add_to(zone)
    zone.add_to(m)

    # One layer per hazard type
    for etype in TYPE_ORDER:
        sub = df[df["event_type"] == etype]
        if sub.empty:
            continue
        fg = folium.FeatureGroup(name=f"{etype}s ({len(sub)})", show=True)
        cluster = plugins.MarkerCluster(options={"disableClusteringAtZoom": 7,
                                                 "showCoverageOnHover": False}).add_to(fg)
        for r in sub.to_dict("records"):
            alert = _alert(r.get("alert_level"))
            tip = f"{r.get('event_type')} · {(alert or 'no alert').upper()} · {r.get('name')}"
            popup = folium.Popup(_popup_html(r), max_width=300)
            if etype == "Earthquake":
                mag = r.get("magnitude") or 3.0
                folium.CircleMarker([r["latitude"], r["longitude"]],
                                    radius=float(max(3, 3 + (mag - 2.5) * 3.2)),
                                    color="white", weight=1, fill=True,
                                    fill_color=ALERT_HEX[alert] if alert else _mag_hex(mag),
                                    fill_opacity=0.85, tooltip=tip, popup=popup).add_to(cluster)
            else:
                folium.Marker([r["latitude"], r["longitude"]], tooltip=tip, popup=popup,
                              icon=folium.Icon(color=FOLIUM_ICON_COLOR[alert],
                                               icon=TYPE_ICON.get(etype, "info"),
                                               prefix="fa")).add_to(cluster)
        fg.add_to(m)

    # Events that triggered this email
    if highlight:
        hl = df[df["event_uid"].isin(highlight)]
        fg = folium.FeatureGroup(name=f"⚠ New alerts ({len(hl)})", show=True)
        for r in hl.to_dict("records"):
            folium.CircleMarker([r["latitude"], r["longitude"]], radius=20, color="#d500f9",
                                weight=3, fill=False, tooltip="NEW ALERT: " + str(r.get("name")),
                                popup=folium.Popup(_popup_html(r), max_width=300)).add_to(fg)
        fg.add_to(m)

    # Density of all events (off by default)
    if len(df) > 2:
        plugins.HeatMap(df[["latitude", "longitude"]].astype(float).values.tolist(),
                        name="Heat map (all events)", radius=18, blur=22,
                        show=False).add_to(m)

    plugins.Fullscreen(position="topleft").add_to(m)
    plugins.MiniMap(toggle_display=True, position="bottomleft").add_to(m)
    plugins.MeasureControl(position="topleft", primary_length_unit="kilometers",
                           secondary_length_unit="miles", primary_area_unit="sqkilometers").add_to(m)
    plugins.MousePosition(position="bottomright", separator=" | lon ",
                          prefix="lat", num_digits=3).add_to(m)
    folium.LayerControl(collapsed=False).add_to(m)

    m.get_root().html.add_child(folium.Element(_title_box(df, title, generated_at, highlight)))
    m.get_root().html.add_child(folium.Element(_legend_box()))
    m.get_root().header.add_child(folium.Element(f"<title>{html.escape(title)}</title>"))

    m.fit_bounds(_bounds())
    m.save(str(path))
    return str(path)


def _mag_hex(mag) -> str:
    """Colour of an earthquake without an alert level, by magnitude."""
    if mag >= 6:
        return "#c62828"
    if mag >= 5:
        return "#ef6c00"
    if mag >= config.QUAKE_ALERT_MAG:
        return "#f9a825"
    return "#78909c"


def _bounds():
    lats, lons = geo.circle_points(config.KIGALI_LAT, config.KIGALI_LON, config.RADIUS_KM)
    return [[float(lats.min()), float(lons.min())], [float(lats.max()), float(lons.max())]]


def _title_box(df, title, generated_at, highlight) -> str:
    counts = df["event_type"].value_counts()
    near = int((df["distance_km"] <= config.RADIUS_KM).sum())
    serious = int(df["alert_level"].isin(config.SERIOUS_LEVELS).sum())
    chips = " · ".join(f"{t}: <b>{counts.get(t, 0)}</b>" for t in TYPE_ORDER if counts.get(t, 0))
    return f"""
<div style="position:fixed;top:12px;left:60px;z-index:9999;background:rgba(255,255,255,.95);
     padding:10px 14px;border-radius:10px;box-shadow:0 2px 8px rgba(0,0,0,.25);
     font-family:Arial;max-width:460px">
  <div style="font-size:16px;font-weight:700;color:#0d47a1">{html.escape(title)}</div>
  <div style="font-size:12px;color:#444;margin-top:3px">{chips or 'No events'}</div>
  <div style="font-size:12px;color:#444">Within {int(config.RADIUS_KM):,} km of Kigali: <b>{near}</b>
     · Orange/red: <b style="color:#c62828">{serious}</b>
     {f'· New alerts: <b style="color:#d500f9">{len(highlight)}</b>' if highlight else ''}</div>
  <div style="font-size:11px;color:#777;margin-top:3px">Sources: GDACS, USGS · updated {html.escape(generated_at)} UTC</div>
</div>"""


def _legend_box() -> str:
    def dot(c):
        return f'<span style="display:inline-block;width:11px;height:11px;border-radius:50%;background:{c};margin-right:5px"></span>'
    types = "".join(f'<div><i class="fa fa-{TYPE_ICON[t]}" style="width:16px"></i> {t}</div>'
                    for t in TYPE_ORDER)
    return f"""
<div style="position:fixed;bottom:30px;right:12px;z-index:9999;background:rgba(255,255,255,.95);
     padding:10px 12px;border-radius:10px;box-shadow:0 2px 8px rgba(0,0,0,.25);
     font-family:Arial;font-size:12px;line-height:1.6">
  <b>Alert level</b>
  <div>{dot(ALERT_HEX['red'])}Red</div><div>{dot(ALERT_HEX['orange'])}Orange</div>
  <div>{dot(ALERT_HEX['yellow'])}Yellow (USGS PAGER)</div><div>{dot(ALERT_HEX['green'])}Green</div>
  <div>{dot(ALERT_HEX[None])}No alert level</div>
  <b>Hazard</b>{types}
  <div style="color:#555">Circle size = earthquake magnitude</div>
  <div><span style="display:inline-block;width:14px;height:14px;border-radius:50%;border:3px solid #d500f9;margin-right:4px;vertical-align:middle"></span>New alert</div>
  <div><span style="display:inline-block;width:18px;border-top:2px dashed #1565c0;margin-right:4px;vertical-align:middle"></span>{int(config.RADIUS_KM):,} km from Kigali</div>
</div>"""


# ---------------------------------------------------------------------------
# Static preview (PNG) for the email body
# ---------------------------------------------------------------------------
def static_map_png(df: pd.DataFrame, highlight: set | None = None,
                   path=None, title: str = "") -> str:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    highlight = highlight or set()
    path = path or config.MAP_PNG
    df = _visible(df)
    fig, ax = plt.subplots(figsize=(8, 7.2), dpi=110)
    ax.set_facecolor("#e3f2fd")
    for poly in geo.AFRICA_POLYGONS:
        xs, ys = zip(*(poly + [poly[0]]))
        ax.fill(xs, ys, color="#f5f5f0", ec="#9e9e9e", lw=0.8, zorder=1)

    for r_km, style in ((config.RADIUS_KM, "--"), (1000, ":"), (500, ":")):
        la, lo = geo.circle_points(config.KIGALI_LAT, config.KIGALI_LON, r_km)
        ax.plot(lo, la, style, color="#1565c0", lw=1.6 if r_km == config.RADIUS_KM else 0.8,
                zorder=2)
        top = int(np.argmax(la))
        ax.annotate(f"{int(r_km):,} km", (lo[top], la[top]), xytext=(0, 3),
                    textcoords="offset points", ha="center", fontsize=7, color="#1565c0")
    ax.plot(config.KIGALI_LON, config.KIGALI_LAT, marker="*", ms=16, color="#0d47a1",
            mec="white", zorder=6)
    ax.annotate("Kigali", (config.KIGALI_LON, config.KIGALI_LAT), xytext=(6, -12),
                textcoords="offset points", fontsize=9, color="#0d47a1", weight="bold")

    markers = {"Earthquake": "o", "Flood": "s", "Drought": "D",
               "Tropical cyclone": "P", "Volcano": "^"}
    for etype, mk in markers.items():
        sub = df[df["event_type"] == etype]
        if sub.empty:
            continue
        colors = [ALERT_HEX[_alert(a)] if _alert(a) else
                  (_mag_hex(m) if etype == "Earthquake" and pd.notna(m) else ALERT_HEX[None])
                  for a, m in zip(sub["alert_level"], sub["magnitude"])]
        sizes = [(25 + (m - 2.5) * 30) if etype == "Earthquake" and pd.notna(m) else 60
                 for m in sub["magnitude"]]
        ax.scatter(sub["longitude"], sub["latitude"], c=colors, s=sizes, marker=mk,
                   edgecolors="white", linewidths=0.6, alpha=0.9, zorder=4, label=etype)

    hl = df[df["event_uid"].isin(highlight)]
    if not hl.empty:
        ax.scatter(hl["longitude"], hl["latitude"], s=420, facecolors="none",
                   edgecolors="#d500f9", linewidths=2.2, zorder=5, label="New alert")
        for r in hl.head(8).to_dict("records"):
            label = f"{r['event_type']}" + (f" M{r['magnitude']:.1f}" if pd.notna(r.get("magnitude")) else "")
            ax.annotate(label, (r["longitude"], r["latitude"]), xytext=(8, 6),
                        textcoords="offset points", fontsize=8, color="#4a148c",
                        bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="#d500f9", lw=0.6))

    (la0, lo0), (la1, lo1) = _bounds()
    if not hl.empty:                     # make sure every alerted event is in view
        la0, la1 = min(la0, hl["latitude"].min()), max(la1, hl["latitude"].max())
        lo0, lo1 = min(lo0, hl["longitude"].min()), max(lo1, hl["longitude"].max())
    pad = 3
    ax.set_xlim(lo0 - pad, lo1 + pad)
    ax.set_ylim(la0 - pad, la1 + pad)
    ax.set_aspect(1 / np.cos(np.radians(config.KIGALI_LAT)))
    ax.grid(color="white", lw=0.6)
    ax.set_xlabel("Longitude (°E)")
    ax.set_ylabel("Latitude (°N)")
    ax.set_title(title or f"Hazards within {int(config.RADIUS_KM):,} km of Kigali", fontsize=12)
    handles, labels = ax.get_legend_handles_labels()
    if handles:
        ax.legend(loc="lower left", fontsize=8, framealpha=0.9)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return str(path)
