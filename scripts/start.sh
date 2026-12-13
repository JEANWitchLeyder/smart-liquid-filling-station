#!/bin/sh
# First launch on macOS. Keep all generated state within the checkout.
set -eu
cd "$(dirname "$0")/.."
. scripts/runtime.sh
for tool in python3 npm make "$FILL_PHP" "$FILL_MYSQLD" "$FILL_MYSQL"; do
  command -v "$tool" >/dev/null || { echo "Missing $tool. See README.md prerequisites." >&2; exit 1; }
done
if [ ! -x .venv/bin/python ]; then python3 -m venv .venv; fi
if ! cmp -s requirements.lock .local/installed.lock; then
  mkdir -p .local
  .venv/bin/python -m pip install --disable-pip-version-check -r requirements.lock
  cp requirements.lock .local/installed.lock
fi
if [ ! -x "$FILL_MQTTD" ] || [ ! -x "$FILL_MQTTPASS" ]; then ./scripts/build-mosquitto.sh; fi
if ! cmp -s frontend/package-lock.json .local/frontend.lock || [ ! -x frontend/node_modules/.bin/vite ]; then
  npm --prefix frontend ci --no-fund --no-audit
  cp frontend/package-lock.json .local/frontend.lock
fi
npm --prefix frontend run build
if [ ! -f .local/db-ready ]; then
  if [ -f .env ] && grep -Eq '^(FILLING_.*PASSWORD|FILLING_API_TOKEN)=$' .env; then
    echo "Incomplete .env. Move the blank template aside so setup can generate private credentials." >&2
    exit 1
  fi
  ./scripts/setup-local.sh
fi
exec ./scripts/run-local.sh --load-study "$@"
