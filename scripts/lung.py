#!/usr/bin/env python3
"""Log Ed's lung room (Govee Smart CO2 Monitor, H5140) for Seed to Stash.
Runs every 15 minutes in GitHub Actions (.github/workflows/lung.yml) and keeps
hourly averages in <data>/room/lung.json on the room-data branch:
  {"loc": "Lung room", "updated": iso, "d": {date: [24 x [temp_f, rh, co2] | 0]},
   "n": {date: [24 counts]}}
The Govee API only gives the current reading, so history starts when this does.
The first run also loads the Nov 7-16 minute log from assets/hg/bloom1_room.csv.
Secret: GOVEE_API_KEY. Standard library only.
"""
import csv, json, os, sys, uuid, urllib.request
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/New_York")
DATA = Path(sys.argv[1] if len(sys.argv) > 1 else "data") / "room"
SITE = Path(sys.argv[2] if len(sys.argv) > 2 else "site")
NAMES = ("Smart CO₂ Monitor", "Smart CO2 Monitor", "Lung room")
SKUS = ("H5140",)
HOST = "https://openapi.api.govee.com"


def http(method, url, key, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Govee-API-Key": key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def add(store, when, t, rh, co2):
    d, h = when.strftime("%Y-%m-%d"), when.hour
    day = store["d"].setdefault(d, [0] * 24)
    cnt = store["n"].setdefault(d, [0] * 24)
    k = cnt[h]
    old = day[h] if day[h] else [t, rh, co2]
    new = [(old[0] * k + t) / (k + 1), (old[1] * k + rh) / (k + 1)]
    if co2 is not None:
        oc = old[2] if old[2] is not None else co2
        new.append((oc * k + co2) / (k + 1))
    else:
        new.append(old[2] if len(old) > 2 else None)
    day[h] = [round(new[0], 1), round(new[1], 1), None if new[2] is None else round(new[2])]
    cnt[h] = k + 1


def backfill(store):
    f = SITE / "assets/hg/bloom1_room.csv"
    if not f.exists():
        return 0
    n = 0
    with f.open() as fh:
        for r in csv.DictReader(fh):
            try:
                when = datetime.strptime(r["time"], "%Y-%m-%d %H:%M")
                add(store, when, float(r["temp_f"]), float(r["rh"]), float(r["co2"]) if r.get("co2") else None)
                n += 1
            except (ValueError, KeyError):
                pass
    return n


def read(key):
    devs = http("GET", HOST + "/router/api/v1/user/devices", key)
    if devs.get("code") != 200:
        raise RuntimeError(f"device list failed: {devs.get('code')} {devs.get('message') or devs.get('msg')}")
    found = [d for d in devs.get("data") or [] if d.get("deviceName") in NAMES or d.get("sku") in SKUS]
    if not found:
        names = [f"{d.get('deviceName')} ({d.get('sku')})" for d in devs.get("data") or []]
        raise RuntimeError("lung room monitor not found; devices: " + ", ".join(names))
    d = found[0]
    st = http("POST", HOST + "/router/api/v1/device/state", key,
              {"requestId": str(uuid.uuid4()), "payload": {"sku": d["sku"], "device": d["device"]}})
    vals = {}
    for c in (st.get("payload") or {}).get("capabilities") or []:
        v = (c.get("state") or {}).get("value")
        if isinstance(v, dict):
            v = next((x for x in v.values() if isinstance(x, (int, float))), None)
        if isinstance(v, (int, float)):
            vals[c.get("instance")] = float(v)
    t, h = vals.get("sensorTemperature"), vals.get("sensorHumidity")
    if t is None or h is None:
        caps = [c.get("instance") for c in d.get("capabilities") or []]
        raw = json.dumps((st.get("payload") or {}).get("capabilities"))[:600]
        raise RuntimeError(f"no reading from {d.get('deviceName')} {d.get('sku')}; listed {caps}; state {raw}")
    t = t * 9 / 5 + 32 if t < 45 else t      # most models report °F, a few °C
    return d, t, h, vals.get("carbonDioxideConcentration")


def main():
    DATA.mkdir(parents=True, exist_ok=True)
    f, sf = DATA / "lung.json", DATA / "status.json"
    store = json.loads(f.read_text()) if f.exists() else {"loc": "Lung room", "d": {}, "n": {}}
    status = {"ran": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if not store["d"]:
        status["backfilled_rows"] = backfill(store)
    key = os.environ.get("GOVEE_API_KEY", "").strip()
    try:
        if not key:
            raise RuntimeError("GOVEE_API_KEY secret is not set")
        d, t, h, co2 = read(key)
        now = datetime.now(TZ)
        add(store, now, t, h, co2)
        status.update(ok=True, device=f"{d.get('deviceName')} ({d.get('sku')})", reading=[round(t, 1), h, co2],
                      at=now.strftime("%Y-%m-%d %H:%M"))
    except Exception as e:  # keep the job green; the status file says what went wrong
        status.update(ok=False, error=str(e)[:1200])
    store["updated"] = status["ran"]
    f.write_text(json.dumps(store, separators=(",", ":")))
    sf.write_text(json.dumps(status, indent=1))
    print(json.dumps(status))


if __name__ == "__main__":
    main()
