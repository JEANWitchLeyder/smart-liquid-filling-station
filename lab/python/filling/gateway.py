"""Transactional MQTT ingress, durable browser events and the command outbox."""
import json
import logging
from queue import Empty, Full, Queue
import signal
from time import monotonic, sleep

import pymysql

from .config import canonical
from .db import browser_event, connect
from .protocol import (Envelope, ROOT_TOPIC, STATION, TOPICS, date, decode, mqtt_client,
                       mysql_time, now, start_client, validate_payload)

LOG = logging.getLogger(__name__)
DURABLE = {"result", "event", "acknowledgment"}


def _sql_date(value):
    return value.isoformat(timespec="microseconds") + "Z"


class Gateway:
    def __init__(self, config):
        self.config = config
        self.envelope = Envelope()
        self.inbox = Queue(2048)
        self.client = mqtt_client("gateway", self._connect, self._message)
        self.running = True
        self.db = None

    def _connect(self, client, _data, _flags, reason, _properties):
        if not reason.is_failure:
            client.subscribe([(ROOT_TOPIC + TOPICS[k], 0 if k == "telemetry" else 1)
                              for k in ("telemetry", "result", "event", "status", "acknowledgment")])

    def _message(self, client, _data, message):
        try:
            self.inbox.put_nowait(message)
        except Full:
            if message.qos:
                client.ack(message.mid, message.qos)

    def _status(self, cur, e, p):
        # A retained heartbeat must still be recent. A will is valid only for the active boot.
        if p["online"]:
            if abs((now() - date(p["heartbeat_at"])).total_seconds()) > 3:
                return
            cur.execute("UPDATE stations SET online=1,state=%s,boot_id=%s,last_seen_at=UTC_TIMESTAMP(6),"
                        "status_at=%s,revision=revision+1,payload_json=%s WHERE id=%s "
                        "AND (status_at IS NULL OR status_at < %s)",
                        (p["state"], e["boot_id"], mysql_time(e["timestamp"]), canonical(p), STATION,
                         mysql_time(e["timestamp"])))
        else:
            cur.execute("UPDATE stations SET online=0,state='OFFLINE',revision=revision+1,payload_json=%s "
                        "WHERE id=%s AND boot_id=%s AND online=1",
                        (canonical(p), STATION, e["boot_id"]))
        if cur.rowcount:
            browser_event(cur, "status", None, {**p, "received_at": now().isoformat(), "origin": "simulation"})

    def _telemetry(self, cur, e, p):
        if abs((now() - date(e["timestamp"])).total_seconds()) > 3:
            return
        cur.execute("SELECT id FROM jobs WHERE id=%s", (p["job_id"],))
        if not cur.fetchone():
            return
        cur.execute("INSERT IGNORE INTO telemetry(station_id,job_id,fill_id,boot_id,sequence,sim_time_s,"
                    "received_at,payload_json) VALUES (%s,%s,%s,%s,%s,%s,UTC_TIMESTAMP(6),%s)",
                    (STATION, p["job_id"], p["fill_id"], e["boot_id"], e["sequence"], e["sim_time_s"],
                     canonical(p)))
        if cur.rowcount:
            browser_event(cur, "telemetry", p["job_id"],
                          {**p, "sim_time_s": e["sim_time_s"], "origin": "simulation"})

    def _result(self, cur, p):
        cur.execute("SELECT target_g,tolerance_g,batch_size,model_id FROM jobs WHERE id=%s", (p["job_id"],))
        job = cur.fetchone()
        if (not job or p["target_g"] != job["target_g"] or p["tolerance_g"] != job["tolerance_g"]
                or p["ordinal"] > job["batch_size"] or p["model_id"] != job["model_id"]):
            raise ValueError("Result does not match its job")
        columns = ("id", "job_id", "ordinal", "status", "target_g", "cutoff_g", "settled_sensor_g",
                   "reference_net_g", "true_net_g", "error_g", "within_tolerance", "fill_duration_s",
                   "cycle_duration_s", "fault_code", "model_id", "model_fallback", "origin")
        detail = {k: p[k] for k in ("prediction_g", "stop_time_s", "stop_measured_g",
                                   "prediction_clipped", "adaptive_clamp_hits")}
        if "visual_trace" in p:
            detail["visual_trace"] = p["visual_trace"]
        if isinstance(p.get("anomaly"), dict):
            detail["anomaly"] = p["anomaly"]
        values = [p[c] for c in columns]
        if p["status"] == "completed":
            error = p["reference_net_g"] - job["target_g"]
            values[columns.index("error_g")] = error
            values[columns.index("within_tolerance")] = abs(error) <= job["tolerance_g"]
        params = (*values, mysql_time(p["started_at"]), mysql_time(p["finished_at"]),
                  canonical(detail), canonical(p["trace"]))
        cur.execute("SELECT id FROM fills WHERE job_id=%s AND ordinal=%s", (p["job_id"], p["ordinal"]))
        existing = cur.fetchone()
        if existing:
            if existing["id"] != p["id"]:
                raise ValueError("Fill identity does not match the already recorded ordinal")
            return
        cur.execute(f"INSERT INTO fills({','.join(columns)},started_at,finished_at,detail_json,trace_json) "
                    f"VALUES ({','.join(['%s'] * len(params))})", params)
        public = {k: v for k, v in p.items() if k not in {"true_net_g", "trace", "visual_trace"}}
        browser_event(cur, "result", p["job_id"], public)

    def _acknowledgment(self, cur, p):
        cur.execute("SELECT id, action, status FROM commands WHERE id=%s AND job_id=%s FOR UPDATE",
                    (p["command_id"], p["job_id"]))
        command = cur.fetchone()
        if not command or command["action"] != p["action"]:
            raise ValueError("Acknowledgment does not match a queued command")
        if command["status"] in {"completed", "rejected"}:
            return
        cur.execute("UPDATE commands SET status=%s,error_code=%s,detail_json=%s,acked_at=UTC_TIMESTAMP(6) "
                    "WHERE id=%s", (p["status"], p["reason"], canonical(p), p["command_id"]))
        job_id = p["job_id"]
        if p["action"] == "start_batch":
            if p["status"] in {"accepted", "completed"}:
                cur.execute("UPDATE jobs SET status='running',started_at=UTC_TIMESTAMP(6) "
                            "WHERE id=%s AND status IN ('queued','expired')", (job_id,))
                cur.execute("UPDATE stations SET active_job_id=%s WHERE id=%s AND "
                            "(active_job_id IS NULL OR active_job_id=%s) AND "
                            "EXISTS(SELECT 1 FROM jobs WHERE id=%s AND status='running')",
                            (job_id, STATION, job_id, job_id))
            else:
                cur.execute("UPDATE jobs SET status=%s,finished_at=UTC_TIMESTAMP(6) "
                            "WHERE id=%s AND status='queued'", (p["status"], job_id))
                if cur.rowcount:
                    cur.execute("UPDATE stations SET active_job_id=NULL WHERE id=%s AND active_job_id=%s",
                                (STATION, job_id))
        browser_event(cur, "command", job_id, p)

    def ingest(self, e):
        p, kind = e["payload"], e["type"]
        with self.db.cursor() as cur:
            if kind in DURABLE:
                cur.execute("INSERT IGNORE INTO processed_events VALUES (%s,UTC_TIMESTAMP(6))", (e["event_id"],))
                if not cur.rowcount:
                    return
            if kind == "status":
                self._status(cur, e, p)
            elif kind == "telemetry":
                self._telemetry(cur, e, p)
            elif kind == "result":
                self._result(cur, p)
            elif kind == "acknowledgment":
                self._acknowledgment(cur, p)
            elif kind == "event":
                job_id = p["job_id"]
                cur.execute("UPDATE jobs SET status=%s,finished_at=UTC_TIMESTAMP(6) "
                            "WHERE id=%s AND status IN ('queued','running','expired')", (p["status"], job_id))
                cur.execute("UPDATE stations SET active_job_id=NULL WHERE id=%s AND active_job_id=%s",
                            (STATION, job_id))
                browser_event(cur, "fault" if p["status"] in ("fault", "interrupted") else "status",
                              job_id, p)

    def dispatch(self):
        with self.db.cursor() as cur:
            cur.execute("SELECT id,job_id,action,payload_json,created_at,expires_at FROM commands "
                        "WHERE status IN ('pending','sent') AND (expires_at <= UTC_TIMESTAMP(6) "
                        "OR sent_at IS NULL OR sent_at <= TIMESTAMPADD(MICROSECOND,%s,UTC_TIMESTAMP(6))) "
                        "ORDER BY created_at LIMIT 40 FOR UPDATE",
                        (-int(self.config["retry_s"] * 1e6),))
            for cmd in cur.fetchall():
                command_id, job_id = cmd["id"], cmd["job_id"]
                expiry = _sql_date(cmd["expires_at"])
                if date(expiry) <= now():
                    p = {"job_id": job_id, "command_id": command_id, "action": cmd["action"],
                         "status": "expired", "reason": "No worker acknowledgment before expiry"}
                    cur.execute("UPDATE commands SET status='expired',error_code=%s WHERE id=%s",
                                (p["reason"], command_id))
                    if cmd["action"] == "start_batch":
                        cur.execute("UPDATE jobs SET status='expired',finished_at=UTC_TIMESTAMP(6) "
                                    "WHERE id=%s AND status='queued'", (job_id,))
                        if cur.rowcount:
                            cur.execute("UPDATE stations SET active_job_id=NULL WHERE id=%s AND active_job_id=%s",
                                        (STATION, job_id))
                    browser_event(cur, "command", job_id, p)
                elif self.client.is_connected():
                    p = {"command_id": command_id, "job_id": job_id, "action": cmd["action"],
                         "issued_at": _sql_date(cmd["created_at"]), "expires_at": expiry,
                         "parameters": json.loads(cmd["payload_json"])}
                    msg = canonical(self.envelope.make("command", p))
                    if self.client.publish(ROOT_TOPIC + "commands", msg, qos=1, retain=False).rc == 0:
                        cur.execute("UPDATE commands SET status='sent',sent_at=UTC_TIMESTAMP(6),"
                                    "retry_count=retry_count+1 WHERE id=%s", (command_id,))

    def read_messages(self):
        for _ in range(80):
            try:
                msg = self.inbox.get_nowait()
            except Empty:
                return
            try:
                e = decode(msg.payload)
                if e["type"] == "command" or msg.topic != ROOT_TOPIC + TOPICS.get(e["type"], ""):
                    raise ValueError("Invalid MQTT topic")
                validate_payload(e)
                self.ingest(e)
                self.db.commit()
                if e["type"] in DURABLE:
                    receipt = canonical({"event_id": e["event_id"]})
                    self.client.publish(ROOT_TOPIC + "receipts", receipt, qos=1, retain=False)
            except (KeyError, TypeError, ValueError) as exc:
                self.db.rollback()
                LOG.warning("Rejected MQTT message: %s", exc)
            if msg.qos:
                self.client.ack(msg.mid, msg.qos)

    def clean(self):
        with self.db.cursor() as cur:
            for table, field, hours in (("telemetry", "received_at", self.config["telemetry_hours"]),
                                        ("browser_events", "created_at", 24),
                                        ("processed_events", "received_at", 72)):
                cur.execute(f"DELETE FROM {table} WHERE {field} < TIMESTAMPADD(HOUR,%s,UTC_TIMESTAMP(6)) "
                            f"ORDER BY {field} LIMIT 5000", (-hours,))

    def loop(self):
        start_client(self.client)
        next_dispatch = next_cleanup = 0
        try:
            while self.running:
                try:
                    if self.db is None:
                        self.db = connect()
                    self.read_messages()
                    current = monotonic()
                    if current >= next_dispatch:
                        self.dispatch()
                        self.db.commit()
                        next_dispatch = current + 0.2
                    if current >= next_cleanup:
                        self.clean()
                        self.db.commit()
                        next_cleanup = current + 30
                    sleep(0.035)
                except pymysql.MySQLError as exc:
                    LOG.warning("MySQL unavailable or transaction failed: %s", exc.args[0])
                    if self.db and self.db.open:
                        self.db.close()
                    self.db = None
                    sleep(1)
        finally:
            if self.db and self.db.open:
                self.db.close()
            self.client.disconnect()
            self.client.loop_stop()


def run(config):
    logging.basicConfig(level=logging.INFO)
    gateway = Gateway(config)
    def stop(*_):
        gateway.running = False
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    gateway.loop()
