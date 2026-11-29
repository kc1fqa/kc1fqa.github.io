#!/usr/bin/env python3
"""Hourly outdoor weather for Windsor, CT 06095, for Seed to Stash.

Writes weather/windsor.json in the data folder given as argv[1]:
  {"loc": "...", "updated": "...", "d": {"YYYY-MM-DD": [[tempF, rh] or 0, x24]}}
Source: Open-Meteo (free, no key). Archive API for older days, forecast API's
past_days for the last week (the archive runs a few days behind).
Uses only the Python standard library.
"""
import json, sys, urllib.request, urllib.parse
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

LAT, LON, TZ = 41.8526, -72.6437, "America/New_York"
START = "2026-10-01"
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "data") / "weather" / "windsor.json"

def get(url, params):
    q = urllib.parse.urlencode(params)
    with urllib.request.urlopen(f"{url}?{q}", timeout=60) as r:
        return json.load(r)

def hours(js):
    h = js.get("hourly") or {}
    out = {}
    for t, temp, rh in zip(h.get("time", []), h.get("temperature_2m", []), h.get("relative_humidity_2m", [])):
        if temp is None or rh is None:
            continue
        d, hh = t[:10], int(t[11:13])
        out.setdefault(d, [0] * 24)[hh] = [round(temp, 1), round(rh)]
    return out

base = {"lat": LAT, "lon": LON, "timezone": TZ, "temperature_unit": "fahrenheit",
        "hourly": "temperature_2m,relative_humidity_2m"}
old = json.loads(OUT.read_text()) if OUT.exists() else {"d": {}}
days = old.get("d", {})
today = date.today()
arch_end = today - timedelta(days=6)
arch_start = START if not days else (arch_end - timedelta(days=10)).isoformat()
if arch_start <= arch_end.isoformat():
    days.update(hours(get("https://archive-api.open-meteo.com/v1/archive",
                          dict(base, start_date=arch_start, end_date=arch_end.isoformat()))))
recent = hours(get("https://api.open-meteo.com/v1/forecast", dict(base, past_days=8, forecast_days=1)))
for d, v in recent.items():
    if d >= (today - timedelta(days=8)).isoformat() and d < today.isoformat():
        days[d] = v
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps({"loc": "Windsor, CT 06095", "lat": LAT, "lon": LON,
                           "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
                           "d": dict(sorted(days.items()))}, separators=(",", ":")))
print(f"{len(days)} days, {min(days)} to {max(days)}")
