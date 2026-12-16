# Data formats

Raw files saved by `zl_backup.py`, as returned by the (undocumented) Huami API. Verified on a 10-year account against the official CSV export: daily step totals and sleep stage minutes match exactly.

## Folder layout

```
zl_backup/
  host.txt                          detected regional server
  detail/2016-06-01_2016-06-10.json band data, one file per 10 days
  events/<type>/<year>_<page>.json  health events, paged by 1000 items
  events/day_<type>/<year>.json     nightly SpO2 data; <year>-<MM>.json when a year is too large
  sports/history_<n>.json           workout list
  sports/detail/<trackid>.json      one workout
```

## Band data (`detail/*.json`)

`data` is a list of days. Per day:

- `date_time` — local date `YYYY-MM-DD`.
- `data` — base64, 1440 minutes × 3 bytes, starting at local midnight: `[activity mode, intensity, steps]`. The sum of byte 3 equals the daily step total.
- `data_hr` — base64, 1440 bytes, heart rate per minute; values `0` and `≥ 250` (usually `255`) mean "no measurement".
- `summary` — base64-encoded JSON:
  - `stp`: `ttl` steps, `dis` distance (m), `cal` kcal, plus activity segments in `stage`.
  - `slp`: `st` / `ed` sleep start/end (Unix seconds, UTC), `dp` deep and `lt` light minutes, `dt` REM minutes, `wk` awake minutes, `rhr` resting HR, `ss` sleep score, and `stage` — the timeline: `{"start": m, "stop": m, "mode": n}`, where `start`/`stop` are minutes from **local midnight of the previous day** (so `1452` = 00:12 of `date_time`), both inclusive. Modes: `4` light, `5` deep, `7` awake, `8` REM.
  - `tz` (newer records) — standard UTC offset in seconds, **without** daylight saving.

Local time vs UTC: the difference between `slp.st` (UTC) and the first stage start (local) gives the exact UTC offset for that night, including travel and DST.

Older bands may have no per-minute steps or no sleep stages for early years; the daily totals are still in `summary`.

## Events (`events/*`)

Each file has `items`; every item has `timestamp` (Unix ms) and, for SpO2, an IANA `timezone`.

- `user_all_day_stress_all` — one item per day: `minStress`, `maxStress`, zone proportions, and `data` = JSON list of `{"time": ms, "value": stress}`.
- `user_blood_oxygen_all` — all SpO2 items; `subType` `click` = a measurement, value in `extra` (JSON) → `spo2`.
- `day_blood_oxygen_odi` — one item per night: `odi`, `odiNum`, `score`.
- `day_blood_oxygen_osa_event` — nightly desaturation events; `extra` → `spo2_decrease`.
- `user_PaiHealthInfo_all` — one item per day: PAI scores, HR zones, resting HR.

## Workouts (`sports/`)

`history_*.json` → `data.summary` lists workouts (`trackid`, `type`, `run_time`, `dis`, `calorie`, `avg_heart_rate`, ...). `detail/<trackid>.json` → `data` holds semicolon-separated series: `longitude_latitude` (first point absolute ×10⁸, then deltas), `time` (deltas in seconds), `heart_rate`, `pace`, `speed`, `altitude`, ...
