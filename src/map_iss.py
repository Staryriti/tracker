import requests
import numpy as np
import folium
import webbrowser
from io import StringIO
from datetime import datetime, timezone

from sgp4.api import Satrec
from sgp4 import omm
from skyfield.api import load, wgs84, EarthSatellite

ISS_NORAD_ID = 25544

#1. Download orbital data (once)
url = f"https://celestrak.org/NORAD/elements/gp.php?CATNR={ISS_NORAD_ID}&FORMAT=CSV"
response = requests.get(url, timeout=20)
response.raise_for_status()

records = list(omm.parse_csv(StringIO(response.text)))
satrec = Satrec()
omm.initialize(satrec,records[0])

#2.Build a Skyfield satellite 
ts = load.timescale()
sat = EarthSatellite.from_satrec(satrec, ts)

#3.Current position
now = datetime.now(timezone.utc)
here = wgs84.subpoint_of(sat.at(ts.from_datetime(now)))
lat_now, lon_now = here.latitude.degrees, here.longitude.degrees

#4.Ground track for the next 90 minutes (one point per minute)
minutes = np.arange(0, 91)
times = ts.utc(now.year,now.month,now.day,now.hour,now.minute + minutes)
track = wgs84.subpoint_of(sat.at(times))
lats  = track.latitude.degrees
lons = track.longitude.degrees

#5.Slpit the line where it crosses the 180 deg meridian, so it doesn't draw a straight line across the whole map
segments, current = [], [(lats[0], lons[0])]
for i in range(1, len(lats)):
    if abs(lons[i]-lons[i-1]) > 180:
        segments.append(current)
        current = []
    current.append([lats[i],lons[i]])
segments.append(current)

#6.Draw the map
m = folium.Map(
    location=[lat_now,lon_now],
    zoom_start=3,
    world_copy_jump=True,
    tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    attr="Esri, Maxar, Earthstar Geographics",
)

for seg in segments:
    folium.PolyLine(seg, color="red", weight=2, opacity=0.8).add_to(m)
    
folium.Marker(
    [lat_now, lon_now],
    tooltip="ISS now",
    popup=f"{lat_now:.2f}, {lon_now:.2f}<br>{now:%Y-%m-%d %H:%M:%S} UTC",
    icon=folium.Icon(color="red", icon="star"),
    
).add_to(m)

#Mark your own location (Thane)
folium.Marker([19.2183, 72.9781],tooltip="Thane",
             icon=folium.Icon(color="blue")).add_to(m)

m.save("iss_map.html")
print(f"ISS now: lat {lat_now:.3f}, lon {lon_now:.3f}")
print("Saved iss_map.html")
webbrowser.open("iss_map.html")
