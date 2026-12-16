# zepp-life-takeout

> Unofficial community project, not affiliated with Zepp Health, Huami or Xiaomi. It uses an undocumented API that may stop working at any time. See [Disclaimer](#disclaimer).

Back up your own **Zepp Life** (formerly **Mi Fit**) data from the Huami cloud and move it to Android **Health Connect**.

The official CSV export of Zepp Life has only daily totals for most of the history. The cloud keeps much more: per-minute steps and heart rate, sleep stage timelines, stress, SpO2, PAI and workouts with GPS tracks. This project downloads all of it and writes it into Health Connect, where Google Health and other apps can show it.

| Part | What it does |
|---|---|
| `zl_backup.py` | downloads everything the cloud keeps for your account (read-only) |
| `zl_convert.py` | turns the backup into Health Connect records |
| [`android/`](android/README.md) | the Zepp Life Takeout app that writes those records to Health Connect |

The scripts need Python 3.11+ and nothing else.

## 1. Official export and token

Both come from the Zepp privacy center.

1. Open <https://user.huami.com/privacy2/index.html#/>, choose **Export data** and sign in the same way as in Zepp Life.
2. Select all data types and the whole date range. Zepp prepares a password-protected ZIP of CSV files; unpack it with 7-Zip or another tool that supports AES. It is needed for weight and body composition, which the cloud backup does not contain.
3. While signed in, open the browser developer tools (F12) → **Application** → **Cookies** → **huami.com** and copy `apptoken` and `userid`.

The token gives access to your account: keep it private. It expires after some weeks; get a new one if the script reports HTTP 401/403.

## 2. Back up

```bash
export ZEPP_APPTOKEN='...'
export ZEPP_USERID='...'
python3 zl_backup.py all
```

This downloads everything from 2014 until today into `zl_backup/` (about 100 MB and 20-30 minutes for ten years). Only `GET` requests are made. If the run stops, start the same command again; finished parts are kept. Running it again later downloads only what is new.

Other commands: `dump`, `events` and `sports` download one kind of data; all accept an optional date range (`all 2016-06-01 2026-08-31`). Options: `--out DIR`, `--host HOST`.

## 3. Convert

```bash
python3 zl_convert.py zl_backup zl_health_connect.jsonl.gz --csv CSV_DIR --report report.txt
```

- `--csv DIR` — the unpacked official export from step 1 (weight and body composition).
- `--config FILE` — optional personal settings, see `zl_config.example.json`: home time zones by date, trips, band names, extra workout types.
- `--no-filters` — keep obvious glitches (see below).

Time zones are worked out per day: each night with sleep stages gives the exact UTC offset, including travel and daylight saving; other days use the band's own time zone field, neighbouring nights and the home zone from the config. Trips from years without sleep stages can only be known from the config.

By default, obvious glitches are left out: weight readings more than 15% away from nearby readings (a scale weighing an object), single heart-rate spikes of more than 50 bpm without activity, and workouts shorter than a minute.

The report shows records per year and type, totals and every period outside the home time zone, so the result can be checked before importing.

Written to Health Connect: steps, distance and active calories, heart rate, resting heart rate, sleep with stages, SpO2, weight and body composition, height, workouts with GPS routes. Stress, PAI and ODI have no Health Connect type and stay in the backup.

## 4. Import

Download `zepp-life-takeout.apk` from the [latest release](https://github.com/difeid/zepp-life-takeout/releases/latest) and open it on the phone. It needs Android 9 or newer with Health Connect (built in from Android 14). Google Play Protect may warn about an unknown app: choose **Install anyway**.

In the app, grant the permissions, choose the `.jsonl.gz` file and press **Import**. Importing the same file again updates the records instead of duplicating them. More in the [app README](android/README.md).

## Data formats

The raw formats of the backup are described in [docs/data-formats.md](docs/data-formats.md).

## Credits

Written by [Claude](https://claude.ai) (Anthropic) together with [difeid](https://github.com/difeid).

API endpoints and event types were collected from earlier community work on the Huami API, including bentasker/zepp_to_influxdb, m4ary/zepp-health-cli and the Gadgetbridge documentation.

## Disclaimer

Not affiliated with, endorsed by or supported by Zepp Health, Huami or Xiaomi. Zepp, Zepp Life, Mi Fit and Mi Band are trademarks of their respective owners and are used only to describe compatibility. The tools use an undocumented API, access only the account whose token you provide and are meant for backing up your own data. Use at your own risk.

## License

[MIT](LICENSE)
