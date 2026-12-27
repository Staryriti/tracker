import requests
from io import StringIO
from datetime import datetime, timezone

from sgp4.api import Satrec, jday
from sgp4 import omm

from skyfield.api import load,wgs84, EarthSatellite 

#ISS NORAD Catalog ID
ISS_NORAD_ID = 25544

#Step 1:Download current ISS orbital data
url = f"https://celestrak.org/NORAD/elements/gp.php?CATNR=25544&FORMAT=CSV"


response = requests.get(url,timeout=20)
response.raise_for_status()

print("Orbital data download successfully")

#Step 2:Parse the CSV and create the satellite object
records = list(omm.parse_csv(StringIO(response.text)))

if not records:
    raise ValueError("No orbital records were returned.")
    
satellite =Satrec()
omm.initialize(satellite, records[0])

print("Name:", records[0]["OBJECT_NAME"])
print("Satellite:",satellite.satnum)

#Step 3:Get Current UTC time
now = datetime.now(timezone.utc)

#Step 4:Convert time to Julian date
jd, fr = jday(
    now.year,
    now.month,
    now.day,
    now.hour,
    now.minute,
    now.second + now.microsecond / 1_000_000,

)

#Step 5:Propagate the satellite's position and velocity using sgp4
error,position,velocity = satellite.sgp4(jd,fr)

print("\n===================================")
print("ISS ORBIT POSITION")
print("=====================================")

print("\nUTC time:",now.isoformat())

if error == 0:
    
    print("\n Position (TEME coordinates,km):")
    print(f"X = {position[0]:.3f}")
    print(f"Y = {position[1]:.3f}")
    print(f"Z = {position[2]:.3f}")
    
    print("\nVelocity (km/s):")
    print(f"Vx = {velocity[0]:.6f}")
    print(f"Vy = {velocity[1]:.6f}")
    print(f"Vz = {velocity[2]:.6f}")
    
    speed = sum (v*v for v in velocity) ** 0.5
    print(f"\nTotal orbital speed = {speed:.3f} km/s")
else:
    print("\nSGP4 error code:", error)
    
#Step 6:Convert to laltitude/longitude/altitude
ts = load.timescale()
sat = EarthSatellite.from_satrec(satellite, ts)

t = ts.from_datetime(now)
sub = wgs84.subpoint_of(sat.at(t))

print("\n============================================")
print("ISS GROUND POSITION")
print("==============================================")
print(f"Latitude: {sub.latitude.degrees:.6f} degrees")
print(f"Longitude: {sub.longitude.degrees:.6f} degrees")
print(f"Altitude: {sub.elevation.km:.6f} km")
print(f"Map: https://www.google.com/maps?q={sub.latitude.degrees:.4f},{sub.longitude.degrees:.4f}")
