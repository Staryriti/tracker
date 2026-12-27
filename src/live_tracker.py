from io import StringIO
from datetime import datetime, timedelta, timezone

import numpy as np
import requests
import folium
import streamlit as st
from streamlit_folium import st_folium
from sgp4.api import Satrec
from sgp4 import omm
from skyfield.api import load, wgs84, EarthSatellite
from pathlib import Path
import plotly.graph_objects as go

#---------------settings you can change----------------#
ISS_NORAD_ID = 25544
HOME_NAME = "Thane"
HOME_LAT, HOME_LON = 19.2183, 72.9781
REFRESH_SECONDS = 5
SEARCH_DAYS = 10
IST = timezone(timedelta(hours=5, minutes=30))

st.set_page_config(page_title="ISS Tracker", page_icon=":satellite:", layout="wide")

@st.cache_resource
def get_timescale():
    return load.timescale()

@st.cache_resource
def get_ephemeris():
    return load("de421.bsp")

CACHE_FILE = Path(__file__).with_name("iss_orbit.csv")
@st.cache_resource(ttl=3600,show_spinner=False)

def get_satellite():
    url = f"https://celestrak.org/NORAD/elements/gp.php?CATNR={ISS_NORAD_ID}&FORMAT=CSV"
    
    csv_text = None
    #First try downloading fresh orbital data
    try:
        response = requests.get(url, timeout=20,headers={"User-Agent": "ISS Tracker/1.0"})
        response.raise_for_status()
        csv_text = response.text
        
        #Save successful download to locally
        CACHE_FILE.write_text(csv_text,encoding="utf-8")
        
    except requests.exceptions.RequestException as e:
        st.warning(
            f"CelesTrak unavailable. Using saved orbital data. ({e})"
        )
        
        #Use previously saved orbital data
        if CACHE_FILE.exists():
            csv_text = CACHE_FILE.read_text(encoding="utf-8")
        
        else:
            return None, None
        
    try:
        records = list(
            omm.parse_csv(StringIO(csv_text))
        ) 
        
        if not records:
            return None, None
        
        satrec = Satrec()
        omm.initialize(satrec, records[0])
        
        sat = EarthSatellite.from_satrec(satrec, get_timescale())
        return sat, records[0]["EPOCH"]
      
    except Exception as e:
        st.error(f"Unable to process ISS orbital data: {e}")
        return None, None
        
def compass(deg):
    names = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return names[int((deg + 22.5) // 45) % 8]

def create_3d_earth(lat_now, lon_now, altitude, lats, lons):
   
   #Create Earth Sphere
   u=np.linspace(0,2*np.pi,100)
   v=np.linspace(0,np.pi, 60)
   
@st.cache_data(ttl=900)
def get_visible_passes():
    ts = get_timescale()
    sat,_ = get_satellite()
    
    if sat is None:
        return[]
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
        
        alt, az, _=(sat - home).at(peak).altaz()
        sun_alt, _,_ = observer.at(peak).observe(eph["sun"]).apparent().altaz()
       
        if(
                sun_alt.degrees < -6
                and sat.at(peak).is_sunlit(eph)
                and alt.degrees >= 20
        ):
                visible.append({
                    "rise": p[0].utc_datetime(),
                    "peak": peak.utc_datetime(),
                    "set": p[2].utc_datetime(),
                    "max_alt": float(alt.degrees),
                    "az": float(az.degrees),
        })
      
    return visible
       
@st.fragment(run_every=REFRESH_SECONDS)
def live_view():
    ts=get_timescale()
    sat,_ = get_satellite()
    
    if sat is None:
        st.warning("ISS position temporarily unavailable.")
        return
    
    now = datetime.now(timezone.utc)
    geo=sat.at(ts.from_datetime(now))
    position=wgs84.geographic_position_of(geo)
    
    lat_now = position.latitude.degrees
    lon_now = position.longitude.degrees
    altitude = position.elevation.km
    
    speed=float(np.linalg.norm(geo.velocity.km_per_s))
    
    #Countdown to the next visible pass
    visible=get_visible_passes()
    upcoming=sorted(
    [v for v in visible if v["set"]>now],
    key=lambda v: v["rise"]
    )
    
    if upcoming:
        wait=upcoming[0]["rise"]-now
        if wait.total_seconds()<=0:
            countdown="In progess now!"
        else:
            hours,rem=divmod(int(wait.total_seconds()),3600)
            countdown=f"{hours} h {rem//60} min"
            
    else:
        countdown="None found"
        
    c1,c2,c3,c4,c5=st.columns(5)
    c1.metric("Latitude", f"{lat_now:.2f}°")
    c2.metric("Longitude", f"{lon_now:.2f}°")
    c3.metric("Altitude", f"{altitude:.1f} km")
    c4.metric("Orbital speed", f"{speed*3600:.0f} km/h")
    c5.metric("ISS visibility", countdown)
    
    #Track:45 minutes behind and 45 minutes ahead
    minutes=np.arange(-45,46)
    times=ts.utc(now.year, now.month, now.day, now.hour, now.minute + minutes, now.second)
    track=wgs84.subpoint_of(sat.at(times))
    lats,lons=track.latitude.degrees, track.longitude.degrees
    
    segments, current=[], [(lats[0], lons[0])]
    for i in range(1, len(lats)):
        if abs(lons[i]-lons[i-1])>180:
            segments.append(current)
            current=[]
        current.append((lats[i], lons[i]))
    segments.append(current)
    
    m=folium.Map(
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
        tooltip=(
            f"ISS LIVE POSITION<br>"
            f"Latitude: {lat_now:.3f}°<br>"
            f"Longitude: {lon_now:.3f}°<br>"
            f"Altitude: {altitude:.1f} km<br>"
            f"Speed: {speed*3600:.0f} km/h"
        ),
        icon=folium.Icon(color="red", icon="satellite", prefix="fa"),
    ).add_to(m)

    st_folium(m, height=520, use_container_width=True,
              returned_objects=[],key="iss_map")
    st.caption(f"Last update: {now.astimezone(IST):%H:%M:%S} IST"
               f"(refreshes every {REFRESH_SECONDS} s)")
    
#-----------Page layout----------------
    
st.title("ISS live tracker")
    

sat,epoch=get_satellite()

if sat is None:
    print("Unable to fetch ISS orbital data.")
    print("Please try again later.")
    st.warning("ISS data temporarily unavailable.")
    st.stop()
    
st.sidebar.header(f"Visible passes over {HOME_NAME}")
st.sidebar.caption(f"Orbital data epoch: {epoch}")
    
passes=get_visible_passes()
if not passes:
    st.sidebar.write("None found in the search window.")
for v in passes[:6]:
    rise=v["rise"].astimezone(IST)
    end=v["set"].astimezone(IST)
    st.sidebar.markdown(
        f"**{rise:%a %d %b}** \n"
        f"{rise:%H:%M} - {end:%H:%M} IST  \n"
        f"max {v['max_alt']:.0f}° , "
        f"look towards {compass(v['az'])}"
        )
        
live_view()