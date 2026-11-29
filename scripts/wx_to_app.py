#!/usr/bin/env python3
"""Turn weather/windsor.json (wx-data branch) into Seed to Stash merge payloads.
Usage: wx_to_app.py windsor.json [days]   -> prints {"wx/<yyyymm>": {"d": {...}}, ...}
Only the last N days (default 4). Temps rounded to whole °F."""
import json, sys
src = json.load(open(sys.argv[1]))
days = int(sys.argv[2]) if len(sys.argv) > 2 else 4
out = {}
for date in sorted(src.get('d', {}))[-days:]:
    hrs = [[round(h[0]), round(h[1])] if h else 0 for h in src['d'][date]]
    out.setdefault('wx/' + date[:4] + date[5:7], {'d': {}})['d'][date] = hrs
print(json.dumps(out, separators=(',', ':')))
