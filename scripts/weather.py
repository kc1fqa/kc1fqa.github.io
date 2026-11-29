#!/usr/bin/env python3
"""Hourly outdoor weather near Windsor, CT 06095, for Seed to Stash.

Station: Bradley International Airport (KBDL, WMO 72508), about 4 miles from Windsor.
Sources, no keys needed:
  Iowa Environmental Mesonet ASOS archive (full history)
  NWS api.weather.gov observations (last ~7 days, fills the most recent days)
Writes weather/windsor.json in the data folder given as argv[1]:
  {"loc": ..., "updated": ..., "d": {"YYYY-MM-DD": [[tempF, rh] or 0, x24]}}   (local time)
Uses only the Python standard library.
"""
import csv, gzip, io, json, sys, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/New_York")
START = "2026-10-01"
OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "data") / "weather" / "windsor.json"
UA = {"User-Agent": "kc1fqa-seed-to-stash/1.0 (github.com/kc1fqa/kc1fqa.github.io)", "Accept": "*/*"}

def fetch(url, accept=None):
    h = dict(UA)
    if accept: h["Accept"] = accept
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=90) as r:
            return r.read()
    except Exception as e:
        print(f"fetch failed: {url}: {e}")
        return b""

acc = {}   # (local date, hour) -> [temps], [rhs]
def add(ts_utc, t_c, rh):
    if t_c is None or rh is None: return
    loc = ts_utc.astimezone(TZ)
    k = (loc.strftime("%Y-%m-%d"), loc.hour)
    a = acc.setdefault(k, [[], []]); a[0].append(t_c * 9 / 5 + 32); a[1].append(rh)

# 1) Iowa Environmental Mesonet ASOS archive (full history, UTC timestamps, °F / %)
n1 = 0
end = datetime.now(timezone.utc) + timedelta(days=1)
_prev = json.loads(OUT.read_text()).get("d", {}) if OUT.exists() else {}
full = not _prev or min(_prev) > START
start = datetime.strptime(START, "%Y-%m-%d").replace(tzinfo=timezone.utc) if full else end - timedelta(days=12)
url = ("https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?station=BDL&data=tmpf&data=relh&tz=Etc/UTC&format=onlycomma&latlon=no&missing=M&trace=T&report_type=3"
       f"&year1={start.year}&month1={start.month}&day1={start.day}&year2={end.year}&month2={end.month}&day2={end.day}")
txt = fetch(url).decode(errors="replace")
for row in csv.DictReader(io.StringIO(txt)):
    try:
        if row.get("tmpf") in (None, "M") or row.get("relh") in (None, "M"): continue
        ts = datetime.strptime(row["valid"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
        add(ts, (float(row["tmpf"]) - 32) * 5 / 9, float(row["relh"])); n1 += 1
    except (ValueError, KeyError): pass
print("iem rows", n1)

# 2) NWS observations for the last week (more current)
n2 = 0
js = fetch("https://api.weather.gov/stations/KBDL/observations?limit=500", "application/geo+json")
try:
    for f in json.loads(js or b"{}").get("features", []):
        p = f.get("properties", {})
        t = (p.get("temperature") or {}).get("value"); rh = (p.get("relativeHumidity") or {}).get("value")
        ts = datetime.fromisoformat(p["timestamp"].replace("Z", "+00:00"))
        add(ts, t, rh); n2 += 1
except Exception as e:
    print("nws parse failed:", e)
print("nws obs", n2)

old = json.loads(OUT.read_text()) if OUT.exists() else {"d": {}}
days = old.get("d", {})
today = datetime.now(TZ).strftime("%Y-%m-%d")
new = {}
for (d, h), (ts, rs) in acc.items():
    if START <= d < today:
        new.setdefault(d, [0] * 24)[h] = [round(sum(ts) / len(ts), 1), round(sum(rs) / len(rs))]
for d, hrs in new.items():
    cur = days.get(d) or [0] * 24
    days[d] = [hrs[i] or cur[i] for i in range(24)]
if not days:
    sys.exit("no weather data fetched")
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps({"loc": "Bradley Intl (KBDL), near Windsor CT 06095", "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
                           "d": dict(sorted(days.items()))}, separators=(",", ":")))
print(f"{len(days)} days, {min(days)} to {max(days)}")
