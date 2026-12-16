# Build environment for the Android app: JDK 17, Gradle and Android SDK 36.
#
#   docker build -t zl-android-build .
#   docker run --rm -e HOST_UID=$(id -u) -e HOST_GID=$(id -g) \
#     -v "$PWD":/project \
#     -v zl-gradle-cache:/root/.gradle \
#     -v zl-android-keys:/root/.android \
#     zl-android-build
#
# The APK ends up in app/build/outputs/apk/debug/app-debug.apk.
# zl-android-keys keeps the debug signing key, so new builds install over old ones.
FROM gradle:8.11.1-jdk17

ENV ANDROID_HOME=/opt/android
RUN apt-get update \
 && apt-get install -y --no-install-recommends unzip wget \
 && rm -rf /var/lib/apt/lists/* \
 && mkdir -p $ANDROID_HOME/cmdline-tools \
 && wget -q -O /tmp/tools.zip https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip \
 && unzip -q /tmp/tools.zip -d $ANDROID_HOME/cmdline-tools \
 && mv $ANDROID_HOME/cmdline-tools/cmdline-tools $ANDROID_HOME/cmdline-tools/latest \
 && rm /tmp/tools.zip \
 && yes | $ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager --licenses > /dev/null \
 && $ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager "platforms;android-36" "build-tools;36.0.0"

WORKDIR /project

# Build the debug APK and hand the files back to the host user.
# Pass another task as arguments, e.g. "gradle assembleRelease --no-daemon".
ENTRYPOINT ["bash", "-c", "${@:-gradle assembleDebug --no-daemon}; s=$?; chown -R ${HOST_UID:-0}:${HOST_GID:-0} /project; exit $s", "--"]
