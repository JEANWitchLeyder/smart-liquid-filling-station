"""MySQL connections are explicit and transaction scoped."""
import pymysql
from .config import env, canonical


def connect():
    return pymysql.connect(host=env("FILLING_DB_HOST", "127.0.0.1"),
                           port=int(env("FILLING_DB_PORT", "13306")),
                           user=env("FILLING_DB_USER", "filling_app"),
                           password=env("FILLING_DB_PASSWORD"),
                           database=env("FILLING_DB_NAME", "filling_lab"),
                           charset="utf8mb4", init_command="SET time_zone = '+00:00'",
                           cursorclass=pymysql.cursors.DictCursor, connect_timeout=2,
                           read_timeout=5, write_timeout=5,
                           ssl_disabled=False)


def browser_event(cur, kind, job, payload):
    cur.execute("INSERT INTO browser_events(event_type,job_id,payload_json,created_at) "
                "VALUES (%s,%s,%s,UTC_TIMESTAMP(6))", (kind, job, canonical(payload)))
