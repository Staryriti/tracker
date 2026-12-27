import math
import time
from io import StringIO
from pathlib import Path
from datetime import datetime, timedelta, timezone

import numpy as np
import requests
import folium
import streamlit as st
from streamlit_folium import st_folium
from sgp4.api import Satrec
from sgp4 import omm
from skyfield.api import load, wgs84, EarthSatellite

# ---------------- Settings you can change ----------------
HOME_NAME = "Thane"
HOME_LAT, HOME_LON = 19.2183, 72.9781
REFRESH_SECONDS = 5
SEARCH_DAYS = 10
IST = timezone(timedelta(hours=5, minutes=30))

# CelesTrak publishes new orbit data about every 2 hours, so asking more
# often adds no precision and can get your downloads refused.
MIN_REFETCH_SECONDS = 7200
CACHE_DIR = Path("orbit_cache")
CACHE_DIR.mkdir(exist_ok=True)

SATELLITES = {
    "ISS (ZARYA)": 25544,
    "Tiangong (CSS)": 48274,
    "Hubble Space Telescope": 20580,
    "Custom NORAD ID": None,
}
# ----------------------------------------------------------

st.set_page_config(page_title="Precise Satellite Tracker", page_icon=":satellite:", layout="wide")


@st.cache_resource
def get_timescale():
    return load.timescale()


@st.cache_resource
def get_ephemeris():
    return load("de421.bsp")


# ---------- Orbit data: CelesTrak, then a backup source, then saved copy ----------

def sat_from_csv(text, ts):
    records = list(omm.parse_csv(StringIO(text)))
    if not records:
        raise ValueError("No orbital records in the data.")
    satrec = Satrec()
    omm.initialize(satrec, records[0])
    sat = EarthSatellite.from_satrec(satrec, ts)
    epoch = datetime.fromisoformat(records[0]["EPOCH"]).replace(tzinfo=timezone.utc)
    return sat, epoch, records[0]["OBJECT_NAME"]


def sat_from_tle(text, ts):
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) >= 3:
        name, line1, line2 = lines[0], lines[1], lines[2]
    elif len(lines) == 2:
        name, line1, line2 = "ISS (ZARYA)", lines[0], lines[1]
    else:
        raise ValueError("Not a valid TLE.")
    if not (line1.startswith("1 ") and line2.startswith("2 ")):
        raise ValueError("Not a valid TLE.")
    sat = EarthSatellite(line1, line2, name, ts)
    return sat, sat.epoch.utc_datetime(), name


def load_orbit(norad_id, ts):
    """Return (satellite, epoch, name, source).
    Order: fresh saved copy -> CelesTrak -> wheretheiss.at (ISS only) -> older saved copy."""
    csv_file = CACHE_DIR / f"{norad_id}.csv"
    tle_file = CACHE_DIR / f"{norad_id}.tle"

    # 1. A saved copy younger than 2 hours is as fresh as a new download
    for path, builder in ((csv_file, sat_from_csv), (tle_file, sat_from_tle)):
        if path.exists() and time.time() - path.stat().st_mtime < MIN_REFETCH_SECONDS:
            try:
                return (*builder(path.read_text(), ts), "saved copy (under 2 h old)")
            except Exception:
                pass

    # 2. CelesTrak
    try:
        url = f"https://celestrak.org/NORAD/elements/gp.php?CATNR={norad_id}&FORMAT=CSV"
        response = requests.get(url, timeout=10)
        response.raise_for_status()
        text = response.text
        if not text.lstrip().startswith("OBJECT_NAME"):
            raise ValueError(text.strip()[:120] or "empty reply")
        result = sat_from_csv(text, ts)
        csv_file.write_text(text)
        return (*result, "CelesTrak")
    except Exception:
        pass

    # 3. Backup source for the ISS
    if norad_id == 25544:
        try:
            response = requests.get(
                "https://api.wheretheiss.at/v1/satellites/25544/tles?format=text",
                timeout=10,
            )
            response.raise_for_status()
            result = sat_from_tle(response.text, ts)
            tle_file.write_text(response.text)
            return (*result, "wheretheiss.at (backup source)")
        except Exception:
            pass

    # 4. Any older saved copy
    for path, builder in ((csv_file, sat_from_csv), (tle_file, sat_from_tle)):
        if path.exists():
            try:
                return (*builder(path.read_text(), ts), "older saved copy")
            except Exception:
                pass

    raise ValueError(
        f"Could not get orbit data for NORAD ID {norad_id}. "
        "CelesTrak did not answer and no saved copy exists."
    )


@st.cache_resource(ttl=600)
def get_satellite(norad_id):
    return load_orbit(norad_id, get_timescale())


@st.cache_data(ttl=4)
def get_reference_position():
    """Live ISS position from wheretheiss.at, used only as a cross-check."""
    response = requests.get("https://api.wheretheiss.at/v1/satellites/25544", timeout=5)
    response.raise_for_status()
    d = response.json()
    return {"lat": d["latitude"], "lon": d["longitude"], "time": d["timestamp"]}


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = p2 - p1
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def compass(deg):
    names = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return names[int((deg + 22.5) // 45) % 8]


@st.cache_data(ttl=900)
def get_visible_passes(norad_id):
    ts = get_timescale()
    sat, _, _, _ = get_satellite(norad_id)
    eph = get_ephemeris()
    home = wgs84.latlon(HOME_LAT, HOME_LON)
    observer = eph["earth"] + home

    now = datetime.now(timezone.utc)
    t0 = ts.from_datetime(now)
    t1 = ts.from_datetime(now + timedelta(days=SEARCH_DAYS))
    times, events = sat.find_events(home, t0, t1, altitude_degrees=10.0)

    passes, cur = [], {}
    for t, e in zip(times, events):
        cur[e] = t
        if e == 2:
            passes.append(cur)
            cur = {}

    visible = []
    for p in passes:
        if 0 not in p or 1 not in p or 2 not in p:
            continue
        peak = p[1]
        alt, az, _ = (sat - home).at(peak).altaz()
        sun_alt, _, _ = observer.at(peak).observe(eph["sun"]).apparent().altaz()
        if (sun_alt.degrees < -6
                and sat.at(peak).is_sunlit(eph)
                and alt.degrees >= 20):
            visible.append({
                "rise": p[0].utc_datetime(),
                "peak": peak.utc_datetime(),
                "set": p[2].utc_datetime(),
                "max_alt": float(alt.degrees),
                "az": float(az.degrees),
            })
    return visible


@st.fragment(run_every=REFRESH_SECONDS)
def live_view(norad_id, name):
    ts = get_timescale()
    sat, epoch, _, _ = get_satellite(norad_id)

    now = datetime.now(timezone.utc)
    geo = sat.at(ts.from_datetime(now))
    sub = wgs84.subpoint_of(geo)
    lat_now, lon_now = sub.latitude.degrees, sub.longitude.degrees
    speed = float(np.linalg.norm(geo.velocity.km_per_s))

    # Countdown to the next visible pass
    visible = get_visible_passes(norad_id)
    upcoming = [v for v in visible if v["set"] > now]
    if upcoming:
        wait = upcoming[0]["rise"] - now
        if wait.total_seconds() <= 0:
            countdown = "In progress now!"
        else:
            hours, rem = divmod(int(wait.total_seconds()), 3600)
            countdown = f"{hours} h {rem // 60} min"
    else:
        countdown = "None found"

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Latitude", f"{lat_now:.3f}°")
    c2.metric("Longitude", f"{lon_now:.3f}°")
    c3.metric("Altitude / speed", f"{sub.elevation.km:.1f} km / {speed:.2f} km/s")
    c4.metric(f"Next visible pass over {HOME_NAME}", countdown)

    # How old is the orbit data? Older data means a less precise position.
    age_h = (now - epoch).total_seconds() / 3600
    if age_h > 48:
        st.warning(f"Orbit data is {age_h / 24:.1f} days old, so the position may be off by several km.")
    else:
        st.caption(f"Orbit data age: {age_h:.1f} h (epoch {epoch:%Y-%m-%d %H:%M} UTC)")

    # Cross-check against a live source (ISS only)
    if norad_id == 25544:
        try:
            ref = get_reference_position()
            ref_time = datetime.fromtimestamp(ref["time"], timezone.utc)
            mine = wgs84.subpoint_of(sat.at(ts.from_datetime(ref_time)))
            diff = haversine_km(mine.latitude.degrees, mine.longitude.degrees,
                                ref["lat"], ref["lon"])
            st.caption(f"Cross-check with wheretheiss.at at the same instant: "
                       f"difference {diff:.1f} km")
        except Exception:
            st.caption("Cross-check unavailable right now.")

    # Track: 45 minutes behind and 45 minutes ahead
    minutes = np.arange(-45, 46)
    times = ts.utc(now.year, now.month, now.day, now.hour,
                   now.minute + minutes, now.second)
    track = wgs84.subpoint_of(sat.at(times))
    lats, lons = track.latitude.degrees, track.longitude.degrees

    segments, current = [], [(lats[0], lons[0])]
    for i in range(1, len(lats)):
        if abs(lons[i] - lons[i - 1]) > 180:
            segments.append(current)
            current = []
        current.append((lats[i], lons[i]))
    segments.append(current)

    m = folium.Map(
        location=[lat_now, lon_now],
        zoom_start=3,
        world_copy_jump=True,
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Esri, Maxar, Earthstar Geographics",
    )
    for seg in segments:
        folium.PolyLine(seg, color="red", weight=2, opacity=0.8).add_to(m)

    folium.Marker(
        [lat_now, lon_now],
        tooltip=name,
        icon=folium.Icon(color="red", icon="rocket", prefix="fa"),
    ).add_to(m)
    folium.Marker(
        [HOME_LAT, HOME_LON],
        tooltip=HOME_NAME,
        icon=folium.Icon(color="blue", icon="home", prefix="fa"),
    ).add_to(m)

    st_folium(m, height=520, use_container_width=True,
              returned_objects=[], key=f"map_{norad_id}")
    st.caption(f"Last update: {now.astimezone(IST):%H:%M:%S} IST "
               f"(refreshes every {REFRESH_SECONDS} s)")


# ---------------- Page layout (no indent!) ----------------
st.sidebar.header("Choose a satellite")
choice = st.sidebar.selectbox("Satellite", list(SATELLITES))

if SATELLITES[choice] is None:
    norad_id = int(st.sidebar.number_input("NORAD ID", min_value=1, value=25544, step=1))
else:
    norad_id = SATELLITES[choice]

try:
    sat, epoch, name, source = get_satellite(norad_id)
except Exception as err:
    st.error(f"Could not load satellite {norad_id}: {err}")
    st.stop()

st.title(f"{name} live tracker")
st.sidebar.caption(f"NORAD ID {norad_id}. Orbit data from: {source}")

st.sidebar.header(f"Visible passes over {HOME_NAME}")
passes = get_visible_passes(norad_id)
if not passes:
    st.sidebar.write("None found in the search window.")
for v in passes[:6]:
    rise = v["rise"].astimezone(IST)
    end = v["set"].astimezone(IST)
    st.sidebar.markdown(
        f"**{rise:%a %d %b}**  \n"
        f"{rise:%H:%M} to {end:%H:%M} IST  \n"
        f"max {v['max_alt']:.0f}°, look towards {compass(v['az'])}"
    )

live_view(norad_id, name)
