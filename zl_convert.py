#!/usr/bin/env python3
"""
zl_convert - convert a zl_backup folder into records ready to be written to
Android Health Connect. Part of zepp-life-takeout.

Output: gzip-compressed JSON Lines, one Health Connect record per line, with a
stable clientRecordId so a repeated import replaces instead of duplicating.

Usage:
    python3 zl_convert.py BACKUP_DIR OUT.jsonl.gz [--csv CSV_DIR] [--config CONFIG.json]
                           [--report REPORT.txt]

BACKUP_DIR - folder created by zl_backup.py (zl_backup)
CSV_DIR  - optional: unpacked official Zepp Life CSV export. Adds weight and body
           composition (BODY) and daily steps for early years without per-minute data.
CONFIG   - optional JSON with home time zones, trips, band names and workout types;
           see zl_config.example.json.

Time zones: the exact UTC offset of every night with sleep stages is taken from
the data itself. Other days use the band's own time zone field, neighbouring
nights, and finally the home zone from the config (without a config: the
nearest night with a known offset).

Requires Python 3.11+ and only the standard library.
"""
import argparse
import base64
import collections
import csv
import datetime as dt
import glob
import gzip
import json
import os
import sys
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if sys.version_info < (3, 11):
    sys.exit("Python 3.11 or newer is required.")

# ---------------------------------------------------------------- settings
# Defaults; personal values (home zones, trips, band names) come from --config.
CONFIG = {
    "home_zones": [],        # [["YYYY-MM-DD", "IANA zone"], ...] in date order
    "trips": [],             # [["YYYY-MM-DD", "YYYY-MM-DD", "IANA zone"], ...] inclusive
    "devices": {},           # {"<device_id from band data>": "Mi Band 6", ...}
    "exercise_types": {},    # {"<Zepp type>": [<Health Connect type>, "Name"], ...}
}
DEFAULT_DEVICE = "Mi Band"
HOME_GUESSED = False     # True when no home_zones were configured
BODY_TYPES = {"weight", "body_fat", "lean_mass", "body_water", "bone_mass", "bmr", "height"}

PREFIX = "zl"            # clientRecordId prefix
RECORD_VERSION = 1       # bump to force Health Connect to overwrite earlier imports
STEP_BUCKET_MIN = 15
WEIGHT_WINDOW_DAYS = 60       # neighbours used to judge a weight reading
WEIGHT_MAX_DEVIATION = 0.15   # max relative difference from their median
HR_SPIKE_WINDOW_S = 900       # heart-rate glitch: a run of up to HR_SPIKE_MAX_RUN samples
HR_SPIKE_JUMP = 50            # that are all more than HR_SPIKE_JUMP bpm above (or below)
HR_SPIKE_MAX_RUN = 2          # both surrounding samples, each within HR_SPIKE_WINDOW_S,
HR_ACTIVE_STEPS = 1000        # unless there were this many steps within +-5 minutes
                              # (running pace) or a recorded workout: real exertion
MIN_WORKOUT_S = 60            # shorter workouts are accidental starts
# Glitch filters, on by default; --no-filters switches all of them off.
FILTERS = {"weight": True, "heart_rate": True, "workouts": True}
MAX_ROUTE_POINTS = 2000

# Zepp sleep stage mode -> Health Connect SleepSessionRecord stage type
SLEEP_STAGE = {4: 4, 5: 5, 7: 1, 8: 6}      # light, deep, awake, REM
# Zepp workout type -> Health Connect ExerciseSessionRecord exercise type (verified ones).
# Unknown types become "other workout" (0); add more via "exercise_types" in the config.
EXERCISE = {1: (56, "Running"), 6: (79, "Walking"), 9: (8, "Cycling"), 140: (37, "Hiking")}


def b64(v):
    try:
        return base64.b64decode(v) if isinstance(v, str) and v else b""
    except Exception:
        return b""


def summary_of(v):
    if isinstance(v, dict):
        return v
    for c in (v, b64(v).decode("utf-8", "replace")):
        try:
            return json.loads(c)
        except Exception:
            pass
    return {}


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def read_csv(csv_dir, name):
    if not csv_dir:
        return []
    files = glob.glob(os.path.join(csv_dir, name, "*.csv"))
    if not files:
        return []
    with open(files[0], encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def epoch(d):
    return int(d.replace(tzinfo=dt.UTC).timestamp()) if d.tzinfo is None else int(d.timestamp())


def zone_offset(zone, day):
    """UTC offset in seconds of an IANA zone at local noon of a day."""
    noon = dt.datetime.combine(day, dt.time(12), ZoneInfo(zone))
    return int(noon.utcoffset().total_seconds())


def standard_offset(zone, year):
    """Offset without daylight saving: the smaller of the January and July offsets
    (works for both hemispheres)."""
    return min(zone_offset(zone, dt.date(year, 1, 15)), zone_offset(zone, dt.date(year, 7, 15)))


def trips():
    return [(dt.date.fromisoformat(a), dt.date.fromisoformat(b), z) for a, b, z in CONFIG["trips"]]


def home_zone(day):
    for a, b, zone in trips():
        if a <= day <= b:
            return zone
    zones = CONFIG["home_zones"]
    zone = zones[0][1]
    for start, z in zones:
        if day >= dt.date.fromisoformat(start):
            zone = z
    return zone


def load_config(path, raw):
    try:
        ZoneInfo("Europe/Berlin")
    except ZoneInfoNotFoundError:
        sys.exit("No time zone database found. Install it with: pip install tzdata")
    if path:
        with open(path, encoding="utf-8") as f:
            user = json.load(f)
        unknown = set(user) - set(CONFIG)
        if unknown:
            sys.exit(f"Unknown config keys: {', '.join(sorted(unknown))}")
        CONFIG.update(user)
    for _, _, zone in CONFIG["trips"]:
        ZoneInfo(zone)
    for _, zone in CONFIG["home_zones"]:
        ZoneInfo(zone)
    for k, v in CONFIG["exercise_types"].items():
        EXERCISE[int(k)] = (int(v[0]), str(v[1]))
    if not CONFIG["home_zones"]:
        global HOME_GUESSED
        HOME_GUESSED = True
        zone = guess_home_zone(raw)
        CONFIG["home_zones"] = [["2000-01-01", zone]]
        print(f"Home time zone (no config): {zone}")


def guess_home_zone(raw):
    """Most frequent IANA zone in the event files, UTC if there is none."""
    zones = collections.Counter()
    for f in glob.glob(os.path.join(raw, "events", "*", "*.json")):
        for it in load_json(f).get("items") or []:
            if it.get("timezone"):
                zones[it["timezone"]] += 1
    if zones:
        return zones.most_common(1)[0][0]
    print("Warning: no time zone found in the data; days without sleep data use UTC. "
          "Set home_zones in a config file.")
    return "UTC"


class Converter:
    def __init__(self, raw, csv_dir):
        self.raw = raw
        self.csv_dir = csv_dir
        self.days = {}
        for f in sorted(glob.glob(os.path.join(raw, "detail", "*.json"))):
            for r in load_json(f).get("data") or []:
                self.days[dt.date.fromisoformat(r["date_time"])] = r
        self.summaries = {d: summary_of(r.get("summary")) for d, r in self.days.items()}
        self.day_device = {}
        last = None
        for d in sorted(self.days):
            last = self.days[d].get("device_id") or last
            if last and last != "-1":
                self.day_device[d] = last
        self.csv_activity = {dt.date.fromisoformat(r["date"]): r for r in read_csv(csv_dir, "ACTIVITY")}
        self.out = []
        self.stats = collections.defaultdict(collections.Counter)
        self.tz_source = collections.Counter()
        self.compute_offsets()

    # ------------------------------------------------------------ timezones

    def compute_offsets(self):
        self.sleep_off = {}
        for d, s in self.summaries.items():
            slp = s.get("slp") or {}
            stages = slp.get("stage") or []
            if stages and slp.get("st"):
                first = min(g["start"] for g in stages)
                local = dt.datetime.combine(d - dt.timedelta(days=1), dt.time()) + dt.timedelta(minutes=first)
                utc = dt.datetime.fromtimestamp(slp["st"], dt.UTC).replace(tzinfo=None)
                self.sleep_off[d] = round((local - utc).total_seconds() / 900) * 900
        self.std = {}
        for d, s in self.summaries.items():
            tz = s.get("tz")
            if tz not in (None, ""):
                try:
                    self.std[d] = int(tz)
                except ValueError:
                    pass
        all_days = set(self.days) | set(self.csv_activity)
        self.offsets = {d: self._offset(d) for d in sorted(all_days)}

    def _nearest_sleep(self, d, max_days, same_std=None):
        for k in range(1, max_days + 1):
            for n in (d - dt.timedelta(days=k), d + dt.timedelta(days=k)):
                if n in self.sleep_off and (same_std is None or self.std.get(n) == same_std):
                    return self.sleep_off[n]
        return None

    def _offset(self, d):
        for a, b, zone in trips():
            if a <= d <= b:
                self.tz_source["trip from config"] += 1
                return zone_offset(zone, d)
        if d in self.sleep_off:
            self.tz_source["sleep"] += 1
            return self.sleep_off[d]
        home = home_zone(d)
        if d in self.std:
            near = self._nearest_sleep(d, 10, same_std=self.std[d])
            if near is not None:
                self.tz_source["neighbour night, same tz"] += 1
                return near
            if self.std[d] == standard_offset(home, d.year):
                self.tz_source["home zone"] += 1
                return zone_offset(home, d)
            self.tz_source["band tz field"] += 1
            return self.std[d]
        prev_n = self.sleep_off.get(d - dt.timedelta(days=1))
        next_n = self.sleep_off.get(d + dt.timedelta(days=1))
        if prev_n is not None and prev_n == next_n:
            self.tz_source["neighbour nights"] += 1
            return prev_n
        if HOME_GUESSED and self.sleep_off:
            # No configured home zones: the nearest night with a known offset is
            # a better guess than today's home zone for distant years.
            near = min(self.sleep_off, key=lambda n: abs((n - d).days))
            self.tz_source["nearest night (no config)"] += 1
            return self.sleep_off[near]
        self.tz_source["home zone"] += 1
        return zone_offset(home, d)

    def local_to_epoch(self, d, minute, offset=None):
        off = self.offsets.get(d, 0) if offset is None else offset
        local = dt.datetime.combine(d, dt.time()) + dt.timedelta(minutes=minute)
        return epoch(local) - off

    def offset_at(self, ts):
        """Offset for an absolute timestamp, via the local day it falls on."""
        day = dt.datetime.fromtimestamp(ts, dt.UTC).date()
        off = 0
        for _ in range(2):   # the local day depends on the offset, so refine once
            off = self.offsets.get(day)
            if off is None:
                off = zone_offset(home_zone(day), day)
            day = dt.datetime.fromtimestamp(ts + off, dt.UTC).date()
        return self.offsets.get(day, off)

    # ------------------------------------------------------------ output

    def emit(self, rec, year):
        rec["id"] = f"{PREFIX}-{rec['t']}-{rec['id']}"
        rec["v"] = RECORD_VERSION
        if rec["t"] in BODY_TYPES:
            rec["dev"] = "scale"
        else:
            ts = rec.get("s", rec.get("time"))
            day = dt.datetime.fromtimestamp(ts + rec["o"], dt.UTC).date()
            rec["dev"] = self.device_name(day)
        self.out.append(rec)
        self.stats[year][rec["t"]] += 1

    def device_name(self, day):
        device_id = self.day_device.get(day)
        if device_id is None and self.day_device:
            # Nearest known day (e.g. SpO2 or workouts on a day without band data).
            near = min(self.day_device, key=lambda d: abs((d - day).days))
            device_id = self.day_device[near]
        return CONFIG["devices"].get(device_id, DEFAULT_DEVICE)

    # ------------------------------------------------------------ steps, distance, calories

    def activity(self):
        for d in sorted(self.offsets):
            r = self.days.get(d, {})
            s = self.summaries.get(d, {})
            stp = s.get("stp") or {}
            act = b64(r.get("data"))
            minutes = [act[i + 2] for i in range(0, len(act) - 2, 3)]
            minute_total = sum(minutes)
            c = self.csv_activity.get(d, {})
            day_steps = max(int(stp.get("ttl") or 0), int(c.get("steps") or 0))
            distance = float(stp.get("dis") or c.get("distance") or 0)
            calories = float(stp.get("cal") or c.get("calories") or 0)
            off = self.offsets[d]
            if minute_total > 0:
                total = minute_total
                for k in range(0, 1440, STEP_BUCKET_MIN):
                    n = sum(minutes[k:k + STEP_BUCKET_MIN])
                    if not n:
                        continue
                    start = self.local_to_epoch(d, k)
                    end = start + STEP_BUCKET_MIN * 60
                    key = f"{d}T{k // 60:02d}{k % 60:02d}"
                    self.emit({"t": "steps", "id": key, "s": start, "e": end, "o": off, "count": n}, d.year)
                    if distance > 0:
                        self.emit({"t": "distance", "id": key, "s": start, "e": end, "o": off,
                                   "m": round(distance * n / total, 1)}, d.year)
                    if calories > 0:
                        self.emit({"t": "active_kcal", "id": key, "s": start, "e": end, "o": off,
                                   "kcal": round(calories * n / total, 2)}, d.year)
                self.stats[d.year]["steps_total"] += total
            elif day_steps > 0:
                start = self.local_to_epoch(d, 0)
                end = self.local_to_epoch(d, 1440) - 1
                key = f"{d}"
                self.emit({"t": "steps", "id": key, "s": start, "e": end, "o": off, "count": day_steps}, d.year)
                if distance > 0:
                    self.emit({"t": "distance", "id": key, "s": start, "e": end, "o": off, "m": distance}, d.year)
                if calories > 0:
                    self.emit({"t": "active_kcal", "id": key, "s": start, "e": end, "o": off, "kcal": calories}, d.year)
                self.stats[d.year]["steps_total"] += day_steps
                self.stats[d.year]["days_daily_steps_only"] += 1

    # ------------------------------------------------------------ heart rate

    def heart_rate(self):
        # Collect all samples first: spikes are judged against neighbours,
        # which may lie on the previous or next day.
        samples, seen = [], set()
        for d in sorted(self.days):
            for m, bpm in enumerate(b64(self.days[d].get("data_hr"))):
                if 25 <= bpm < 250:
                    ts = self.local_to_epoch(d, m)
                    if ts not in seen:
                        seen.add(ts)
                        samples.append((ts, bpm, d, m))
        samples.sort()
        workouts = self.workout_intervals()

        def active(d, m, ts):
            """Steps around this minute or a workout: a fast rise is then real."""
            act = b64(self.days[d].get("data"))
            near = sum(act[k * 3 + 2] for k in range(max(0, m - 5), min(1440, m + 6))
                       if k * 3 + 2 < len(act))
            return near >= HR_ACTIVE_STEPS or any(a <= ts <= b for a, b in workouts)

        # One or two readings far above (or below) the readings around them are a
        # sensor glitch: real heart rate does not jump 50 bpm and straight back.
        spikes = set()
        n = len(samples) if FILTERS["heart_rate"] else 0
        for i in range(1, n - 1):
            for k in range(1, HR_SPIKE_MAX_RUN + 1):
                j = i + k                      # candidate run: samples[i:j]
                if j >= n:
                    break
                prev, nxt = samples[i - 1], samples[j]
                if samples[i][0] - prev[0] > HR_SPIKE_WINDOW_S or nxt[0] - samples[j - 1][0] > HR_SPIKE_WINDOW_S:
                    continue
                run = [samples[x][1] for x in range(i, j)]
                up = all(v - prev[1] > HR_SPIKE_JUMP and v - nxt[1] > HR_SPIKE_JUMP for v in run)
                down = all(prev[1] - v > HR_SPIKE_JUMP and nxt[1] - v > HR_SPIKE_JUMP for v in run)
                if (up or down) and not any(active(samples[x][2], samples[x][3], samples[x][0])
                                            for x in range(i, j)):
                    spikes.update(range(i, j))
                    break
        self.hr_spikes_dropped = len(spikes)

        hours = collections.defaultdict(list)
        for i, (ts, bpm, d, m) in enumerate(samples):
            if i not in spikes:
                hours[(d, m // 60)].append([ts, bpm])
        for (d, h), hour in sorted(hours.items()):
            start = self.local_to_epoch(d, h * 60)
            self.emit({"t": "hr", "id": f"{d}T{h:02d}", "s": start, "e": start + 3600,
                       "o": self.offsets[d], "samples": hour}, d.year)
            self.stats[d.year]["hr_samples"] += len(hour)

    # ------------------------------------------------------------ sleep

    def sleep(self):
        for d in sorted(self.days):
            slp = self.summaries[d].get("slp") or {}
            st, ed = slp.get("st"), slp.get("ed")
            if not st or not ed or ed <= st or (slp.get("dp", 0) + slp.get("lt", 0)) <= 0:
                continue
            off = self.sleep_off.get(d, self.offsets.get(d, 0))
            stages = []
            prev_end = st
            for g in sorted(slp.get("stage") or [], key=lambda g: g["start"]):
                kind = SLEEP_STAGE.get(g.get("mode"))
                if kind is None:
                    continue
                s = self.local_to_epoch(d - dt.timedelta(days=1), g["start"], off)
                e = self.local_to_epoch(d - dt.timedelta(days=1), g["stop"] + 1, off)
                # Health Connect rejects a session whose stages overlap or leave it.
                s, e = max(s, st, prev_end), min(e, ed)
                if e > s:
                    stages.append([s, e, kind])
                    prev_end = e
                    self.stats[d.year][f"sleep_min_stage{kind}"] += (e - s) // 60
            self.emit({"t": "sleep", "id": f"{d}", "s": st, "e": ed, "o": off, "stages": stages}, d.year)
            self.stats[d.year]["sleep_with_stages"] += 1 if stages else 0
            rhr = slp.get("rhr")
            if rhr and 25 <= float(rhr) <= 200:
                self.emit({"t": "rhr", "id": f"{d}", "time": ed, "o": off, "bpm": int(round(float(rhr)))}, d.year)

    # ------------------------------------------------------------ SpO2

    def spo2(self):
        seen = set()
        for f in sorted(glob.glob(os.path.join(self.raw, "events", "user_blood_oxygen_all", "*.json"))):
            for it in load_json(f).get("items") or []:
                if it.get("subType") != "click":
                    continue
                try:
                    extra = json.loads(it.get("extra") or "{}")
                except ValueError:
                    continue
                value = extra.get("spo2")
                ts = int(it["timestamp"]) // 1000
                if not isinstance(value, (int, float)) or not 70 <= value <= 100 or ts in seen:
                    continue
                seen.add(ts)
                zone = it.get("timezone")
                try:
                    off = int(dt.datetime.fromtimestamp(ts, ZoneInfo(zone)).utcoffset().total_seconds())
                except Exception:
                    off = self.offset_at(ts)
                year = dt.datetime.fromtimestamp(ts + off, dt.UTC).year
                self.emit({"t": "spo2", "id": str(ts), "time": ts, "o": off, "pct": value}, year)

    # ------------------------------------------------------------ body

    @staticmethod
    def plausible_weights(rows):
        """Timestamps of weight readings that agree with the readings around them.

        Each reading is compared with the median of the other readings within
        WEIGHT_WINDOW_DAYS; long-term changes pass, scale readings of objects do not.
        """
        readings = []
        for r in rows:
            try:
                w = float(r.get("weight") or 0)
            except ValueError:
                continue
            if w > 0:
                readings.append((dt.datetime.fromisoformat(r["time"]).timestamp(), w))
        readings.sort()
        all_weights = sorted(w for _, w in readings)
        window = WEIGHT_WINDOW_DAYS * 86400
        keep = set()
        for i, (ts, w) in enumerate(readings):
            near = sorted(w2 for j, (ts2, w2) in enumerate(readings)
                          if j != i and abs(ts2 - ts) <= window)
            ref = near if len(near) >= 3 else all_weights
            median = ref[len(ref) // 2]
            if abs(w - median) <= WEIGHT_MAX_DEVIATION * median:
                keep.add(ts)
        return keep

    def body(self):
        rows = read_csv(self.csv_dir, "BODY")
        if FILTERS["weight"]:
            plausible = self.plausible_weights(rows)
        else:
            plausible = {dt.datetime.fromisoformat(r["time"]).timestamp() for r in rows}
        self.weights_dropped = 0
        last_height = None
        for r in rows:
            t = dt.datetime.fromisoformat(r["time"])
            ts = int(t.timestamp())
            off = self.offset_at(ts)
            year = dt.datetime.fromtimestamp(ts + off, dt.UTC).year

            def num(k):
                try:
                    v = float(r.get(k) or 0)
                except ValueError:
                    return 0.0
                return v if v > 0 else 0.0

            w = num("weight")
            if not w:
                continue
            if t.timestamp() not in plausible:
                # Scale readings of objects (e.g. 0.2 kg) would show as dips to zero.
                self.weights_dropped += 1
                continue
            key = str(ts)
            self.emit({"t": "weight", "id": key, "time": ts, "o": off, "kg": w}, year)
            fat = num("fatRate")
            if 0 < fat < 100:
                self.emit({"t": "body_fat", "id": key, "time": ts, "o": off, "pct": round(fat, 2)}, year)
                self.emit({"t": "lean_mass", "id": key, "time": ts, "o": off,
                           "kg": round(w * (1 - fat / 100), 2)}, year)
            water = num("bodyWaterRate")
            if 0 < water < 100:
                self.emit({"t": "body_water", "id": key, "time": ts, "o": off, "kg": round(w * water / 100, 2)}, year)
            bone = num("boneMass")
            if bone:
                self.emit({"t": "bone_mass", "id": key, "time": ts, "o": off, "kg": round(bone, 2)}, year)
            bmr = num("metabolism")
            if bmr:
                self.emit({"t": "bmr", "id": key, "time": ts, "o": off, "kcal_day": bmr}, year)
            height = num("height")
            if height and height != last_height:
                self.emit({"t": "height", "id": key, "time": ts, "o": off, "m": round(height / 100, 3)}, year)
                last_height = height

    # ------------------------------------------------------------ workouts

    def workout_intervals(self):
        intervals = []
        for f in glob.glob(os.path.join(self.raw, "sports", "history_*.json")):
            for s in (load_json(f).get("data") or {}).get("summary") or []:
                start = int(s["trackid"])
                end = int(s.get("end_time") or 0) or start + int(float(s.get("run_time") or 0))
                intervals.append((start, end))
        return intervals

    def workouts(self):
        history = {}
        for f in glob.glob(os.path.join(self.raw, "sports", "history_*.json")):
            for s in (load_json(f).get("data") or {}).get("summary") or []:
                history[str(s["trackid"])] = s
        for tid, s in sorted(history.items()):
            kind, name = EXERCISE.get(int(s.get("type", 0)), (0, "Workout"))
            start, end = int(tid), int(s.get("end_time") or 0)
            if end <= start:
                end = start + int(float(s.get("run_time") or 0))
            if end <= start or (FILTERS["workouts"] and end - start < MIN_WORKOUT_S):
                self.workouts_dropped = getattr(self, "workouts_dropped", 0) + 1
                continue
            off = self.offset_at(start)
            dist = float(s.get("dis") or 0)
            title = f"{name} {dist / 1000:.1f} km" if dist else name
            route = []
            path = os.path.join(self.raw, "sports", "detail", f"{tid}.json")
            if os.path.exists(path):
                d = load_json(path).get("data") or {}
                coords = [p for p in (d.get("longitude_latitude") or "").split(";") if p]
                times = [t for t in (d.get("time") or "").split(";") if t != ""]
                lat = lon = 0
                t = start
                for i, p in enumerate(coords):
                    a, b = p.split(",")
                    lat += int(a)
                    lon += int(b)
                    if i < len(times):
                        t += int(times[i])
                    # Health Connect wants route points inside [start, end): end itself is out.
                    if start <= t < end and (not route or t > route[-1][0]):
                        route.append([t, round(lat / 1e8, 6), round(lon / 1e8, 6)])
                if len(route) > MAX_ROUTE_POINTS:
                    step = len(route) / MAX_ROUTE_POINTS
                    route = [route[int(i * step)] for i in range(MAX_ROUTE_POINTS - 1)] + [route[-1]]
            year = dt.datetime.fromtimestamp(start + off, dt.UTC).year
            self.emit({"t": "exercise", "id": tid, "s": start, "e": end, "o": off, "type": kind,
                       "title": title, "route": route}, year)

    # ------------------------------------------------------------ run

    def run(self):
        self.activity()
        self.heart_rate()
        self.sleep()
        self.spo2()
        self.body()
        self.workouts()
        self.remove_overlaps("steps")
        return self.out

    def remove_overlaps(self, kind):
        """Steps records must not overlap (travel days can produce overlaps)."""
        recs = sorted((r for r in self.out if r["t"] == kind), key=lambda r: r["s"])
        drop, last_end = set(), None
        for r in recs:
            if last_end is not None and r["s"] < last_end:
                drop.add(r["id"])
            else:
                last_end = r["e"]
        if drop:
            dropped_ids = {i.replace(f"-{kind}-", "-distance-") for i in drop} | \
                          {i.replace(f"-{kind}-", "-active_kcal-") for i in drop} | drop
            self.out = [r for r in self.out if r["id"] not in dropped_ids]
        self.overlaps_dropped = len(drop)


def report(conv, records, path):
    lines = []
    types = sorted({r["t"] for r in records})
    years = sorted(conv.stats)
    counts = collections.defaultdict(collections.Counter)
    for r in records:
        ts = r.get("s", r.get("time"))
        counts[dt.datetime.fromtimestamp(ts + r["o"], dt.UTC).year][r["t"]] += 1
    lines.append("Records per year and type")
    lines.append("year  " + "  ".join(f"{t:>11}" for t in types))
    for y in years:
        lines.append(f"{y}  " + "  ".join(f"{counts[y][t]:>11}" for t in types))
    lines.append("total " + "  ".join(f"{sum(counts[y][t] for y in years):>11}" for t in types))
    lines.append("")
    lines.append("year  steps_total  daily_only_days  hr_samples  sleep_nights_with_stages  "
                 "light_h  deep_h  rem_h  awake_h")
    for y in years:
        s = conv.stats[y]
        lines.append(f"{y}  {s['steps_total']:>11}  {s['days_daily_steps_only']:>15}  {s['hr_samples']:>10}  "
                     f"{s['sleep_with_stages']:>24}  {s['sleep_min_stage4'] // 60:>7}  {s['sleep_min_stage5'] // 60:>6}  "
                     f"{s['sleep_min_stage6'] // 60:>5}  {s['sleep_min_stage1'] // 60:>7}")
    lines.append("")
    lines.append(f"Timezone source per day: {dict(conv.tz_source)}")
    lines.append(f"Overlapping step records dropped: {conv.overlaps_dropped}")
    def filtered(name, label, count):
        return f"{label}: {count}" if FILTERS[name] else f"{label}: filter off"
    lines.append(filtered("weight", "Implausible weight readings dropped", getattr(conv, "weights_dropped", 0)))
    lines.append(filtered("heart_rate", "Heart-rate spikes dropped", getattr(conv, "hr_spikes_dropped", 0)))
    lines.append(filtered("workouts", f"Workouts shorter than {MIN_WORKOUT_S} s dropped",
                          getattr(conv, "workouts_dropped", 0)))
    lines.append("")
    lines.append("Periods away from the home zone (UTC offset per local day):")
    run = None
    for d in sorted(conv.offsets):
        off = conv.offsets[d]
        homes = {zone_offset(home_zone(x), x) for x in (d - dt.timedelta(days=1), d, d + dt.timedelta(days=1))}
        away = off not in homes or any(a <= d <= b for a, b, _ in trips())
        if away and run and run[2] == off and (d - run[1]).days <= 1:
            run[1] = d
        elif away:
            if run:
                lines.append(f"  {run[0]} .. {run[1]}  UTC{run[2] / 3600:+g}")
            run = [d, d, off]
    if run:
        lines.append(f"  {run[0]} .. {run[1]}  UTC{run[2] / 3600:+g}")
    text = "\n".join(lines)
    if path:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    print(text)


def main():
    p = argparse.ArgumentParser(description="Convert a Zepp Life backup to Health Connect records")
    p.add_argument("raw", help="folder created by zl_backup.py")
    p.add_argument("out", help="output file, e.g. zl_health_connect.jsonl.gz")
    p.add_argument("--csv", help="unpacked official Zepp Life CSV export (optional)")
    p.add_argument("--config", help="JSON with home_zones, trips, devices, exercise_types (optional)")
    p.add_argument("--report", help="also write the report to this file")
    p.add_argument("--no-filters", action="store_true",
                   help="keep everything: implausible weights, heart-rate spikes, "
                        f"workouts shorter than {MIN_WORKOUT_S} s")
    a = p.parse_args()
    if not os.path.isdir(os.path.join(a.raw, "detail")):
        sys.exit(f"{a.raw} does not look like a zl_backup folder (no 'detail' inside)")
    if a.no_filters:
        FILTERS.update(weight=False, heart_rate=False, workouts=False)
    load_config(a.config, a.raw)
    conv = Converter(a.raw, a.csv)
    records = conv.run()
    records.sort(key=lambda r: (r["t"], r.get("s", r.get("time"))))
    with gzip.open(a.out, "wt", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, separators=(",", ":"), ensure_ascii=False) + "\n")
    print(f"{len(records)} records written to {a.out}\n")
    report(conv, records, a.report)


if __name__ == "__main__":
    sys.exit(main())
