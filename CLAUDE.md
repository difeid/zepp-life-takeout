# zepp-life-takeout

Back up Zepp Life (formerly Mi Fit) data from the Huami cloud and move it to Android Health Connect. Unofficial; not affiliated with Zepp Health, Huami or Xiaomi.

## Conventions

- README stays short and step-by-step (export/token, back up, convert, import); details go to `docs/`. Credits name Claude (Anthropic) together with difeid.
- All code, comments, docs and commit messages in English.
- Markdown: no hard line wraps; one line per paragraph, list item or blockquote.
- Python scripts: Python 3.11+, standard library only (no third-party packages).
- Personal data and settings never go into the repo (`.gitignore`: `zl_backup/`, `*.jsonl.gz`, `zl_config.json`, `report.txt`, `*.jks`).
- Do not put Zepp/Xiaomi logos or a look-alike of the Zepp Life icon anywhere; the name uses the trademark only descriptively, with the disclaimer at the top of README.

## Layout

| Path | What |
|---|---|
| `zl_backup.py` | read-only download of everything in the cloud (band data, events, workouts) |
| `zl_convert.py` | backup (+ optional official CSV) -> Health Connect records, JSON Lines .gz |
| `zl_config.example.json` | optional config: home_zones, trips, devices, exercise_types |
| `android/` | Kotlin app "Zepp Life Takeout": writes the .jsonl.gz into Health Connect |
| `docs/data-formats.md` | raw backup formats (user-facing reference) |
| `android/Dockerfile` | local build environment (JDK 17, Gradle 8.11.1, SDK 36) |
| `.github/workflows/android.yml` | CI build with `./gradlew`; signed release if SIGNING_* secrets exist; on `v*` tags a draft release with the APK |

Pipeline: `zl_backup.py all` -> `zl_backup/` -> `zl_convert.py zl_backup out.jsonl.gz --csv CSV_DIR --config zl_config.json --report report.txt` -> app imports out.jsonl.gz.

## Huami API (unofficial, verified on a real 10-year account)

- Auth: `apptoken` + `userid` cookies of the **huami.com** domain after signing in at https://user.huami.com/privacy2/index.html#/ (or watchface.zepp.com). Headers: `apptoken`, `appPlatform: web`, `appname: com.xiaomi.hm.health`.
- Host found by probing (`api-mifit.huami.com`, `-de2`, `-us2`, ...), cached in host.txt.
- `GET /v1/data/band_data.json?query_type=detail&device_type=android_phone&userid&from_date&to_date` 10-day ranges work. Per day: `date_time`, `data` (base64, 1440 x 3 bytes `[mode, intensity, steps]` from local midnight), `data_hr` (base64, 1440 bytes, 0 or >=250 = none), `summary` (base64 JSON: `stp.ttl/dis/cal`, `slp.st/ed` UTC seconds, `slp.dp/lt/dt/wk` deep/light/REM/awake minutes, `slp.rhr`, `slp.stage[]`, `tz`).
- Sleep stages: `{start, stop, mode}`, minutes from **local midnight of the previous day**, both inclusive. Modes 4 light, 5 deep, 7 awake, 8 REM. Sums match the CSV exactly.
- UTC offset of a night = first stage start (local) - `slp.st` (UTC). `tz` is the standard offset without DST, only in newer records.
- `GET /users/{id}/events?eventType&subType&from&to(ms)&limit&reverse=0`: server returns at most **1000 items** per call; page forward by last timestamp + 1. Types with data: `all_day_stress`, `PaiHealthInfo`, `blood_oxygen` (subType `click` = measurement, value in `extra.spo2`, IANA `timezone` per item). `GET /users/{id}/events/dateString`: `blood_oxygen` `odi`, `osa_event`.
- `/v2/users/me/events` (HRV, Body Battery, readiness, ...) is empty for Mi Band accounts; removed from the script.
- Workouts: `/v1/sport/run/history.json` (`trackid` = start epoch, `end_time`, `type`, `dis`), `/v1/sport/run/detail.json?trackid&source`: `longitude_latitude` first point absolute x1e8 then deltas, `time` deltas in seconds.
- Errors can arrive as HTTP 200 with `code != 1`; never save those (resume would skip them).
- Resume: saved files are reused only if they end more than RECENT_DAYS (2) before today; newer chunks and the current year of events are fetched again (stale extra pages removed). Day events (`dateString`, limit 999) fall back to monthly files when a year is full.

## Converter decisions

- Steps, distance, active kcal: 15-minute buckets from per-minute data; days without per-minute data get one daily record (from summary or CSV). Overlapping step buckets (travel days) are dropped.
- Heart rate: hourly HeartRateRecord series. Resting HR from `slp.rhr`.
- Sleep: session from `slp.st/ed`, stages mapped to HC (4->4, 5->5, 7->1, 8->6).
- SpO2: `click` items only. Stress, PAI, ODI have no Health Connect type: not converted.
- Body data only from the official CSV (`BODY`): weight, fat, lean, water, bone, BMR, height.
- Workout types verified: 1 running, 6 walking, 9 cycling, 140 hiking; others -> 0.
- Route points must lie in [start, end): Health Connect rejects a point at the end instant.
- Time zone per day: config trips -> sleep-derived offset -> band `tz` matched with neighbouring nights -> home zone (config) or nearest known night (no config).
- clientRecordId `zl-<type>-<key>`, version 1: re-import updates, never duplicates. Changing the prefix or the app package after an import creates duplicates.
- Glitch filters (on by default, `--no-filters` turns all off): weight >15% from the median within +-60 days; HR runs of 1-2 samples >50 bpm off both neighbours within 15 min unless a workout or 1000+ steps within +-5 min; workouts < 60 s.

## Android app

- Package `io.github.difeid.zepplifetakeout` is final: Health Connect identifies the data source by package, so changing it after an import means a new source and duplicates (also in Google Health, which keeps its own copy). The label is only a display name.
- The package is registered for Android developer verification (Play Console) with the release signing key, SHA-256 `DA:35:14:06:6A:E7:15:33:B1:13:2B:F3:9B:95:58:19:11:42:7A:69:F1:61:B8:EE:BA:A8:88:16:1E:B6:45:FE`. Release APKs must be signed with that key (alias `zlt`); the key is kept outside the repo.
- connect-client 1.1.0 requires AGP >= 8.9.1 and compileSdk 36 (AGP 8.10.1, Gradle 8.11.1); targetSdk 35, minSdk 26. Edge-to-edge with manual insets; adaptive vector icon (ring + pulse line leaving it as an arrow, `android/app-icon.svg`).
- Import: batches of up to 1000 records. Rate limit -> wait; IllegalArgumentException -> split to skip only bad records; SecurityException or repeated other errors -> stop without advancing progress (never skip records for non-data problems). Bad lines are skipped and logged; progress is saved per batch and cleared when finished.
- versionCode / versionName are set by hand in `android/app/build.gradle.kts`; raise them before each release (same for Docker and CI builds). versionCode +1, versionName matches the tag without `v` (tag `v1.1` <-> `1.1`). Release = push tag `v*`, then add notes to the draft release and publish it (immutable releases are on: assets and tag are locked after publishing).
- Health Connect keeps the app's records after uninstall; reinstalling the same package owns them again (upsert by clientRecordId needs a higher version to change a record).
- No INTERNET permission; reads nothing from Health Connect.

## Gotchas

- Gradle wrapper (8.11.1) is committed; CI uses `./gradlew`, the Docker image has the same Gradle preinstalled. `gradle-wrapper.properties` cannot be edited by Claude in some environments (protected file type): change it by hand.
- CI actions: checkout v7, setup-java v6, setup-android v4 (v3 failed: `tools` package no longer served), setup-gradle v6 with `cache-provider: basic` (open-source cache, avoids the proprietary caching component), upload-artifact v7, action-gh-release v3. All run on Node 24.
- Google Health reads Health Connect with rate limits: after a large import it may stop with "Error occurred Code 7" (Health Connect ERROR_RATE_LIMIT_EXCEEDED) and continue on later syncs. Data in Health Connect is fine; wait instead of re-importing.
- Debug builds in Docker keep their key only with the `zl-android-keys` volume.
- Play Protect warns on sideloaded builds: "Install anyway" or `adb install`.
