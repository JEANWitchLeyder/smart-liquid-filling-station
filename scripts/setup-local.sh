#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. scripts/runtime.sh
umask 077
mkdir -p .local/db .local/broker
if [ ! -f .env ]; then
  python3 - <<'PY'
import os
from pathlib import Path
from secrets import token_hex
secrets = {"DB_PASSWORD", "STATION_PASSWORD", "GATEWAY_PASSWORD", "API_TOKEN"}
values = {}
for line in Path(".env.example").read_text().splitlines():
    if line.startswith("FILLING_"):
        key, value = line.split("=", 1)
        values[key] = os.environ.get(key) or (token_hex(32) if key.removeprefix("FILLING_") in secrets else value)
with Path(".env").open("x") as output:
    output.writelines(f"{key}={value}\n" for key, value in values.items())
PY
fi
set -a
. ./.env
set +a
if [ ! -s .local/broker/passwords ]; then
  "$FILL_MQTTPASS" -b -c .local/broker/passwords station "$FILLING_STATION_PASSWORD"
  "$FILL_MQTTPASS" -b .local/broker/passwords gateway "$FILLING_GATEWAY_PASSWORD"
fi
cat > .local/broker/acl <<'ACL'
user station
topic read filling/v1/stations/station-01/commands
topic read filling/v1/stations/station-01/receipts
topic write filling/v1/stations/station-01/telemetry
topic write filling/v1/stations/station-01/results
topic write filling/v1/stations/station-01/events
topic write filling/v1/stations/station-01/status
topic write filling/v1/stations/station-01/acknowledgments

user gateway
topic read filling/v1/stations/station-01/telemetry
topic read filling/v1/stations/station-01/results
topic read filling/v1/stations/station-01/events
topic read filling/v1/stations/station-01/status
topic read filling/v1/stations/station-01/acknowledgments
topic write filling/v1/stations/station-01/commands
topic write filling/v1/stations/station-01/receipts
ACL
cat > .local/broker/mosquitto.conf <<CONF
listener $FILLING_MQTT_PORT 127.0.0.1
allow_anonymous false
password_file $PWD/.local/broker/passwords
acl_file $PWD/.local/broker/acl
persistence true
persistence_location $PWD/.local/broker/
autosave_interval 5
max_queued_messages 4096
message_size_limit 65536
CONF
if [ ! -d .local/db/mysql ]; then
  "$FILL_MYSQLD" --no-defaults --initialize-insecure --basedir="$FILL_MYSQL_BASE" --datadir="$PWD/.local/db" > .local/mysql-init.log 2>&1
fi
if [ ! -f .local/db-ready ]; then
  case "$FILLING_DB_NAME:$FILLING_DB_USER:$FILLING_DB_PASSWORD" in *[!a-zA-Z0-9_:]*) echo "Use letters, numbers and underscores for local MySQL settings." >&2; exit 1 ;; esac
  mysql_socket="$PWD/.local/mysql.sock"
  "$FILL_MYSQLD" --no-defaults --basedir="$FILL_MYSQL_BASE" --datadir="$PWD/.local/db" \
    --socket="$mysql_socket" --pid-file="$PWD/.local/mysql.pid" --skip-networking --mysqlx=OFF > .local/mysql-setup.log 2>&1 &
  setup_pid=$!
  trap 'kill "$setup_pid" 2>/dev/null || true; wait "$setup_pid" 2>/dev/null || true' EXIT
  attempts=0
  until "$FILL_MYSQL" --no-defaults -S "$mysql_socket" -u root -e 'SELECT 1' >/dev/null 2>&1; do
    attempts=$((attempts + 1))
    if [ "$attempts" -ge 60 ] || ! kill -0 "$setup_pid" 2>/dev/null; then
      echo "MySQL setup did not start. See .local/mysql-setup.log." >&2
      exit 1
    fi
    sleep 0.5
  done
  "$FILL_MYSQL" --no-defaults -S "$mysql_socket" -u root <<SQL
CREATE DATABASE IF NOT EXISTS \`$FILLING_DB_NAME\` CHARACTER SET utf8mb4;
CREATE USER IF NOT EXISTS '$FILLING_DB_USER'@'127.0.0.1' IDENTIFIED WITH mysql_native_password BY '$FILLING_DB_PASSWORD';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, REFERENCES ON \`$FILLING_DB_NAME\`.* TO '$FILLING_DB_USER'@'127.0.0.1';
SQL
  # A socket-only root login is used on first initialization, then locked.
  "$FILL_MYSQL" --no-defaults -S "$mysql_socket" -u root -e "ALTER USER 'root'@'localhost' ACCOUNT LOCK"
  touch .local/db-ready
fi
echo "Project services configured under .local/"
