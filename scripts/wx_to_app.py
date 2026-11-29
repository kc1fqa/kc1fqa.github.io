#!/usr/bin/env python3
"""Turn weather/windsor.json (wx-data branch) or room/lung.json (room-data branch)
into Seed to Stash merge payloads.
Usage: wx_to_app.py FILE [days] [wx|room]
  prints {"<kind>/<yyyymm>": {"d": {...}}, ...} for the last N days (default 4).
Weather: whole °F and %. Lung room: [temp_f, rh, co2] with temp to 0.1 °F."""
import json, sys
src = json.load(open(sys.argv[1]))
days = int(sys.argv[2]) if len(sys.argv) > 2 else 4
kind = sys.argv[3] if len(sys.argv) > 3 else 'wx'
def cell(h):
    if not h:
        return 0
    if kind == 'room':
        return [round(h[0], 1), round(h[1]), None if len(h) < 3 or h[2] is None else round(h[2])]
    return [round(h[0]), round(h[1])]
out = {}
for date in sorted(src.get('d', {}))[-days:]:
    out.setdefault(kind + '/' + date[:4] + date[5:7], {'d': {}})['d'][date] = [cell(h) for h in src['d'][date]]
print(json.dumps(out, separators=(',', ':')))
