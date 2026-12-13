#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
version=2.0.22
hash=2f752589ef7db40260b633fbdb536e9a04b446a315138d64a7ff3c14e2de6b68
vendor="$PWD/.local/vendor"
mamp="${FILLING_MAMP_LIBRARY:-/Applications/MAMP/Library}"
mkdir -p "$vendor"
archive="$vendor/mosquitto-$version.tar.gz"
if [ ! -f "$archive" ]; then
  curl -fsSL "https://mosquitto.org/files/source/mosquitto-$version.tar.gz" -o "$archive.part"
  mv "$archive.part" "$archive"
fi
printf '%s  %s\n' "$hash" "$archive" | shasum -a 256 -c
if [ ! -d "$vendor/mosquitto-$version" ]; then
  tar -xzf "$archive" -C "$vendor"
fi
cd "$vendor/mosquitto-$version"
make -j2 -C src WITH_TLS=yes WITH_TLS_PSK=no WITH_CJSON=no WITH_SYSTEMD=no \
  CPPFLAGS="-I$mamp/include" LDFLAGS="-L$mamp/lib -Wl,-rpath,$mamp/lib"
make -j2 -C apps/mosquitto_passwd WITH_TLS=yes WITH_TLS_PSK=no WITH_CJSON=no \
  CPPFLAGS="-I$mamp/include" LDFLAGS="-L$mamp/lib -Wl,-rpath,$mamp/lib"
