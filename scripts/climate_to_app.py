#!/usr/bin/env python3
"""Load the Pi's tent climate (private repo kc1fqa/s2s-climate, climate.json) into Seed to Stash.
  climate_to_app.py paths climate.json               print the app documents to read first, one per line
  climate_to_app.py build climate.json OUTDIR FILES  FILES are the files db_get saved (as_file) for those documents
                                                     prints [{op, path, file_path, ifVersion?}] for db_write_files
Covers the last DAYS days. The Pi's hours win; hours it doesn't have keep what the app holds.
env day = [tAvg,tLo,tHi,rhAvg,rhLo,rhHi,vpdAvg,co2], envh hour = [t,rh], room hour = [t,rh,co2]."""
import json, math, sys
from pathlib import Path
BASE = "data/users/u_CdsNX_0Pay4npL3isTXUIQ/core/"
TENTS = {"3x3": "mwmpv0j7imqg", "4x2": "mwmpv0j75e3a", "nursery": "mwmpv0j7xwh3"}
DAYS = 5
def vpd(t, rh):
    c = (t - 32) * 5 / 9
    return 0.6108 * math.exp(17.27 * c / (c + 237.3)) * (1 - rh / 100)
mode, src = sys.argv[1], json.load(open(sys.argv[2]))
mon = lambda d: d[:4] + d[5:7]
want = {}
for pl, o in src["places"].items():
    for d in sorted(o["d"])[-DAYS:]:
        if pl in TENTS:
            want.setdefault(f"env/{TENTS[pl]}", []).append((pl, d))
            want.setdefault(f"envh/{TENTS[pl]}_{mon(d)}", []).append((pl, d))
        elif pl == "room":
            want.setdefault(f"room/{mon(d)}", []).append((pl, d))
if mode == "paths":
    print("\n".join(BASE + k for k in want)); sys.exit()
outdir = Path(sys.argv[3]).resolve(); outdir.mkdir(parents=True, exist_ok=True)
have = {}
for f in sys.argv[4:]:
    for line in open(f, encoding="utf-8"):
        line = line.strip()
        if line.startswith("{"):
            o = json.loads(line)
            if "id" in o and isinstance(o.get("data"), dict):
                have[o["id"]] = o
mean = lambda v: sum(v) / len(v)
def hours(pl, d, room=False):
    key = mon(d) if room else f"{TENTS[pl]}_{mon(d)}"
    old = ((have.get(key) or {}).get("data", {}).get("d") or {}).get(d) or [0] * 24
    new = src["places"][pl]["d"][d]
    return [([n[0], round(n[1]), n[3]] if room else [n[0], n[1]]) if n else (o or 0) for n, o in zip(new, old)], old, new
ops = []
for k, L in want.items():
    kind, id_ = k.split("/"); D = {}
    for pl, d in L:
        H, old, new = hours(pl, d, kind == "room")
        if kind != "env":
            D[d] = H; continue
        got, N = [h for h in H if h], [n for n in new if n]
        lo_t, hi_t, lo_h, hi_h = min(n[4] for n in N), max(n[5] for n in N), min(n[6] for n in N), max(n[7] for n in N)
        was = ((have.get(id_) or {}).get("data", {}).get("d") or {}).get(d)
        if was and any(o and not n for o, n in zip(old, new)):   # part of the day came from somewhere else
            lo_t, hi_t, lo_h, hi_h = min(lo_t, was[1]), max(hi_t, was[2]), min(lo_h, was[4]), max(hi_h, was[5])
        V = [n[2] if n else vpd(*h[:2]) for h, n in zip(H, new) if h]
        D[d] = [round(mean([h[0] for h in got]), 1), lo_t, hi_t, round(mean([h[1] for h in got]), 1), lo_h, hi_h, round(mean(V), 2), was[7] if was and len(was) > 7 else None]
    f = outdir / (k.replace("/", "_") + ".json"); f.write_text(json.dumps({"d": D}, separators=(",", ":")))
    op = {"op": "merge", "path": BASE + k, "file_path": str(f)}
    if id_ in have: op["ifVersion"] = have[id_]["version"]
    ops.append(op)
print(json.dumps(ops, indent=1))
