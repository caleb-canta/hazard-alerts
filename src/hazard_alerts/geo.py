"""Geography helpers written by hand: great-circle distance, a circle on
the globe, and the "is this event in Africa?" test.

Remember: GeoJSON stores positions as [longitude, latitude]. Every
function here takes (lat, lon) in that order, so convert once, when the
data is read (see clean.py), and never again.
"""

from __future__ import annotations

import re

import numpy as np

from . import config

EARTH_RADIUS_KM = 6371.0088  # mean Earth radius (IUGG)


# ---------------------------------------------------------------------------
# Distance
# ---------------------------------------------------------------------------
def haversine_km(lat1, lon1, lat2, lon2):
    """Great-circle distance in km between (lat1, lon1) and (lat2, lon2).

    d = 2R * asin( sqrt( sin^2(dphi/2) + cos(phi1) cos(phi2) sin^2(dlambda/2) ) )

    Works on single numbers and on numpy arrays / pandas Series.
    """
    phi1, phi2 = np.radians(lat1), np.radians(lat2)
    dphi = phi2 - phi1
    dlmb = np.radians(np.asarray(lon2, dtype=float) - np.asarray(lon1, dtype=float))
    a = np.sin(dphi / 2) ** 2 + np.cos(phi1) * np.cos(phi2) * np.sin(dlmb / 2) ** 2
    return 2 * EARTH_RADIUS_KM * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))


def distance_to_kigali(lat, lon):
    """Distance in km from Kigali."""
    return haversine_km(config.KIGALI_LAT, config.KIGALI_LON, lat, lon)


def circle_points(lat, lon, radius_km, n=181):
    """Points (lats, lons) on a circle of radius_km around (lat, lon).

    Uses the 'destination point' formula, so the circle is correct on the
    sphere (it is not a flat circle drawn in degrees).
    """
    phi1, lmb1 = np.radians(lat), np.radians(lon)
    delta = radius_km / EARTH_RADIUS_KM
    theta = np.linspace(0, 2 * np.pi, n)
    phi2 = np.arcsin(np.sin(phi1) * np.cos(delta)
                     + np.cos(phi1) * np.sin(delta) * np.cos(theta))
    lmb2 = lmb1 + np.arctan2(np.sin(theta) * np.sin(delta) * np.cos(phi1),
                             np.cos(delta) - np.sin(phi1) * np.sin(phi2))
    return np.degrees(phi2), (np.degrees(lmb2) + 540) % 360 - 180


def valid_coordinates(lat, lon) -> bool:
    """True if lat is in [-90, 90] and lon in [-180, 180]."""
    try:
        return -90 <= float(lat) <= 90 and -180 <= float(lon) <= 180
    except (TypeError, ValueError):
        return False


# ---------------------------------------------------------------------------
# Is it in Africa?
# ---------------------------------------------------------------------------
# 1) by country code / country name given by the feed
AFRICAN_COUNTRIES = {
    "DZA": ["Algeria"], "AGO": ["Angola"], "BEN": ["Benin"],
    "BWA": ["Botswana"], "BFA": ["Burkina Faso"], "BDI": ["Burundi"],
    "CPV": ["Cabo Verde", "Cape Verde"], "CMR": ["Cameroon"],
    "CAF": ["Central African Republic"], "TCD": ["Chad"], "COM": ["Comoros"],
    "COG": ["Republic of the Congo", "Congo-Brazzaville", "Congo"],
    "COD": ["Democratic Republic of the Congo", "DR Congo", "DRC",
            "Congo, Democratic Republic", "Congo, The Democratic Republic"],
    "CIV": ["Cote d'Ivoire", "Côte d'Ivoire", "Ivory Coast"],
    "DJI": ["Djibouti"], "EGY": ["Egypt"], "GNQ": ["Equatorial Guinea"],
    "ERI": ["Eritrea"], "SWZ": ["Eswatini", "Swaziland"], "ETH": ["Ethiopia"],
    "GAB": ["Gabon"], "GMB": ["Gambia"], "GHA": ["Ghana"], "GIN": ["Guinea"],
    "GNB": ["Guinea-Bissau"], "KEN": ["Kenya"], "LSO": ["Lesotho"],
    "LBR": ["Liberia"], "LBY": ["Libya"], "MDG": ["Madagascar"],
    "MWI": ["Malawi"], "MLI": ["Mali"], "MRT": ["Mauritania"],
    "MUS": ["Mauritius"], "MAR": ["Morocco"], "MOZ": ["Mozambique"],
    "NAM": ["Namibia"], "NER": ["Niger"], "NGA": ["Nigeria"],
    "RWA": ["Rwanda"], "STP": ["Sao Tome and Principe", "São Tomé and Príncipe"],
    "SEN": ["Senegal"], "SYC": ["Seychelles"], "SLE": ["Sierra Leone"],
    "SOM": ["Somalia"], "ZAF": ["South Africa"], "SSD": ["South Sudan"],
    "SDN": ["Sudan"], "TZA": ["Tanzania", "United Republic of Tanzania"],
    "TGO": ["Togo"], "TUN": ["Tunisia"], "UGA": ["Uganda"], "ZMB": ["Zambia"],
    "ZWE": ["Zimbabwe"], "ESH": ["Western Sahara"], "REU": ["Reunion", "Réunion"],
    "MYT": ["Mayotte"], "SHN": ["Saint Helena"],
}
AFRICAN_ISO3 = set(AFRICAN_COUNTRIES)
_AFRICAN_PLACES = ["Lake Kivu", "Lake Tanganyika", "Lake Victoria", "Lake Malawi",
                   "Lake Nyasa", "Lake Albert", "Lake Edward", "Lake Turkana"]
_NAMES = sorted({n for names in AFRICAN_COUNTRIES.values() for n in names}
                | set(_AFRICAN_PLACES), key=len, reverse=True)
_AFRICA_RE = re.compile(r"\b(" + "|".join(re.escape(n) for n in _NAMES) + r")\b",
                        re.IGNORECASE)
# "Guinea" must not match "Papua New Guinea"
_NOT_AFRICA_RE = re.compile(r"papua new guinea", re.IGNORECASE)


def african_by_text(text) -> bool:
    """True if a country/place text names an African country or lake."""
    if not isinstance(text, str) or not text.strip():
        return False
    cleaned = _NOT_AFRICA_RE.sub("", text)
    return bool(_AFRICA_RE.search(cleaned))


def african_by_iso3(codes) -> bool:
    """True if any ISO3 code in 'RWA;COD' style text is African."""
    if not isinstance(codes, str):
        return False
    return any(c.strip().upper() in AFRICAN_ISO3 for c in re.split(r"[;,\s]+", codes))


# 2) by position: a simplified outline of the continent (lon, lat).
# Accurate to roughly 50-100 km; used when the feed gives no country
# (for example an earthquake under a lake or just off the coast).
AFRICA_OUTLINE = [
    (-5.9, 35.8), (-1.9, 35.1), (3.0, 36.8), (10.3, 37.3), (11.1, 33.2),
    (15.0, 32.4), (19.5, 30.3), (20.1, 32.1), (25.0, 31.6), (29.9, 31.2),
    (32.3, 31.3), (34.2, 31.3), (34.9, 29.5), (34.3, 27.8), (35.6, 23.9),
    (37.2, 21.0), (38.5, 18.0), (39.7, 15.6), (41.7, 13.9), (43.3, 12.5),
    (43.1, 11.6), (44.5, 10.4), (51.3, 11.8), (51.1, 10.4), (49.8, 7.5),
    (48.0, 4.5), (45.3, 2.0), (42.5, -0.5), (40.9, -2.2), (39.7, -4.1),
    (39.3, -6.8), (40.4, -10.5), (40.6, -15.5), (36.9, -17.9), (34.8, -19.8),
    (35.5, -23.9), (32.9, -25.9), (31.0, -29.9), (25.6, -34.0), (20.0, -34.8),
    (18.4, -34.4), (17.9, -31.5), (16.5, -28.6), (14.5, -22.9), (11.8, -17.3),
    (13.2, -8.8), (12.3, -6.1), (9.5, 0.4), (9.7, 4.0), (8.5, 4.5),
    (6.0, 4.3), (3.4, 6.4), (-0.2, 5.5), (-4.0, 5.3), (-7.5, 4.4),
    (-10.8, 6.3), (-13.2, 8.5), (-16.8, 12.4), (-17.5, 14.7), (-16.5, 19.9),
    (-17.1, 20.8), (-16.9, 22.0), (-14.5, 26.1), (-13.2, 27.7), (-9.6, 30.4),
    (-9.8, 31.5), (-6.8, 34.0),
]
MADAGASCAR_OUTLINE = [
    (49.3, -11.9), (50.5, -15.5), (49.4, -17.8), (47.1, -25.0), (45.1, -25.6),
    (43.7, -23.4), (44.2, -20.0), (44.3, -16.5), (46.3, -15.7), (48.3, -13.4),
]
AFRICA_POLYGONS = [AFRICA_OUTLINE, MADAGASCAR_OUTLINE]


def _point_in_polygon(lon: float, lat: float, poly) -> bool:
    """Ray casting: count how many polygon edges a ray to the east crosses.
    An odd number of crossings means the point is inside."""
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > lat) != (y2 > lat):
            x_cross = x1 + (lat - y1) * (x2 - x1) / (y2 - y1)
            if lon < x_cross:
                inside = not inside
    return inside


def african_by_position(lat, lon) -> bool:
    if not valid_coordinates(lat, lon):
        return False
    return any(_point_in_polygon(float(lon), float(lat), p) for p in AFRICA_POLYGONS)


def is_in_africa(lat, lon, countries=None, iso3=None) -> bool:
    """Country code first, then country name, then the outline."""
    return (african_by_iso3(iso3) or african_by_text(countries)
            or african_by_position(lat, lon))
