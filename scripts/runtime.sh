# Source from the project root. Overrides can point to standalone native tools.
FILL_PHP="${FILL_PHP:-/Applications/MAMP/bin/php/php8.4.15/bin/php}"
FILL_MYSQL_BASE="${FILL_MYSQL_BASE:-/Applications/MAMP/Library/bin/mysql80}"
FILL_MYSQLD="${FILL_MYSQLD:-$FILL_MYSQL_BASE/bin/mysqld}"
FILL_MYSQL="${FILL_MYSQL:-$FILL_MYSQL_BASE/bin/mysql}"
FILL_MQTTD="${FILL_MQTTD:-$PWD/.local/vendor/mosquitto-2.0.22/src/mosquitto}"
FILL_MQTTPASS="${FILL_MQTTPASS:-$PWD/.local/vendor/mosquitto-2.0.22/apps/mosquitto_passwd/mosquitto_passwd}"
