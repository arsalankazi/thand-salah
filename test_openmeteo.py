import json
import urllib.request
import urllib.parse

lat, lon = 21.35, 74.88  # Shirpur approx (verify from response)
params = {
    "latitude": lat,
    "longitude": lon,
    "hourly": "temperature_2m",
    "daily": "temperature_2m_min,temperature_2m_max",
    "timezone": "Asia/Kolkata",
    "forecast_days": 3,
}
url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(params)

req = urllib.request.Request(url, headers={"User-Agent": "thand-salah-test/1.0"})
with urllib.request.urlopen(req, timeout=30) as r:
    data = json.loads(r.read().decode("utf-8"))

print("status ok, keys:", list(data.keys()))
print("timezone:", data.get("timezone"))
print("daily dates:", data["daily"]["time"])
print("daily min:", data["daily"]["temperature_2m_min"])
print("daily max:", data["daily"]["temperature_2m_max"])
print("hourly first 6:", data["hourly"]["time"][:6], data["hourly"]["temperature_2m"][:6])