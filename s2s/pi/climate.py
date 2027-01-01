#!/usr/bin/env python3
"""Seed to Stash climate logger for a Raspberry Pi. Standard library only.

  climate.py setup    ask for the logins, test them, save them (this Pi only)
  climate.py run      one reading (cron runs this every 5 minutes), push when due
  climate.py push     send the summary to GitHub now
  climate.py status   what it last read

Reads the AC Infinity controllers (cloud API used by their app; unofficial) and the
Govee Wi-Fi sensors (official Developer API). Every reading stays in climate.db here.
Only hourly averages go to the private kc1fqa/s2s-climate repo: no logins,
no serial numbers. AC Infinity is each tent's main sensor. Govee fills hours it missed.
"""
import fcntl, getpass, json, math, os, re, sqlite3, subprocess, sys, time, uuid
import urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HOME = Path(os.environ.get("S2S_HOME", Path.home() / ".seed-to-stash"))
CONF, DB, REPO, KEY = HOME / "config.json", HOME / "climate.db", HOME / "out", HOME / "github_key"
STATE = HOME / "state.json"
TZ = ZoneInfo("America/New_York")
ACI = os.environ.get("S2S_ACI", "https://www.acinfinityserver.com")
GOVEE = os.environ.get("S2S_GOVEE", "https://openapi.api.govee.com")
REMOTE = os.environ.get("S2S_REMOTE", "git@github.com:kc1fqa/s2s-climate.git")
BRANCH = "main"
PUSH_EVERY = 30 * 60
KEEP_DAYS = 30          # days sent to GitHub; the database here keeps everything
# device name in its app (lower case) -> place
PLACES = {"bloom 3x3": "3x3", "3x3": "3x3", "bloom 1": "3x3",
          "bloom 4x2": "4x2", "4x2": "4x2", "bloom 2": "4x2",
          "veg": "nursery", "nursery": "nursery", "the nursery": "nursery", "mom tent": "nursery",
          "lung room": "room"}
LABEL = {"3x3": "3x3", "4x2": "4x2", "nursery": "The Nursery", "room": "Lung room"}
BLE_ONLY = ("H5074", "H5075")   # no Wi-Fi, so Govee's cloud only has old readings for them


class LoginError(Exception):
    pass


def http(method, url, headers=None, form=None, js=None):
    h, body = dict(headers or {}), None
    if js is not None:
        body, h["Content-Type"] = json.dumps(js).encode(), "application/json"
    elif form is not None:
        body = urllib.parse.urlencode(form).encode()
    with urllib.request.urlopen(urllib.request.Request(url, data=body, method=method, headers=h), timeout=30) as r:
        return json.loads(r.read().decode())


def load(p, default):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return default


def save(p, obj):
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, p)


def vpd(f, rh):
    c = (f - 32) * 5 / 9
    return 0.6108 * math.exp(17.27 * c / (c + 237.3)) * (1 - rh / 100)


def sane(t, h):
    return t is not None and h is not None and 20 <= t <= 130 and 0 < h <= 100


def place(name, conf):
    n = (name or "").strip().lower()
    return conf.get("places", {}).get(n) or PLACES.get(n)


# ---------- AC Infinity ----------
def aci_login(conf):
    # their server only takes the first 25 characters of the password, same as their app
    r = http("POST", ACI + "/api/user/appUserLogin", {"User-Agent": "okhttp/4.12.0"},
             {"appEmail": conf["aci_email"], "appPasswordl": conf["aci_password"][:25]})
    if r.get("code") != 200:
        raise LoginError(f"AC Infinity said no: {r.get('msg') or r.get('code')}")
    return r["data"]["appId"]


def aci_read(conf, state):
    def ask(tok):
        return http("POST", ACI + "/api/user/devInfoListAll", {"User-Agent": "okhttp/4.12.0", "token": tok}, {"userId": tok})
    tok = state.get("aci_token")
    body = ask(tok) if tok else {}
    if body.get("code") != 200:
        state.pop("aci_token", None)
        tok = aci_login(conf)
        body = ask(tok)
        if body.get("code") != 200:
            raise RuntimeError(f"AC Infinity device list failed: {body.get('msg') or body.get('code')}")
        state["aci_token"] = tok
    out = []
    for c in body.get("data") or []:
        info = c.get("deviceInfo") or {}
        online = bool(c.get("online", info.get("online", 1)))
        t, h, v = info.get("temperature"), info.get("humidity"), info.get("vpdnums")
        t = None if t is None else t / 100 * 9 / 5 + 32
        h = None if h is None else h / 100
        ok = online and sane(t, h)
        ports = []
        for p in (info.get("ports") or []) if online else []:
            name = (p.get("portName") or "").strip()
            if p.get("online") or p.get("loadState") or p.get("speak"):
                ports.append((int(p.get("port") or 0), name or f"Port {p.get('port')}", int(p.get("speak") or 0), 1 if p.get("loadState") else 0))
        out.append({"src": "aci", "name": c.get("devName") or "controller", "place": place(c.get("devName"), conf), "online": online,
                    "row": (t, h, v / 100 if v else vpd(t, h), None) if ok else None, "ports": ports})
    return out


# ---------- Govee ----------
def govee_devices(conf):
    r = http("GET", GOVEE + "/router/api/v1/user/devices", {"Govee-API-Key": conf["govee_key"]})
    if r.get("code") != 200:
        raise LoginError(f"Govee said no: {r.get('message') or r.get('msg') or r.get('code')}")
    out = []
    for d in r.get("data") or []:
        caps = {c.get("instance") for c in d.get("capabilities") or []}
        if "sensorTemperature" in caps and d.get("sku") not in BLE_ONLY:
            out.append({"sku": d["sku"], "device": d["device"], "name": d.get("deviceName") or d["sku"],
                        "place": "room" if d["sku"] == "H5140" else place(d.get("deviceName"), conf)})
    return out


def govee_read(conf, state):
    if time.time() - state.get("govee_listed", 0) > 6 * 3600 or not state.get("govee"):
        state["govee"], state["govee_listed"] = govee_devices(conf), time.time()
    out = []
    for d in state["govee"]:
        row, online = None, False
        try:
            r = http("POST", GOVEE + "/router/api/v1/device/state", {"Govee-API-Key": conf["govee_key"]},
                     js={"requestId": str(uuid.uuid4()), "payload": {"sku": d["sku"], "device": d["device"]}})
            vals = {}
            for c in (r.get("payload") or {}).get("capabilities") or []:
                v = (c.get("state") or {}).get("value")
                if isinstance(v, dict):
                    v = next((x for x in v.values() if isinstance(x, (int, float))), None)
                if isinstance(v, (int, float)):
                    vals[c.get("instance")] = v
            online = vals.get("online") is not False
            t, h = vals.get("sensorTemperature"), vals.get("sensorHumidity")
            if t is not None and t < 45:
                t = t * 9 / 5 + 32      # most models answer in °F, a few in °C
            if online and sane(t, h):
                row = (t, h, vpd(t, h), vals.get("carbonDioxideConcentration"))
        except (urllib.error.URLError, ValueError, OSError) as e:
            state.setdefault("soft", []).append(f"Govee {d['name']}: {e}")
        out.append({"src": "govee", "name": d["name"], "place": d["place"], "online": online, "row": row, "ports": []})
    return out


# ---------- store ----------
def db():
    c = sqlite3.connect(DB, timeout=30)
    c.executescript("""CREATE TABLE IF NOT EXISTS r(ts INT, place TEXT, src TEXT, t REAL, rh REAL, vpd REAL, co2 REAL, PRIMARY KEY(ts,place,src));
      CREATE TABLE IF NOT EXISTS p(ts INT, place TEXT, port INT, name TEXT, speed INT, load INT, PRIMARY KEY(ts,place,port));""")
    return c


def read_all(conf, state):
    got, errs = [], []
    state["soft"] = []
    for name, need, fn in (("AC Infinity", "aci_email", aci_read), ("Govee", "govee_key", govee_read)):
        if not conf.get(need):
            continue
        try:
            got += fn(conf, state)
        except (LoginError, RuntimeError, urllib.error.URLError, KeyError, TypeError, ValueError, OSError) as e:
            errs.append(f"{name}: {e}")
    errs += state.pop("soft")
    if conf.get("govee_key") and not any(g["src"] == "govee" for g in got) and not errs:
        errs.append("Govee: the key works, but no Wi-Fi sensors are on that account")
    state["devices"] = [{"src": g["src"], "name": g["name"], "place": g["place"], "online": g["online"], "read": bool(g["row"])} for g in got]
    if not conf.get("govee_key"):
        state["devices"].append({"src": "govee", "name": "(no key entered)", "place": None, "online": False, "read": False})
    return got, errs


def record(got):
    ts = int(time.time())
    c = db()
    with c:
        for g in got:
            if not g["place"]:
                continue
            if g["row"]:
                c.execute("INSERT OR REPLACE INTO r VALUES(?,?,?,?,?,?,?)", (ts, g["place"], g["src"], *g["row"]))
            for port, name, speed, on in g["ports"]:
                c.execute("INSERT OR REPLACE INTO p VALUES(?,?,?,?,?,?)", (ts, g["place"], port, name, speed, on))
    c.close()


def export(state):
    """Hourly averages. places[x].d[date] = 24 x [t, rh, vpd, co2, lowT, highT, lowRH, highRH] or 0.
    places[x].ports[date][name] = [minutes read, minutes on, average speed 0-10 while read]."""
    since = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=KEEP_DAYS)
    c, H = db(), {}
    for ts, pl, src, *v in c.execute("SELECT ts,place,src,t,rh,vpd,co2 FROM r WHERE ts>=?", (int(since.timestamp()),)):
        w = datetime.fromtimestamp(ts, TZ)
        H.setdefault(pl, {}).setdefault(w.strftime("%Y-%m-%d"), {}).setdefault(w.hour, {}).setdefault(src, []).append(v)
    out = {}
    for pl, days in H.items():
        D = {}
        for d, hrs in days.items():
            D[d] = [0] * 24
            for h, by in hrs.items():
                a = by.get("aci") or by["govee"]
                av = lambda k: sum(x[k] for x in a) / len(a)
                co = [x[3] for x in a if x[3] is not None]
                D[d][h] = [round(av(0), 1), round(av(1), 1), round(av(2), 2), round(sum(co) / len(co)) if co else None,
                           *(round(f(x[k] for x in a), 1) for k in (0, 1) for f in (min, max))]
        out[pl] = {"d": D, "ports": {}}
    for ts, pl, name, speed, on in c.execute("SELECT ts,place,name,speed,load FROM p WHERE ts>=?", (int(since.timestamp()),)):
        q = out.setdefault(pl, {"d": {}, "ports": {}})["ports"].setdefault(datetime.fromtimestamp(ts, TZ).strftime("%Y-%m-%d"), {}).setdefault(name, [0, 0, 0])
        q[0] += 5
        q[1] += 5 if (on or speed) else 0
        q[2] += speed
    c.close()
    for o in out.values():
        for day in o["ports"].values():
            for q in day.values():
                q[2] = round(q[2] / (q[0] / 5), 1)
    return {"updated": datetime.now(TZ).isoformat(timespec="seconds"), "errors": state.get("errors", []), "devices": state.get("devices", []), "places": out}


def git(*a):
    env = {**os.environ, "GIT_SSH_COMMAND": f'ssh -i "{KEY}" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=20 -o StrictHostKeyChecking=accept-new',
           "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(["git", "-C", str(REPO), *a], env=env, capture_output=True, text=True, timeout=120)


def push(state):
    REPO.mkdir(exist_ok=True)
    if not (REPO / ".git").exists():
        git("init", "-q")
        git("remote", "add", "origin", REMOTE)
    git("remote", "set-url", "origin", REMOTE)
    git("config", "user.name", "Seed to Stash Pi")
    git("config", "user.email", "pi@kc1fqa.com")
    (REPO / "climate.json").write_text(json.dumps(export(state), separators=(",", ":")))
    git("checkout", "-q", "--orphan", "fresh")
    git("add", "climate.json")
    git("commit", "-q", "-m", "Tent climate")
    # only ever writes this one branch, as a single commit
    r = git("push", "-q", "-f", "origin", f"HEAD:refs/heads/{BRANCH}")
    git("branch", "-M", "sent")
    if r.returncode == 0:
        state["pushed"] = time.time()
        state.pop("push_error", None)
        git("gc", "--auto", "-q")
        return True
    state["push_error"] = (r.stderr.strip().splitlines() or ["push failed"])[-1][:300]
    return False


# ---------- commands ----------
def show(got):
    for g in got:
        where = LABEL.get(g["place"])
        if g["row"]:
            txt = f"{g['row'][0]:.1f}°F  {g['row'][1]:.0f}%"
        else:
            txt = "no reading" + ("" if g["online"] else " (offline)")
        print(f"  {'AC Infinity' if g['src'] == 'aci' else 'Govee':<12} {g['name']:<20} {txt:<22} {'-> ' + where if where else '(not used)'}")
        for _, n, sp, on in g["ports"]:
            print(f"               · {n}: {'on' if on or sp else 'off'}, speed {sp}")


def setup():
    HOME.mkdir(mode=0o700, exist_ok=True)
    conf, state = load(CONF, {}), {}
    if conf and input("You already have logins saved. Keep them? [Y/n] ").strip().lower() in ("n", "no"):
        conf = {k: v for k, v in conf.items() if k == "places"}
    if not conf.get("aci_email") or not conf.get("govee_key"):
        print("\nNothing shows while you type or paste passwords and keys. That's normal.\nTo paste, use Ctrl+Shift+V on the Pi, or Cmd+V from a Mac.\n")
    while not conf.get("aci_email"):
        conf["aci_email"] = input("AC Infinity email (Enter to skip): ").strip()
        if not conf["aci_email"]:
            break
        conf["aci_password"] = getpass.getpass("AC Infinity password: ")
        try:
            aci_login(conf)
            print("  AC Infinity works.\n")
            break
        except LoginError as e:
            print(f"  {e}. Try again.\n")
        except (urllib.error.URLError, ValueError, OSError) as e:
            print(f"  Couldn't reach AC Infinity ({e}). Check the Pi's internet, then try again.\n")
        conf["aci_email"] = ""
    while not conf.get("govee_key"):
        conf["govee_key"] = re.sub(r"\s", "", getpass.getpass("Govee API key (Enter to skip): "))
        if not conf["govee_key"]:
            print("  Skipped Govee.\n")
            break
        try:
            n = len(govee_devices(conf))
            print(f"  Govee works, {n} Wi-Fi sensor{'' if n == 1 else 's'} found.\n")
            break
        except (LoginError, urllib.error.HTTPError) as e:
            print(f"  Govee didn't take that key ({e}). Try again.\n")
        except (urllib.error.URLError, ValueError, OSError) as e:
            print(f"  Couldn't reach Govee ({e}). Check the Pi's internet, then try again.\n")
        conf["govee_key"] = ""
    if not conf.get("aci_email") and not conf.get("govee_key"):
        sys.exit("No logins entered, so there's nothing to read. Run the install command again when you have them.")
    save(CONF, conf)
    got, errs = read_all(conf, state)
    print("Here's what I can see:\n")
    show(got)
    for e in errs:
        print("  Problem:", e)
    record(got)
    state["errors"] = errs
    save(STATE, state)
    if not any(g["row"] and g["place"] for g in got):
        sys.exit("\nNo tent readings came back. Nothing is scheduled yet. Send Claude a picture of this screen.")


def run():
    lock = open(HOME / "lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return
    conf, state = load(CONF, {}), load(STATE, {})
    got, errs = read_all(conf, state)
    record(got)
    state["errors"], state["ran"] = errs, time.time()
    if time.time() - state.get("pushed", 0) > PUSH_EVERY - 60:
        push(state)
    save(STATE, state)
    print(datetime.now(TZ).strftime("%Y-%m-%d %H:%M"), f"{sum(1 for g in got if g['row'])} of {len(got)} devices read", *errs, state.get("push_error", ""))


def status():
    st = load(STATE, {})
    ago = lambda k: f"{(time.time() - st[k]) / 60:.0f} min ago" if st.get(k) else "never"
    print("Last reading:", ago("ran"), "| last sent:", ago("pushed"))
    for e in [*st.get("errors", []), *filter(None, [st.get("push_error")])]:
        print("Problem:", e)
    for pl, src, ts, t, h in db().execute("SELECT place,src,max(ts),t,rh FROM r GROUP BY place,src"):
        print(f"  {LABEL.get(pl, pl):<12} {src:<6} {t:.1f}°F {h:.0f}%  {datetime.fromtimestamp(ts, TZ):%b %d %H:%M}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "setup":
        try:
            setup()
        except (KeyboardInterrupt, EOFError):
            sys.exit("\nStopped. Run the install command again to start over.")
    elif cmd == "run":
        run()
    elif cmd == "push":
        s = load(STATE, {})
        ok = push(s)
        save(STATE, s)
        sys.exit(0 if ok else s["push_error"])
    else:
        status()
