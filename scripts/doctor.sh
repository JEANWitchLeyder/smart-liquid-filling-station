#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
uname -m
if command -v sw_vers >/dev/null; then sw_vers; fi
python3 --version
node --version
npm --version
. scripts/runtime.sh
"$FILL_PHP" -n --version | head -1
"$FILL_PHP" -n -r 'exit(extension_loaded("pdo_mysql") ? 0 : 1);'
"$FILL_MYSQLD" --no-defaults --version
if [ -x "$FILL_MQTTD" ]; then "$FILL_MQTTD" -h | head -1; else echo "Run scripts/build-mosquitto.sh"; fi
if [ -x .venv/bin/python ]; then .venv/bin/python -m pip --disable-pip-version-check check; fi
