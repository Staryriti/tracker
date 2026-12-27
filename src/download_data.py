import requests
import json

#ISS NORAD Catalog ID
ISS_NORAD_ID = 25544

url = f"https://celestrak.org/NORAD/elements/gp.php?CATNR={ISS_NORAD_ID}&FORMAT=JSON"
 
response = requests.get(url)

print("HTTP Status Code:", response.status_code)

if response.status_code == 200:
    data = response.json()
    
    print("\nNumber of TLEs retrieved:", len(data))
    
    print("\nFirst TLE retrieved:")
    print(json.dumps(data[0], indent=4))
    
else:
    print("Failed to retrieve TLE data. Please check the URL or your internet connection.")
    