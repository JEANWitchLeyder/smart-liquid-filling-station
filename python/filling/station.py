"""Single station. MQTT never participates in a local pump decision."""
import json
import logging
from queue import Empty, Full, Queue
import signal
from time import monotonic, sleep
from uuid import NAMESPACE_URL, uuid5

from .config import ROOT, canonical, derive, load_json, scenario_config
from .controllers import controller_for
from .protocol import (Envelope, ROOT_TOPIC, TOPICS, command, date, decode, mqtt_client,
                       now, stamp, start_client, uid)
from .simulation import Fill
from .spool import Spool

LOG = logging.getLogger(__name__)


class Station:
    def __init__(self, config):
        self.config = config
        self.spool = Spool(ROOT / config["spool"], config["spool_limit"])
        self.envelope = Envelope()
        self.inbox = Queue(256)
        self.job = self.fill = self.stop_command = None
        self.terminal_state = "IDLE"
        self.terminal_fault = None
        self.fault_job_id = None
        self.ordinal = 0
        self.sent = {}
        self.running = True
        self.paused = False
        self.speed = config["speed"]
        self.model_cache = {}
        self.timer = load_json(ROOT / "config/timer_calibration.json")["coefficient_g_s"]
        self._recover()
        self.client = mqtt_client("station", self._connect, self._message)
        offline = self.envelope.make("status", self.status(False))
        self.client.will_set(ROOT_TOPIC + "status", canonical(offline), qos=1, retain=True)

    def _recover(self):
        row = self.spool.db.execute("SELECT document FROM active").fetchone()
        if row:
            active = json.loads(row[0])
            with self.spool.db:
                self.spool.enqueue(self.envelope.make("event", {
                    "job_id": active["job_id"], "code": "JOB_INTERRUPTED",
                    "status": "interrupted", "fault_code": "WORKER_INTERRUPTED",
                }))
                if active.get("stop_command"):
                    self.ack(active["stop_command"], "rejected", "WORKER_INTERRUPTED")
                self.spool.set_active(None)

    def _connect(self, client, _data, _flags, reason, _properties):
        if not reason.is_failure:
            client.subscribe([(ROOT_TOPIC + name, 1) for name in ("commands", "receipts")])

    def _message(self, client, _data, message):
        try:
            self.inbox.put_nowait(message)
        except Full:
            LOG.warning("Worker inbox full; outbox commands remain retryable")
            if message.qos:
                client.ack(message.mid, message.qos)

    def status(self, online=True):
        return {
            "paused": self.paused, "speed": self.speed,
            "online": online, "boot_id": self.envelope.boot,
            "state": (self.fill.state if self.fill else self.terminal_state) if online else "OFFLINE",
            "active_job_id": self.job["job_id"] if self.job else None,
            "pump_on": bool(online and self.fill and self.fill.pump_on), "heartbeat_at": stamp(),
            "completed_count": self.ordinal - int(self.fill is not None),
            "fault_code": self.terminal_fault, "fault_job_id": self.fault_job_id,
        }

    def publish(self, event, retain=False):
        return self.client.publish(ROOT_TOPIC + TOPICS[event["type"]], canonical(event),
                                   qos=0 if event["type"] == "telemetry" else 1, retain=retain)

    def ack(self, p, status, reason=None, **details):
        event = self.envelope.make("acknowledgment", {
            "command_id": p["command_id"], "action": p["action"], "job_id": p["job_id"],
            "status": status, "reason": reason, **details})
        self.spool.acknowledge(p["command_id"], event)

    def model(self, model_id):
        if model_id not in self.model_cache:
            from .ml import load_model

            folder = ROOT / self.config["models"] / model_id
            known = load_json(folder / "metadata.json")
            if known.get("id") != model_id or known.get("origin") != "simulation":
                raise ValueError("Unknown model artifact")
            try:
                model, metadata = load_model(folder)
            except (OSError, ValueError):
                LOG.warning("Registered model %s is unavailable; using the fixed-weight fallback", model_id)
                return None
            if metadata["id"] != model_id:
                raise ValueError("Unknown model artifact")
            self.model_cache = {model_id: model}
        return self.model_cache[model_id]

    def anomaly_monitor(self):
        """A fresh live anomaly monitor per bottle, or None when the detector artifact is absent or invalid."""
        if not hasattr(self, "_anomaly"):
            self._anomaly = None
            try:
                from . import anomaly
                self._anomaly = anomaly.load(ROOT / "artifacts/ai/anomaly.json")
            except (OSError, ValueError, KeyError):
                LOG.warning("Anomaly detector unavailable; live alerts are off")
        if self._anomaly is None:
            return None
        from .anomaly import Monitor
        forest, meta = self._anomaly
        return Monitor(forest, meta["threshold"], meta["consecutive"])

    def begin(self, p):
        params = p["parameters"]
        predictor = None
        if params["controller"] == "ml":
            model_id = params["model_id"]
            if not (len(model_id) == 27 and model_id.startswith("ml-")
                    and all(char in "0123456789abcdef" for char in model_id[3:])):
                raise ValueError("Unknown model identifier")
            try:
                predictor = self.model(model_id)
            except (OSError, ValueError, ImportError):
                raise ValueError("Model artifact missing or invalid") from None
        self.controller = controller_for(params["controller"], params["target_g"], self.timer, predictor)
        self.paused, self.speed = False, self.config["speed"]
        self.job = p
        self.ordinal = 0
        self.terminal_state, self.terminal_fault, self.fault_job_id = "IDLE", None, None
        self.spool.set_active({"job_id": p["job_id"]})
        self.next_fill()
        self.ack(p, "completed")

    def next_fill(self):
        self.ordinal += 1
        p = self.job["parameters"]
        cfg = scenario_config(p["scenario_id"], self.ordinal)
        seed = derive("live", p["seed"], self.ordinal)
        self.fill = Fill(cfg, seed, p["target_g"], 1, self.controller)
        self.fill.monitor = self.anomaly_monitor()
        self.fill_id = str(uuid5(NAMESPACE_URL, f"filling:{self.job['job_id']}:{self.ordinal}"))
        self.visual_trace = []
        self.started_at = stamp()

    def handle(self, p):
        uid(p["command_id"])
        uid(p["job_id"])
        stored = self.spool.acknowledgment(p["command_id"])
        if stored:
            self.spool.enqueue(json.loads(stored))
            return
        try:
            command(p)
            if date(p["expires_at"]) <= now():
                self.ack(p, "expired", "COMMAND_EXPIRED")
                return
            action = p["action"]
            if action == "start_batch":
                if self.job:
                    raise ValueError("Station already has an active job")
                if self.terminal_state == "FAULT":
                    raise ValueError("Reset the station fault first")
                if not self.spool.available():
                    raise ValueError("Durable storage is full")
                self.begin(p)
            elif action == "reset_fault":
                if self.job or self.terminal_state != "FAULT" or self.fault_job_id != p["job_id"]:
                    raise ValueError("There is no matching idle fault to reset")
                self.terminal_state, self.terminal_fault, self.fault_job_id = "IDLE", None, None
                self.ack(p, "completed")
            elif not self.job or self.job["job_id"] != p["job_id"]:
                raise ValueError("Job is no longer active")
            elif action in ("pause", "resume", "speed"):
                if action == "speed":
                    self.speed = p["parameters"]["speed"]
                elif self.paused == (action == "pause"):
                    raise ValueError("Pacing state already changed")
                else:
                    self.paused = action == "pause"
                self.publish(self.envelope.make("status", self.status()), retain=True)
                self.ack(p, "completed", paused=self.paused, speed=self.speed, sim_time_s=self.fill.time)
            elif action == "abort":
                self.fill.abort()
                latency = max(0, (now() - date(p["issued_at"])).total_seconds() * 1000)
                self.ack(p, "completed", communication_latency_ms=round(latency, 1),
                         sim_time_s=self.fill.time, pump_on=False)
                self.record()
            elif action == "stop_after_current":
                if self.stop_command:
                    raise ValueError("A stop-after-current command is already pending")
                self.stop_command = p
                self.spool.set_active({"job_id": p["job_id"], "stop_command": p})
                self.ack(p, "accepted")
            elif action == "inject_fault":
                if self.job["parameters"]["scenario_id"] != "fault_demo":
                    raise ValueError("Fault injection requires a fault demonstration job")
                params = p["parameters"]
                self.fill.inject(params["fault"], params["duration_s"])
                self.ack(p, "completed")
        except (KeyError, TypeError, ValueError) as exc:
            if p.get("action") in {"start_batch", "abort", "stop_after_current", "reset_fault", "inject_fault", "pause", "resume", "speed"}:
                self.ack(p, "rejected", str(exc)[:240])

    def record(self):
        fill = self.fill
        job_id = self.job["job_id"]
        result = {"id": self.fill_id, "job_id": job_id, "ordinal": self.ordinal, **fill.result,
                  "model_id": self.job["parameters"].get("model_id"), "trace": fill.trace, "visual_trace": self.visual_trace,
                  "started_at": self.started_at, "finished_at": stamp()}
        self.spool.enqueue(self.envelope.make("result", result, fill.time))
        outcome = result["status"]
        capacity = self.spool.available()
        if (outcome == "completed" and capacity and not self.stop_command
                and self.ordinal < self.job["parameters"]["batch_size"]):
            self.next_fill()
            return
        if outcome == "completed" and not capacity and not self.stop_command:
            final = "stopped"
            code = "STORAGE_EXHAUSTED"
        else:
            final = "stopped" if self.stop_command and outcome == "completed" else outcome
            code = {"fault": "FILL_FAULT", "interrupted": "JOB_INTERRUPTED"}.get(final, "JOB_FINISHED")
        self.spool.enqueue(self.envelope.make("event", {
            "job_id": job_id, "code": code, "status": final, "fault_code": result["fault_code"],
            "attempts": self.ordinal}, fill.time))
        if self.stop_command:
            self.ack(self.stop_command, "completed" if outcome == "completed" else "rejected",
                     None if outcome == "completed" else final.upper())
        self.spool.set_active(None)
        self.paused, self.speed = False, self.config["speed"]
        self.fill = self.job = self.stop_command = None
        self.terminal_state = {"fault": "FAULT", "aborted": "ABORTED"}.get(final, "COMPLETE")
        self.terminal_fault = result["fault_code"]
        self.fault_job_id = job_id if self.terminal_state == "FAULT" else None

    def process_messages(self):
        for _ in range(24):
            try:
                message = self.inbox.get_nowait()
            except Empty:
                break
            try:
                if message.topic == ROOT_TOPIC + "receipts":
                    event_id = uid(json.loads(message.payload)["event_id"])
                    self.spool.remove(event_id)
                    self.sent.pop(event_id, None)
                elif message.topic == ROOT_TOPIC + "commands" and not message.retain:
                    event = decode(message.payload)
                    if event["type"] != "command":
                        raise ValueError("Wrong command type")
                    with self.spool.db:
                        self.handle(event["payload"])
            except (ValueError, KeyError, TypeError) as exc:
                LOG.warning("Discarded invalid message: %s", exc)
            if message.qos:
                self.client.ack(message.mid, message.qos)

    def flush(self):
        if not self.client.is_connected():
            return
        current = monotonic()
        rows = self.spool.db.execute("SELECT id, document FROM queue ORDER BY rowid LIMIT 20").fetchall()
        for event_id, document in rows:
            if current - self.sent.get(event_id, -100) >= 1:
                if self.publish(json.loads(document)).rc == 0:
                    self.sent[event_id] = current

    def loop(self):
        start_client(self.client)
        last_status = last_telemetry = last_spool = -100.0
        deadline = monotonic()
        try:
            while self.running:
                self.process_messages()
                current = monotonic()
                if self.fill:
                    # Change wall pacing only. Record geometry after the causal controller step.
                    if not self.paused:
                        self.fill.advance()
                        if len(self.fill.trace) > len(self.visual_trace):
                            v = self.fill.visualization()
                            self.visual_trace.append([v["true_liquid_g"], v["simulated_flow_g_s"], v["stage_elapsed_s"]])
                    if self.fill.result:
                        with self.spool.db:
                            self.record()
                    elif current - last_telemetry >= (0.5 if self.paused else 0.099) and self.client.is_connected():
                        stop = self.fill.fill_stop
                        p = {**self.fill.telemetry(), "visualization": self.fill.visualization(),
                             "stop_time_s": stop * self.fill.cfg.dt_s if stop is not None else None, "job_id": self.job["job_id"],
                             "fill_id": self.fill_id, "ordinal": self.ordinal}
                        self.publish(self.envelope.make("telemetry", p, self.fill.time))
                        last_telemetry = current
                if current - last_status >= 0.85 and self.client.is_connected():
                    self.publish(self.envelope.make("status", self.status()), retain=True)
                    last_status = current
                if current - last_spool >= 0.10:
                    self.flush()
                    last_spool = current
                delay = 0.01 / self.speed
                deadline = max(deadline + delay, monotonic() - delay)
                sleep(max(0, deadline - monotonic()))
        finally:
            if self.fill:
                self.fill.abort("WORKER_INTERRUPTED")
                with self.spool.db:
                    self.record()
            if self.client.is_connected():
                token = self.publish(self.envelope.make("status", self.status(False)), retain=True)
                if token.rc == 0:
                    token.wait_for_publish(0.5)
                self.flush()
            self.client.disconnect()
            self.client.loop_stop()


def run(config):
    logging.basicConfig(level=logging.INFO)
    station = Station(config)
    def stop(*_):
        station.running = False
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    station.loop()
