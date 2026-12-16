# Zepp Life Takeout (Android app)

> Unofficial community project, not affiliated with Zepp Health, Huami or Xiaomi. See the main [README](../README.md#disclaimer).

Writes a converted Zepp Life backup (`zl_health_connect.jsonl.gz`, made by `zl_convert.py`) into Health Connect. One screen: grant permissions, choose the file, import, delete.

- No network access; reads nothing from Health Connect.
- Importing the same file again updates the records instead of duplicating them.
- "Stop" or a closed app continues where it stopped.
- "Delete" removes only the records written by this app.

## Install

Download `zepp-life-takeout.apk` from the [latest release](https://github.com/difeid/zepp-life-takeout/releases/latest) and open it on the phone (Android asks to allow installing unknown apps; Play Protect may warn: choose **Install anyway**). Release APKs are signed with the project key, so newer releases install over older ones.

## Build

Only needed for development.

**GitHub Actions**: pushes that change `android/` build the APK; download it from the run's **Artifacts**. In this repository it is signed with the release key, like the releases.

Local builds (Docker, Android Studio) are debug builds signed with a different key: uninstall the release version before installing one (the imported data stays in Health Connect and belongs to the app again after reinstalling).

**Docker**, from this folder (x86_64 host):

```bash
docker build -t zl-android-build .
docker run --rm -e HOST_UID=$(id -u) -e HOST_GID=$(id -g) \
  -v "$PWD":/project \
  -v zl-gradle-cache:/root/.gradle \
  -v zl-android-keys:/root/.android \
  zl-android-build
```

The APK is `app/build/outputs/apk/debug/app-debug.apk`. The `zl-android-keys` volume keeps the debug signing key, so new builds install over old ones.

**Android Studio**: open this folder and use **Build → Build APK(s)**.

Install with `adb install app-debug.apk`, or copy the APK to the phone and open it.

## Use

1. Copy `zl_health_connect.jsonl.gz` to the phone.
2. **Grant permissions** (allow all, including exercise routes), then **Choose file**.
3. Optionally enter a date range. Importing one month first is a good way to check the result in Health Connect.
4. **Import** and keep the app open; the screen stays on.
