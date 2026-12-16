#!/usr/bin/env python3
"""
zl_backup - read-only backup of your own Zepp Life (formerly Mi Fit) data.
Part of zepp-life-takeout.

Downloads everything the Zepp Life (Huami) cloud keeps for your account and stores
the raw server responses as JSON:
  * per-minute band data: steps, activity, heart rate, sleep stages
  * health events: stress, SpO2, PAI
  * workouts: summaries and details (GPS track, heart rate, pace)

Only GET requests are made; nothing on your account is changed.
Uses an unofficial API that may change or stop working at any time.

Credentials (taken from environment variables, or asked interactively):
    ZEPP_APPTOKEN  - value of the "apptoken" cookie
    ZEPP_USERID    - value of the "userid" cookie (numeric)

Commands:
    dump   [START [END]]   per-minute band data
    events [START [END]]   health events
    sports                 workouts with details
    all    [START [END]]   dump + events + sports

START defaults to 2014-01-01, END to today. Every command can be re-run:
finished files are kept and skipped, so an interrupted run just continues.

Requires Python 3.11+ and only the standard library. See README.md for details.
"""
import argparse
import base64
import datetime as dt
import getpass
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

__version__ = "1.0.0"

if sys.version_info < (3, 11):
    sys.exit("Python 3.11 or newer is required.")

HOSTS = [
    "api-mifit.huami.com",
    "api-mifit-de2.huami.com",
    "api-mifit-us2.huami.com",
    "api-mifit-sg2.huami.com",
    "api-mifit-cn2.huami.com",
    "api-mifit-de.huami.com",
    "api-mifit-us.huami.com",
    "api-mifit-cn.huami.com",

]
APP_NAME = "com.xiaomi.hm.health"   # Zepp Life package name
DEFAULT_START = dt.date(2014, 1, 1)
CHUNK_DAYS = 10
PAUSE_SECONDS = 1.5
SERVER_PAGE_CAP = 1000   # the server never returns more items per request
RECENT_DAYS = 2          # files reaching this close to today are fetched again on every run

# (eventType, subType or None) for GET /users/{id}/events, from/to in ms.
USER_EVENTS = [
    ("all_day_stress", None),
    ("single_stress", None),
    ("PaiHealthInfo", None),
    ("blood_oxygen", None),            # all SpO2 subtypes: click, odi, osa_event, ...
    ("health_data", "blood_pressure"),
]
# (eventType, subType) for GET /users/{id}/events/dateString, ISO from/to.
DAY_EVENTS = [
    ("blood_oxygen", "odi"),
    ("blood_oxygen", "osa_event"),
]
USER_LIMIT = 1000
DAY_LIMIT = 999


class AuthError(Exception):
    pass


class ApiError(Exception):
    """The server answered, but with an error instead of data."""


class Client:
    def __init__(self, token, userid, out_dir, host=None):
        self.token = token
        self.userid = userid
        self.out = out_dir
        self.host = host
        self.host_file = os.path.join(out_dir, "host.txt")

    # ------------------------------------------------------------ HTTP

    def get(self, path, params, host=None):
        url = f"https://{host or self.host}{path}?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, method="GET", headers={
            "apptoken": self.token,
            "appPlatform": "web",
            "appname": APP_NAME,
            "User-Agent": f"zepp-life-takeout/{__version__}",
        })
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = resp.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise AuthError(f"HTTP {e.code} from {host or self.host}{path}: "
                                "token expired, wrong account or wrong region")
            raise
        payload = json.loads(body) if body.strip() else {}
        # Some errors come back as HTTP 200 with a non-success code. Never treat
        # them as data: a saved error response would be skipped on resume.
        if isinstance(payload, dict) and "code" in payload and str(payload["code"]) != "1":
            message = str(payload.get("message", ""))
            if any(w in message.lower() for w in ("token", "auth", "login", "expired")):
                raise AuthError(f"{host or self.host}{path}: {message or payload['code']}")
            raise ApiError(f"code {payload['code']}: {message}")
        return payload

    def get_retry(self, path, params, label):
        for attempt in range(3):
            try:
                return self.get(path, params)
            except AuthError:
                raise
            except urllib.error.HTTPError as e:
                if 400 <= e.code < 500:
                    print(f"  {label}: HTTP {e.code}, skipped")
                    return None
                print(f"  {label}: HTTP {e.code}, retry {attempt + 1}/3")
            except Exception as e:
                print(f"  {label}: {type(e).__name__}: {e}, retry {attempt + 1}/3")
            time.sleep(10 * (attempt + 1))
        sys.exit(f"Giving up on {label}. Run the same command again later to resume.")

    def band(self, date_from, date_to, host=None):
        return self.get("/v1/data/band_data.json", {
            "query_type": "detail",
            "device_type": "android_phone",
            "userid": self.userid,
            "from_date": date_from,
            "to_date": date_to,
        }, host)

    def save(self, rel_path, payload):
        path = os.path.join(self.out, rel_path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp, path)

    def load(self, rel_path):
        path = os.path.join(self.out, rel_path)
        if not os.path.exists(path):
            return None
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    # ------------------------------------------------------------ server

    def probe(self, host, day):
        """One test request; a host that does not exist fails at once,
        other network errors get a second chance."""
        for attempt in range(2):
            try:
                return self.band(day, day, host)
            except urllib.error.URLError as e:
                if isinstance(e, urllib.error.HTTPError) or isinstance(e.reason, socket.gaierror) or attempt:
                    raise
            except (TimeoutError, ConnectionError, json.JSONDecodeError):
                if attempt:
                    raise
            time.sleep(3)

    def resolve_host(self):
        if self.host:
            return self.host
        if os.path.exists(self.host_file):
            with open(self.host_file, encoding="utf-8") as f:
                self.host = f.read().strip() or None
            if self.host:
                return self.host
        today = dt.date.today()
        test_days = [(today - dt.timedelta(days=d)).isoformat()
                     for d in (2, 30, 365, 2 * 365, 4 * 365, 7 * 365)]
        print("Looking for your regional server ...")
        for host in HOSTS:
            for day in test_days:
                try:
                    payload = self.probe(host, day)
                except AuthError as e:
                    print(f"  {host}: {e}")
                    break
                except Exception as e:
                    print(f"  {host}: {type(e).__name__}")
                    break
                if records(payload):
                    print(f"  {host}: data found ({day})")
                    self.host = host
                    os.makedirs(self.out, exist_ok=True)
                    with open(self.host_file, "w", encoding="utf-8") as f:
                        f.write(host)
                    return host
            else:
                print(f"  {host}: reachable, no data on test days")
        sys.exit("No server returned data. Check the token and user id, "
                 "or pass the server explicitly with --host.")


# ---------------------------------------------------------------- helpers

def records(payload):
    data = payload.get("data") if isinstance(payload, dict) else None
    return data if isinstance(data, list) else []


def b64(value):
    if not value or not isinstance(value, str):
        return b""
    try:
        return base64.b64decode(value)
    except Exception:
        return b""


def parse_range(args):
    start = dt.date.fromisoformat(args.start) if args.start else DEFAULT_START
    end = dt.date.fromisoformat(args.end) if args.end else dt.date.today()
    if start > end:
        sys.exit("START must not be after END")
    return start, end


def date_chunks(start, end, size_days):
    cur = start
    while cur <= end:
        stop = min(cur + dt.timedelta(days=size_days - 1), end)
        yield cur, stop
        cur = stop + dt.timedelta(days=1)


def year_windows(start, end):
    cur = start
    while cur <= end:
        stop = min(dt.date(cur.year, 12, 31), end)
        yield cur, stop
        cur = stop + dt.timedelta(days=1)


def is_final(last_day):
    """True if no new data can arrive for days up to last_day."""
    return last_day < dt.date.today() - dt.timedelta(days=RECENT_DAYS)


def ms(day, end_of_day=False):
    t = dt.datetime.combine(day, dt.time.max if end_of_day else dt.time.min, dt.UTC)
    return int(t.timestamp() * 1000)


def items_of(payload):
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for key in ("items", "data", "events", "list"):
        value = payload.get(key)
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            inner = items_of(value)
            if inner:
                return inner
    return []


def item_time(item):
    if not isinstance(item, dict):
        return None
    for key in ("timestamp", "time", "startTime", "start", "ts"):
        value = item.get(key)
        if isinstance(value, (int, float)):
            return int(value)
        if isinstance(value, str) and value.isdigit():
            return int(value)
    return None


# ---------------------------------------------------------------- commands

def cmd_dump(c, args):
    start, end = parse_range(args)
    c.resolve_host()
    print(f"[band data] {start}..{end} from {c.host}")
    chunks = list(date_chunks(start, end, CHUNK_DAYS))
    total_days = 0
    for i, (a, b) in enumerate(chunks, 1):
        rel = os.path.join("detail", f"{a}_{b}.json")
        # A chunk reaching up to the last days may still get new data: fetch it again.
        payload = c.load(rel) if is_final(b) else None
        fresh = payload is None
        if fresh:
            payload = c.get_retry("/v1/data/band_data.json", {
                "query_type": "detail", "device_type": "android_phone",
                "userid": c.userid, "from_date": a.isoformat(), "to_date": b.isoformat(),
            }, f"{a}..{b}")
            if payload is None:
                continue
            c.save(rel, payload)
        recs = records(payload)
        total_days += len(recs)
        if fresh:
            hr_days = sum(1 for r in recs if b64(r.get("data_hr")))
            print(f"  [{i}/{len(chunks)}] {a}..{b}: {len(recs)} days, {hr_days} with heart rate")
            time.sleep(PAUSE_SECONDS)
    print(f"  {total_days} days with data in total")


def dump_ms_events(c, path, base_params, limit, start, end, label):
    total = 0
    for a, b in year_windows(start, end):
        frm, to = ms(a), ms(b, end_of_day=True)
        final = is_final(b)
        part = 0
        while True:
            rel = os.path.join("events", label, f"{a.year}_{part}.json")
            payload = c.load(rel) if final else None
            if payload is None:
                params = dict(base_params, **{"from": frm, "to": to, "limit": limit, "reverse": 0})
                payload = c.get_retry(path, params, f"{label} {a.year}")
                if payload is None:
                    break
                c.save(rel, payload)
                time.sleep(PAUSE_SECONDS)
            items = items_of(payload)
            total += len(items)
            if len(items) < min(limit, SERVER_PAGE_CAP):
                break
            last = max((t for t in map(item_time, items) if t), default=None)
            if not last or last + 1 <= frm:
                print(f"  {label} {a.year}: page is full but cannot page further, data may be incomplete")
                break
            frm, part = last + 1, part + 1
            if part > 1000:
                print(f"  {label} {a.year}: too many pages, stopping this year")
                break
        if not final:
            remove_stale_pages(c, label, a.year, part)
    return total


def remove_stale_pages(c, label, year, last_part):
    """After fetching a year again, delete pages left over from a longer earlier run."""
    part = last_part + 1
    while True:
        path = os.path.join(c.out, "events", label, f"{year}_{part}.json")
        if not os.path.exists(path):
            return
        os.remove(path)
        part += 1


def fetch_day_events(c, event_type, sub_type, a, b, rel, label):
    payload = c.load(rel) if is_final(b) else None
    if payload is None:
        params = {
            "eventType": event_type, "subType": sub_type, "userId": c.userid,
            "from": f"{a.isoformat()}T00:00:00", "to": f"{b.isoformat()}T23:59:59",
            "timeZone": "UTC", "limit": DAY_LIMIT, "reverse": 0,
        }
        payload = c.get_retry(f"/users/{c.userid}/events/dateString", params, label)
        if payload is None:
            return None
        c.save(rel, payload)
        time.sleep(PAUSE_SECONDS)
    return items_of(payload)


def month_windows(a, b):
    cur = a
    while cur <= b:
        nxt = (cur.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
        stop = min(nxt - dt.timedelta(days=1), b)
        yield cur, stop
        cur = stop + dt.timedelta(days=1)


def dump_day_events(c, event_type, sub_type, start, end, label):
    """One request per year; a full year is fetched again month by month."""
    total = 0
    for a, b in year_windows(start, end):
        items = fetch_day_events(c, event_type, sub_type, a, b,
                                 os.path.join("events", label, f"{a.year}.json"), f"{label} {a.year}")
        if items is None:
            continue
        if len(items) < DAY_LIMIT:
            total += len(items)
            continue
        for m_a, m_b in month_windows(a, b):
            month = fetch_day_events(c, event_type, sub_type, m_a, m_b,
                                     os.path.join("events", label, f"{a.year}-{m_a.month:02d}.json"),
                                     f"{label} {m_a:%Y-%m}")
            if month is None:
                continue
            total += len(month)
            if len(month) >= DAY_LIMIT:
                print(f"  {label} {m_a:%Y-%m}: hit the {DAY_LIMIT} limit, some days may be missing")
    return total


def cmd_events(c, args):
    start, end = parse_range(args)
    c.resolve_host()
    print(f"[events] {start}..{end} from {c.host}")
    for event_type, sub_type in USER_EVENTS:
        label = f"user_{event_type}_{sub_type or 'all'}"
        params = {"eventType": event_type, "userId": c.userid}
        if sub_type:
            params["subType"] = sub_type
        n = dump_ms_events(c, f"/users/{c.userid}/events", params, USER_LIMIT, start, end, label)
        print(f"  {label}: {n} items")
    for event_type, sub_type in DAY_EVENTS:
        label = f"day_{event_type}_{sub_type}"
        n = dump_day_events(c, event_type, sub_type, start, end, label)
        print(f"  {label}: {n} items")


def cmd_sports(c, args):
    c.resolve_host()
    print(f"[sports] from {c.host}")
    summaries, next_id, page = [], None, 0
    while page <= 200:
        params = {"trackid": next_id} if next_id not in (None, -1) else {}
        payload = c.get_retry("/v1/sport/run/history.json", params, f"history page {page}")
        if payload is None:
            break
        c.save(os.path.join("sports", f"history_{page}.json"), payload)
        data = payload.get("data") if isinstance(payload, dict) else None
        data = data if isinstance(data, dict) else {}
        batch = data.get("summary") or []
        summaries.extend(batch)
        next_id = data.get("next", -1)
        page += 1
        time.sleep(PAUSE_SECONDS)
        if not batch or next_id in (None, -1):
            break
    print(f"  {len(summaries)} workouts in history")
    saved = 0
    for s in summaries:
        track_id = s.get("trackid")
        if not track_id:
            continue
        rel = os.path.join("sports", "detail", f"{track_id}.json")
        if c.load(rel) is not None:
            saved += 1
            continue
        params = {"trackid": track_id, "source": s.get("source", "run.mifit.huami.com")}
        payload = c.get_retry("/v1/sport/run/detail.json", params, f"workout {track_id}")
        if payload is not None:
            c.save(rel, payload)
            saved += 1
        time.sleep(PAUSE_SECONDS)
    print(f"  {saved} workout details saved")


def cmd_all(c, args):
    cmd_dump(c, args)
    cmd_events(c, args)
    cmd_sports(c, args)


# ---------------------------------------------------------------- main

def credentials():
    token = os.environ.get("ZEPP_APPTOKEN", "").strip()
    userid = os.environ.get("ZEPP_USERID", "").strip()
    if not token:
        if not sys.stdin.isatty():
            sys.exit("Set ZEPP_APPTOKEN (and ZEPP_USERID).")
        token = getpass.getpass("apptoken (input hidden): ").strip()
    if not userid:
        if not sys.stdin.isatty():
            sys.exit("Set ZEPP_USERID.")
        userid = input("userid: ").strip()
    if not token or not userid.isdigit():
        sys.exit("Both apptoken and a numeric userid are required.")
    return token, userid


def main():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--host", help="force API host, e.g. api-mifit-de2.huami.com")
    common.add_argument("--out", default="zl_backup", help="output folder (default: zl_backup)")

    p = argparse.ArgumentParser(description="Read-only backup of your Zepp Life data.")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    for name, func, text in (("dump", cmd_dump, "per-minute band data"),
                             ("events", cmd_events, "stress, SpO2, PAI"),
                             ("all", cmd_all, "dump + events + sports")):
        sp = sub.add_parser(name, parents=[common], help=text)
        sp.add_argument("start", nargs="?", help=f"YYYY-MM-DD (default {DEFAULT_START})")
        sp.add_argument("end", nargs="?", help="YYYY-MM-DD (default today)")
        sp.set_defaults(func=func)

    sp = sub.add_parser("sports", parents=[common], help="workouts with details")
    sp.set_defaults(func=cmd_sports)

    args = p.parse_args()
    token, userid = credentials()
    client = Client(token, userid, args.out, args.host)
    try:
        args.func(client, args)
    except AuthError as e:
        sys.exit(f"{e}\nGet a fresh token and run the same command again; finished files are kept.")
    except KeyboardInterrupt:
        sys.exit("\nInterrupted. Run the same command again to continue.")
    print(f"\nDone. Data is in '{args.out}'.")


if __name__ == "__main__":
    main()
