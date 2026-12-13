#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. scripts/runtime.sh
export FILL_PHP FILL_MYSQL_BASE FILL_MYSQLD FILL_MQTTD
export PYTHONPATH="$PWD/python"
export PYTHONPYCACHEPREFIX="$PWD/.local/pycache"
exec .venv/bin/python scripts/run_local.py "$@"
