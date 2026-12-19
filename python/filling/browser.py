"""Browser edition of the lab for the public site.

The station worker, controllers, plant, model loader and paired comparison are the same classes the
local services use. Only the transport changes: MQTT, the SQLite spool and MySQL are replaced by
in-memory tables, and the HTTP routes of the PHP API are answered here with the same shapes and
validation messages. The browser runs this module in Pyodide; the tests run it in CPython.
"""
from collections import deque
import csv
from datetime import timedelta
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import random
import re
from uuid import uuid4

from .comparison import Pacer, Pair, comparison_predictor
from .config import ROOT, SCENARIOS, canonical, load_json
from .experiments import verified_run
from .ml import load_model
from .protocol import Envelope, job_hash, now, stamp, date
from .station import Station

STATION = "station-01"
MODES = ("timer", "fixed", "adaptive", "ml")
FILL_COLUMNS = ("id", "job_id", "ordinal", "status", "target_g", "cutoff_g", "settled_sensor_g",
                "reference_net_g", "error_g", "within_tolerance", "fill_duration_s", "cycle_duration_s",
                "fault_code", "model_id", "model_fallback", "origin", "started_at", "finished_at")
CSV_COLUMNS = ("origin", "id", "job_id", "mode", "ordinal", "status", "target_g", "cutoff_g", "settled_sensor_g",
               "reference_net_g", "error_g", "within_tolerance", "fill_duration_s", "cycle_duration_s",
               "fault_code", "model_id", "model_fallback", "started_at", "finished_at")
COMPARISON_SCENARIOS = ("nominal", "flow_shift", "delayed_noisy", "pump_delay", "sensor_noise")
COMPARISON_COLUMNS = ("origin", "notice", "comparison_id", "config_hash", "scenario", "trial", "trial_id", "id",
                      "station_id", "controller", "paired_seed", "model_id", "model_version", "model_sha256",
                      "status", "target_g", "tolerance_g", "cutoff_g", "stop_measured_g", "prediction_g",
                      "model_fallback", "runtime_fallbacks", "settled_sensor_g", "reference_net_g", "error_g",
                      "within_tolerance", "cycle_duration_s", "fault_code")
NOTICE = "SIMULATION — synthetic data"
UUID = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
EXPORTS = {"csv": "attempts.csv", "summary": "summaries.csv", "json": "summaries.json", "manifest": "manifest.json"}


class ApiError(Exception):
    def __init__(self, status, code, message, fields=None):
        super().__init__(message)
        self.status, self.code, self.fields = status, code, fields or {}


class Download:
    """A file response, like the CSV and JSON exports the PHP API streams."""
    def __init__(self, content, content_type, filename):
        self.content, self.content_type, self.filename = content, content_type, filename


def number(value, low, high):
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


def valid_uuid(value):
    return isinstance(value, str) and UUID.match(value) is not None


def seconds_since(value):
    return (now() - date(value)).total_seconds()


def csv_text(columns, rows):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        values = []
        for name in columns:
            value = row.get(name)
            if isinstance(value, bool):
                value = "true" if value else "false"
            elif value is None:
                value = ""
            elif isinstance(value, str) and re.match(r"^\s*[=+@-]", value):
                value = "'" + value
            values.append(value)
        writer.writerow(values)
    return out.getvalue()


class MemorySpool:
    """The station's outbox without SQLite. Events go straight to the in-browser gateway."""
    def __init__(self, outbox, limit):
        self.outbox, self.limit, self.active = outbox, limit, None
        self.acknowledgments = {}

    def available(self):
        return len(self.outbox) < self.limit - 10

    def set_active(self, document):
        self.active = document

    def enqueue(self, event):
        self.outbox.append(event)

    def acknowledge(self, command_id, event):
        self.acknowledgments[command_id] = canonical(event)
        self.enqueue(event)

    def acknowledgment(self, command_id):
        return self.acknowledgments.get(command_id)


class BrowserStation(Station):
    """Station.handle, begin, next_fill and record run unchanged. This class replaces the MQTT loop."""
    def __init__(self, config):
        self.config = config
        self.outbox = []
        self.spool = MemorySpool(self.outbox, config["spool_limit"])
        self.envelope = Envelope()
        self.job = self.fill = self.stop_command = None
        self.terminal_state = "IDLE"
        self.terminal_fault = None
        self.fault_job_id = None
        self.ordinal = 0
        self.running = True
        self.paused = False
        self.speed = config["speed"]
        self.model_cache = {}
        self.timer = load_json(ROOT / "config/timer_calibration.json")["coefficient_g_s"]
        self.credit = 0.0
        self.since_telemetry = self.since_status = math.inf

    def publish(self, event, retain=False):
        self.outbox.append(event)

    def run(self, wall_s):
        """One pass of Station.loop: the same 0.01 s physics steps, paced by elapsed wall time."""
        wall_s = min(max(wall_s, 0), 0.2)
        self.since_telemetry += wall_s
        self.since_status += wall_s
        if self.fill:
            if not self.paused:
                self.credit += wall_s * self.speed
                while self.fill and self.credit >= 0.01 - 1e-9:
                    self.credit -= 0.01
                    self.fill.advance()
                    if len(self.fill.trace) > len(self.visual_trace):
                        v = self.fill.visualization()
                        self.visual_trace.append([v["true_liquid_g"], v["simulated_flow_g_s"], v["stage_elapsed_s"]])
                    if self.fill.result:
                        self.record()
            else:
                self.credit = 0.0
            if self.fill and self.since_telemetry >= (0.5 if self.paused else 0.099):
                stop = self.fill.fill_stop
                p = {**self.fill.telemetry(), "visualization": self.fill.visualization(),
                     "stop_time_s": stop * self.fill.cfg.dt_s if stop is not None else None,
                     "job_id": self.job["job_id"], "fill_id": self.fill_id, "ordinal": self.ordinal}
                self.publish(self.envelope.make("telemetry", p, self.fill.time))
                self.since_telemetry = 0.0
        else:
            self.credit = 0.0
        if self.since_status >= 0.85:
            self.publish(self.envelope.make("status", self.status()), retain=True)
            self.since_status = 0.0


class Lab:
    def __init__(self, state=None):
        self.station_config = load_json(ROOT / "config/station.json")
        self.station = BrowserStation(self.station_config)
        self.token = str(uuid4())
        self.jobs, self.fills, self.commands = {}, {}, {}
        self.events = deque(maxlen=2000)
        self.event_id = 0
        self.telemetry = deque(maxlen=1200)
        self.row = {"id": STATION, "state": "OFFLINE", "online": 0, "active_job_id": None, "boot_id": None,
                    "last_seen_at": None, "revision": 0, "payload": None}
        self.models = {}
        self.experiments = {}
        self.runs, self.run_commands, self.bottles = {}, {}, {}
        self.worker = {"active_id": None, "seen_at": None}
        self.pair = None
        self.pacer = Pacer()
        self.register_models()
        self.import_experiments()
        if state:
            self.restore(state)

    # Registry and study imports mirror `filling register-model` and `filling import-results`.
    def register_models(self):
        folder = ROOT / self.station_config["models"]
        for path in sorted(folder.glob("ml-*")):
            _, metadata = load_model(path)
            self.models[metadata["id"]] = {
                "id": metadata["id"], "sha256": metadata["sha256"], "feature_schema": metadata["feature_order"],
                "metadata": metadata, "created_at": metadata["created_at"]}

    def import_experiments(self):
        path = ROOT / "artifacts/evaluation"
        if not (path / "manifest.json").is_file():
            return
        run, attempts = verified_run(path)
        if run["model_id"] not in self.models or self.models[run["model_id"]]["sha256"] != run["model_sha256"]:
            raise ValueError("Evaluation model differs from the registered artifact")
        self.experiments[run["id"]] = {
            "id": run["id"], "status": run["status"], "manifest": run, "config_hash": run["config_hash"],
            "source_revision": run["source_revision"], "created_at": run["frozen_at"],
            "completed_at": run["completed_at"], "path": path}

    # Persistence keeps finished records across page reloads. Running work is not resumed,
    # matching the local worker, which marks interrupted work after a restart.
    def state(self):
        runs = {k: v for k, v in self.runs.items() if v["status"] not in ("queued", "running", "paused")}
        return {"version": 1, "jobs": {k: v for k, v in self.jobs.items() if v["status"] not in ("queued", "running")},
                "fills": self.fills, "runs": runs,
                "bottles": {k: v for k, v in self.bottles.items() if v["run_id"] in runs}}

    def restore(self, state):
        if state.get("version") != 1:
            return
        self.jobs.update(state.get("jobs", {}))
        self.fills.update({k: v for k, v in state.get("fills", {}).items() if v["job_id"] in self.jobs})
        self.runs.update(state.get("runs", {}))
        self.bottles.update(state.get("bottles", {}))

    def emit(self, kind, job, payload):
        self.event_id += 1
        self.events.append({"id": self.event_id, "event_type": kind, "job_id": job, "payload": payload,
                            "created_at": stamp()})

    # ---- Simulation clock -------------------------------------------------------------------
    def tick(self, wall_s):
        self.dispatch()
        self.station.run(wall_s)
        self.ingest_all()
        self.exchange()
        if self.pair:
            self.pacer.advance(self.pair, wall_s)
            self.exchange()

    def dispatch(self):
        """The gateway's command outbox: expire stale commands, deliver the rest to the worker."""
        for cmd in sorted(self.commands.values(), key=lambda c: c["created_at"]):
            if cmd["status"] != "pending":
                continue
            if date(cmd["expires_at"]) <= now():
                cmd.update(status="expired", error_code="No worker acknowledgment before expiry")
                if cmd["action"] == "start_batch" and self.jobs[cmd["job_id"]]["status"] == "queued":
                    self.jobs[cmd["job_id"]].update(status="expired", finished_at=stamp())
                    if self.row["active_job_id"] == cmd["job_id"]:
                        self.row["active_job_id"] = None
                self.emit("command", cmd["job_id"], {"job_id": cmd["job_id"], "command_id": cmd["id"],
                                                     "action": cmd["action"], "status": "expired",
                                                     "reason": cmd["error_code"]})
                continue
            cmd.update(status="sent", sent_at=stamp(), retry_count=cmd["retry_count"] + 1)
            self.station.handle({"command_id": cmd["id"], "job_id": cmd["job_id"], "action": cmd["action"],
                                 "issued_at": cmd["created_at"], "expires_at": cmd["expires_at"],
                                 "parameters": cmd["parameters"]})

    def ingest_all(self):
        outbox = self.station.outbox
        while outbox:
            event = outbox.pop(0)
            p, kind = event["payload"], event["type"]
            if kind == "status":
                self.row.update(online=1 if p["online"] else 0, state=p["state"] if p["online"] else "OFFLINE",
                                boot_id=event["boot_id"], last_seen_at=stamp(), payload=p,
                                revision=self.row["revision"] + 1)
                self.emit("status", None, {**p, "received_at": self.row["last_seen_at"], "origin": "simulation"})
            elif kind == "telemetry":
                if p["job_id"] in self.jobs:
                    self.telemetry.append({"job_id": p["job_id"], "fill_id": p["fill_id"],
                                           "sim_time_s": event["sim_time_s"], "mass": p["measured_net_g"]})
                    self.emit("telemetry", p["job_id"], {**p, "sim_time_s": event["sim_time_s"], "origin": "simulation"})
            elif kind == "result":
                self.ingest_result(p)
            elif kind == "acknowledgment":
                self.ingest_ack(p)
            elif kind == "event":
                job = self.jobs.get(p["job_id"])
                if job and job["status"] in ("queued", "running", "expired"):
                    job.update(status=p["status"], finished_at=stamp())
                if self.row["active_job_id"] == p["job_id"]:
                    self.row["active_job_id"] = None
                self.emit("fault" if p["status"] in ("fault", "interrupted") else "status", p["job_id"], p)

    def ingest_result(self, p):
        job = self.jobs.get(p["job_id"])
        if (not job or p["target_g"] != job["target_g"] or p["tolerance_g"] != job["tolerance_g"]
                or p["ordinal"] > job["batch_size"] or p["model_id"] != job["model_id"]):
            raise ValueError("Result does not match its job")
        if p["id"] in self.fills:
            return
        row = {k: p[k] for k in FILL_COLUMNS if k in p}
        if p["status"] == "completed":
            row["error_g"] = p["reference_net_g"] - job["target_g"]
            row["within_tolerance"] = abs(row["error_g"]) <= job["tolerance_g"]
        row["true_net_g"] = p["true_net_g"]
        row["detail"] = {k: p[k] for k in ("prediction_g", "stop_time_s", "stop_measured_g",
                                          "prediction_clipped", "adaptive_clamp_hits")}
        row["detail"]["visual_trace"] = p["visual_trace"]
        if isinstance(p.get("anomaly"), dict):
            row["detail"]["anomaly"] = p["anomaly"]
        row["trace"] = p["trace"]
        self.fills[p["id"]] = row
        self.emit("result", p["job_id"], {k: v for k, v in p.items()
                                          if k not in {"true_net_g", "trace", "visual_trace"}})

    def ingest_ack(self, p):
        cmd = self.commands.get(p["command_id"])
        if not cmd or cmd["action"] != p["action"] or cmd["status"] in ("completed", "rejected"):
            return
        cmd.update(status=p["status"], error_code=p["reason"], detail=p, acked_at=stamp())
        job = self.jobs[p["job_id"]]
        if p["action"] == "start_batch":
            if p["status"] in ("accepted", "completed"):
                if job["status"] in ("queued", "expired"):
                    job.update(status="running", started_at=stamp())
                if self.row["active_job_id"] in (None, job["id"]) and job["status"] == "running":
                    self.row["active_job_id"] = job["id"]
            elif job["status"] == "queued":
                job.update(status=p["status"], finished_at=stamp())
                if self.row["active_job_id"] == job["id"]:
                    self.row["active_job_id"] = None
        self.emit("command", p["job_id"], p)

    # ---- Paired comparison worker (ComparisonWorker.exchange without SQL) ---------------------
    def exchange(self):
        self.worker["seen_at"] = stamp()
        active = self.worker["active_id"]
        if active is None:
            self.pair = None
            return
        run = self.runs[active]
        if self.pair is None and run["status"] == "queued":
            model = self.models.get(run["model_id"])
            predictor, info = comparison_predictor(run["model_id"], model["sha256"] if model else None)
            self.pair = Pair(run["id"], dict(run["config"]), predictor, info)
            self.pacer.credit = 0
        pair = self.pair
        if pair is None:
            return
        for cmd in sorted(self.run_commands.values(), key=lambda c: c["created_at"]):
            if cmd["run_id"] != pair.id or cmd["status"] != "pending":
                continue
            status, reason = "completed", None
            try:
                if cmd["action"] != "start":
                    pair.action(cmd["action"], cmd["parameters"])
            except ValueError as exc:
                status, reason = "rejected", str(exc)
            cmd.update(status=status, reason=reason, acknowledged_at=stamp())
        for bottle, trace in pair.pending:
            key = bottle["id"]
            self.bottles.setdefault(key, {"id": key, "run_id": pair.id, "trial": bottle["trial"],
                                          "side": bottle["station_id"], "payload": bottle, "trace": trace})
        pair.pending.clear()
        run.update(status=pair.status, snapshot=pair.snapshot(), updated_at=stamp())
        if pair.status not in ("running", "paused"):
            self.worker["active_id"] = None
            self.pair = None

    # ---- HTTP routes (backend/src/Api.php and ComparisonApi.php) ----------------------------
    def request(self, method, path, query=None, body=None):
        """Return (status, data). Data is a Download for file exports."""
        query = query or {}
        try:
            if body is not None and not isinstance(body, dict):
                raise ApiError(400, "malformed_json", "Expected a JSON object")
            data = self.route(method, path, query, body)
            return (202 if method == "POST" else 200), data
        except ApiError as exc:
            return exc.status, {"error": {"code": exc.code, "message": str(exc), "fields": exc.fields}}

    def route(self, method, path, query, body):
        if path == "/api/comparisons" or path.startswith("/api/comparisons/"):
            return self.comparison_route(method, path, body)
        if method == "GET":
            if path == "/api/health":
                return {"database": "ok", "origin": "simulation"}
            if path == "/api/bootstrap":
                return {"token": self.token, "origin": "simulation"}
            if path == "/api/station":
                return self.station_row()
            if path == "/api/scenarios":
                return {"nominal": "Nominal", "flow_shift": "Flow shift after two fills",
                        "delayed_noisy": "Delayed and noisy (outside training range)",
                        "fault_demo": "Fault demonstration"}
            m = re.fullmatch(r"/api/models/(ml-[a-f0-9]{24})/predictions", path)
            if m:
                rows = [f for f in self.live_fills() if f["model_id"] == m[1] and f["status"] == "completed"]
                return [{"id": f["id"], "origin": f["origin"], "settled_sensor_g": f["settled_sensor_g"],
                         "model_fallback": f["model_fallback"], "finished_at": f["finished_at"],
                         "prediction": f["detail"].get("prediction_g"), "stop": f["detail"].get("stop_measured_g")}
                        for f in rows[:50]]
            if path == "/api/ai-lab":
                report = ROOT / "artifacts/ai/report.json"
                if not report.is_file():
                    raise ApiError(404, "not_found", "Run the AI lab to create its report")
                return json.loads(report.read_text())
            if path == "/api/station/trace":
                return self.station_trace()
            if path == "/api/models":
                return [{**{k: v for k, v in model.items()},
                         "fallback_count": sum(1 for f in self.fills.values()
                                               if f["model_id"] == model["id"] and f["model_fallback"] is not None)}
                        for model in sorted(self.models.values(), key=lambda m: m["created_at"], reverse=True)]
            m = re.fullmatch(r"/api/jobs/([0-9a-f-]{36})", path)
            if m:
                return self.job(m[1])
            m = re.fullmatch(r"/api/commands/([0-9a-f-]{36})", path)
            if m:
                cmd = self.found(self.commands.get(m[1]))
                return {k: cmd.get(k) for k in ("id", "job_id", "action", "status", "expires_at", "sent_at",
                                                 "acked_at", "retry_count", "error_code", "detail")}
            if path == "/api/fills":
                return self.fill_page(query)
            if path == "/api/fills/export":
                rows = self.filtered(query)
                return Download(csv_text(CSV_COLUMNS, [self.public_fill(f) for f in rows]),
                                "text/csv; charset=utf-8", "simulated-fill-history.csv")
            m = re.fullmatch(r"/api/fills/([0-9a-f-]{36})(?:/(trace|evaluator))?", path)
            if m:
                fill = self.found(self.fills.get(m[1]))
                if m[2] == "evaluator":
                    return {"measurement": "Simulator ground truth", "id": fill["id"],
                            "true_net_g": fill["true_net_g"], "origin": fill["origin"]}
                if m[2] == "trace":
                    return {"id": fill["id"], "origin": fill["origin"], "detail": fill["detail"],
                            "trace": fill.get("trace")}
                return {**self.public_fill(fill), "detail": fill["detail"]}
            if path == "/api/events/poll":
                return self.poll(self.integer(query.get("after_id", "0"), 0, 2**63))
            if path == "/api/experiments":
                return [{k: e[k] for k in ("id", "status", "config_hash", "source_revision", "created_at",
                                           "completed_at")} for e in self.experiments.values()]
            m = re.fullmatch(r"/api/experiments/([0-9a-f-]{36})(/export)?", path)
            if m:
                experiment = self.found(self.experiments.get(m[1]))
                if m[2]:
                    name = EXPORTS.get(query.get("format", "csv"))
                    if not name:
                        raise ApiError(422, "invalid_export", "Unsupported export format")
                    kind = "application/json" if name.endswith(".json") else "text/csv; charset=utf-8"
                    return Download((experiment["path"] / name).read_text(), kind, "simulated-" + name)
                return {k: experiment[k] for k in ("id", "status", "manifest", "config_hash", "source_revision",
                                                   "created_at", "completed_at")} | {"origin": "simulation"}
        if method == "POST" and path == "/api/jobs":
            return self.create_job(body or {})
        m = re.fullmatch(r"/api/jobs/([0-9a-f-]{36})/commands", path)
        if method == "POST" and m:
            return self.create_command(m[1], body or {})
        raise ApiError(404, "not_found", "Endpoint not found")

    @staticmethod
    def found(row):
        if row is None:
            raise ApiError(404, "not_found", "Record not found")
        return row

    @staticmethod
    def integer(value, low, high):
        if not isinstance(value, str) or not value.isdigit() or not low <= int(value) <= high:
            raise ApiError(422, "invalid_integer", "Invalid page parameter")
        return int(value)

    def fresh(self):
        seen = self.row["last_seen_at"]
        return bool(self.row["online"] and seen and seconds_since(seen) <= 3)

    def station_row(self):
        job = self.jobs.get(self.row["active_job_id"]) or {}
        active = self.row["active_job_id"]
        return {**self.row, "mode": job.get("mode"), "model_id": job.get("model_id"), "target_g": job.get("target_g"),
                "tolerance_g": job.get("tolerance_g"), "batch_size": job.get("batch_size"),
                "job_status": job.get("status"), "scenario_id": job.get("scenario", {}).get("id"),
                "completed_count": sum(1 for f in self.fills.values()
                                       if f["job_id"] == active and f["status"] == "completed") if active else 0,
                "event_id": self.event_id or None, "origin": "simulation"}

    def station_trace(self):
        active = self.row["active_job_id"]
        rows = [t for t in self.telemetry if t["job_id"] == active]
        if not rows:
            return []
        fill = rows[-1]["fill_id"]
        latest = {}
        for row in rows:
            if row["fill_id"] == fill:
                latest[row["sim_time_s"]] = row
        points = sorted(latest.values(), key=lambda r: r["sim_time_s"])[-601:]
        return [{"origin": "simulation", "sim_time_s": r["sim_time_s"], "mass": json.dumps(r["mass"]),
                 "fill_id": fill} for r in points]

    def job(self, job_id):
        job = self.found(self.jobs.get(job_id))
        rows = [f for f in self.fills.values() if f["job_id"] == job_id]
        return {**job, "recorded_count": len(rows),
                "completed_count": sum(1 for f in rows if f["status"] == "completed")}

    def live_fills(self):
        rows = [f for f in self.fills.values() if self.jobs[f["job_id"]]["source"] == "live"]
        return sorted(rows, key=lambda f: (f["finished_at"], f["id"]), reverse=True)

    def public_fill(self, fill):
        return {**{k: fill.get(k) for k in FILL_COLUMNS}, "mode": self.jobs[fill["job_id"]]["mode"]}

    def filtered(self, query):
        rows = self.live_fills()
        for name, allowed, label, get in (
                ("job_id", valid_uuid, "job ID", lambda f: f["job_id"]),
                ("mode", lambda v: v in MODES, "controller", lambda f: self.jobs[f["job_id"]]["mode"]),
                ("status", lambda v: v in ("completed", "fault", "aborted", "interrupted"), "fill status",
                 lambda f: f["status"])):
            value = query.get(name)
            if value:
                if not allowed(value):
                    raise ApiError(422, "invalid_filter", f"Invalid {label}")
                rows = [f for f in rows if get(f) == value]
        return rows

    def fill_page(self, query):
        limit = self.integer(query.get("limit", "30"), 1, 100)
        rows = self.filtered(query)
        cursor = query.get("cursor")
        if cursor is not None:
            if not valid_uuid(cursor):
                raise ApiError(422, "invalid_cursor", "Invalid history cursor")
            last = self.found(self.fills.get(cursor))
            key = (last["finished_at"], last["id"])
            rows = [f for f in rows if (f["finished_at"], f["id"]) < key]
        page = rows[:limit]
        return {"items": [self.public_fill(f) for f in page],
                "next_cursor": page[-1]["id"] if len(rows) > limit else None}

    def poll(self, after):
        latest = self.event_id
        first = self.events[0]["id"] if self.events else None
        if after > 0 and (after > latest or (first and after < first - 1)):
            return [{"id": latest, "event_type": "reset_required", "payload": {"origin": "simulation"}}]
        start = after or max(0, latest - 150)
        return [e for e in self.events if e["id"] > start][:150]

    def add_command(self, job_id, action, parameters):
        command_id = str(uuid4())
        expires = (now() + timedelta(seconds=10)).isoformat(timespec="microseconds").replace("+00:00", "Z")
        self.commands[command_id] = {
            "id": command_id, "job_id": job_id, "action": action, "parameters": parameters, "status": "pending",
            "created_at": stamp(), "expires_at": expires, "sent_at": None, "acked_at": None, "retry_count": 0,
            "error_code": None, "detail": None}
        return command_id

    def create_job(self, data):
        target, size = data.get("target_g"), data.get("batch_size")
        mode, scenario = data.get("controller"), data.get("scenario_id")
        model = data.get("model_id") if mode == "ml" else None
        fields = {}
        if not number(target, 20, 200) or abs(target - round(target, 2)) > 1e-8:
            fields["target_g"] = "Enter 20 to 200 g with at most two decimal places."
        if type(size) is not int or not 1 <= size <= 100:
            fields["batch_size"] = "Enter an integer from 1 through 100."
        if mode not in MODES:
            fields["controller"] = "Select a listed controller."
        if not isinstance(scenario, str) or scenario not in SCENARIOS:
            fields["scenario_id"] = "Select a listed scenario."
        if mode == "ml" and (not isinstance(model, str) or model not in self.models):
            fields["model_id"] = "Select a registered model."
        if fields:
            raise ApiError(422, "validation", "Check the configuration", fields)
        if not self.fresh():
            raise ApiError(503, "stale_station", "Station data is stale. Check MQTT and the worker.")
        reported = self.row["payload"] or {}
        if self.row["active_job_id"] or reported.get("active_job_id") or self.row["state"] == "FAULT":
            raise ApiError(409, "station_busy", "The station is busy or has a fault to reset.")
        job_id = str(uuid4())
        seed = random.SystemRandom().randint(1, 9007199254740991)
        parameters = {"target_g": target, "controller": mode, "scenario_id": scenario, "batch_size": size,
                      "seed": seed, "model_id": model}
        parameters["config_hash"] = job_hash(parameters)
        self.jobs[job_id] = {"id": job_id, "station_id": STATION, "status": "queued", "mode": mode,
                             "target_g": target, "tolerance_g": 1, "batch_size": size, "scenario": {"id": scenario},
                             "seed": seed, "config_hash": parameters["config_hash"], "model_id": model,
                             "created_at": stamp(), "started_at": None, "finished_at": None, "source": "live"}
        command_id = self.add_command(job_id, "start_batch", parameters)
        self.row["active_job_id"] = job_id
        return {"job_id": job_id, "command_id": command_id}

    def create_command(self, job_id, data):
        action = data.get("action", "")
        if action not in ("stop_after_current", "abort", "reset_fault", "inject_fault", "pause", "resume", "speed"):
            raise ApiError(422, "invalid_action", "Choose a supported action")
        params = {}
        if action == "speed":
            speed = data.get("speed")
            if not number(speed, .5, 2) or float(speed) not in (.5, 1.0, 2.0):
                raise ApiError(422, "invalid_speed", "Choose 0.5×, 1× or 2×.")
            params = {"speed": speed}
        if action == "inject_fault":
            fault, duration = data.get("fault"), data.get("duration_s")
            if fault not in ("no_flow", "sensor_timeout", "settle_timeout", "partial_clog", "noise_burst") or not number(duration, 1, 30):
                raise ApiError(422, "invalid_fault", "Choose a supported fault and a duration from 1 to 30 s")
            params = {"fault": fault, "duration_s": duration}
        job = self.found(self.jobs.get(job_id) if self.jobs.get(job_id, {}).get("source") == "live" else None)
        if not self.fresh():
            raise ApiError(503, "stale_station", "The worker is unreachable. Remote abort cannot be guaranteed.")
        if action == "reset_fault":
            payload = self.row["payload"] or {}
            if self.row["state"] != "FAULT" or payload.get("fault_job_id") != job_id or self.row["active_job_id"]:
                raise ApiError(409, "no_fault", "There is no matching stationary fault")
        elif self.row["active_job_id"] != job_id or job["status"] != "running":
            raise ApiError(409, "inactive_job", "The job is not active")
        if action == "inject_fault" and job["scenario"]["id"] != "fault_demo":
            raise ApiError(422, "wrong_scenario", "Use the fault demonstration scenario")
        if any(c["job_id"] == job_id and c["action"] == action and c["status"] in ("pending", "sent", "accepted")
               for c in self.commands.values()):
            raise ApiError(409, "command_pending", "This command is already awaiting the worker")
        return {"command_id": self.add_command(job_id, action, params)}

    # ---- Comparison routes ---------------------------------------------------------------------
    def worker_row(self):
        seen = self.worker["seen_at"]
        return {"active_id": self.worker["active_id"], "seen_at": seen,
                "online": bool(seen and seconds_since(seen) <= 3)}

    def comparison_route(self, method, path, body):
        if path == "/api/comparisons" and method == "POST":
            return self.start_comparison(body or {})
        if path == "/api/comparisons" and method == "GET":
            items = sorted(self.runs.values(), key=lambda r: r["created_at"], reverse=True)[:30]
            return {"origin": "simulation", "worker": self.worker_row(),
                    "items": [{k: r[k] for k in ("id", "status", "config", "model_id", "created_at")} for r in items]}
        m = re.fullmatch(r"/api/comparisons/([0-9a-f-]{36})/commands", path)
        if method == "POST" and m:
            return self.change_comparison(m[1], body or {})
        m = re.fullmatch(r"/api/comparisons/commands/([0-9a-f-]{36})", path)
        if method == "GET" and m:
            cmd = self.found(self.run_commands.get(m[1]))
            return {k: cmd[k] for k in ("id", "run_id", "action", "status", "reason", "acknowledged_at")}
        m = re.fullmatch(r"/api/comparisons/([0-9a-f-]{36})", path)
        if method == "GET" and m:
            return self.comparison_detail(m[1])
        m = re.fullmatch(r"/api/comparisons/([0-9a-f-]{36})/export", path)
        if method == "GET" and m:
            data = self.comparison_detail(m[1])
            rows = []
            for row in data["bottles"]:
                row = {**row, "config_hash": data["config_hash"], "scenario": data["config"]["scenario"],
                       "notice": NOTICE, "runtime_fallbacks": "|".join(row.get("runtime_fallbacks") or [])}
                if row["station_id"] == "ml":
                    model = (data.get("snapshot") or {}).get("model", {})
                    row["model_version"], row["model_sha256"] = model.get("version", ""), model.get("sha256", "")
                rows.append(row)
            return Download(csv_text(COMPARISON_COLUMNS, rows), "text/csv; charset=utf-8", "simulated-comparison.csv")
        m = re.fullmatch(r"/api/comparisons/([0-9a-f-]{36})/bottles/([0-9a-f-]{36})", path)
        if method == "GET" and m:
            bottle = self.bottles.get(m[2])
            bottle = self.found(bottle if bottle and bottle["run_id"] == m[1] else None)
            payload = {k: v for k, v in bottle["payload"].items() if k != "true_net_g"}
            return {"payload": payload, "trace": bottle["trace"],
                    "evaluator": {"measurement": "Simulator ground truth", "true_net_g": bottle["payload"]["true_net_g"]}}
        raise ApiError(404, "not_found", "Comparison endpoint not found")

    def validate_comparison(self, data):
        fields = {}
        if not number(data.get("target_g"), 20, 200):
            fields["target_g"] = "Enter 20 through 200 g."
        if not number(data.get("tolerance_g"), .1, 10):
            fields["tolerance_g"] = "Enter 0.1 through 10 g."
        if data.get("mode") not in ("timer", "fixed", "adaptive"):
            fields["mode"] = "Choose a conventional controller."
        if data.get("scenario") not in COMPARISON_SCENARIOS:
            fields["scenario"] = "Choose a valid scenario."
        if type(data.get("batch_size")) is not int or not 1 <= data["batch_size"] <= 50:
            fields["batch_size"] = "Enter 1 through 50 trials."
        if type(data.get("seed")) is not int or not 0 <= data["seed"] <= 4294967295:
            fields["seed"] = "Enter an integer from 0 through 4294967295."
        if not number(data.get("speed"), .5, 2) or float(data["speed"]) not in (.5, 1.0, 2.0):
            fields["speed"] = "Choose 0.5×, 1× or 2×."
        if fields:
            raise ApiError(422, "validation", "Check the comparison settings", fields)
        return {"target_g": float(data["target_g"]), "tolerance_g": float(data["tolerance_g"]),
                "mode": data["mode"], "scenario": data["scenario"], "batch_size": data["batch_size"],
                "seed": data["seed"], "speed": float(data["speed"])}

    def comparison_command(self, run_id, action, parameters=None):
        command_id = str(uuid4())
        self.run_commands[command_id] = {"id": command_id, "run_id": run_id, "action": action,
                                         "parameters": parameters or {}, "status": "pending", "reason": None,
                                         "created_at": stamp(), "acknowledged_at": None}
        return command_id

    def start_comparison(self, data):
        cfg = self.validate_comparison(data)
        if not self.worker_row()["online"]:
            raise ApiError(503, "comparison_offline", "Comparison worker is unavailable")
        if self.worker["active_id"] is not None:
            raise ApiError(409, "comparison_active", "There is already an active comparison")
        model = max(self.models.values(), key=lambda m: (m["created_at"], m["id"]), default=None)
        hashed = {k: v for k, v in cfg.items() if k != "speed"}
        hashed.update(model_sha256=model["sha256"] if model else None, physics_dt_s=.01,
                      seed_namespace="paired-demonstration-v1")
        run_id = str(uuid4())
        self.runs[run_id] = {"id": run_id, "status": "queued", "config": cfg,
                             "config_hash": sha256(json.dumps(hashed, separators=(",", ":")).encode()).hexdigest(),
                             "model_id": model["id"] if model else None, "snapshot": None,
                             "created_at": stamp(), "updated_at": stamp()}
        self.worker["active_id"] = run_id
        return {"id": run_id, "command_id": self.comparison_command(run_id, "start")}

    def change_comparison(self, run_id, data):
        action = data.get("action")
        if action not in ("pause", "resume", "reset", "speed"):
            raise ApiError(422, "invalid_action", "Choose a valid comparison action")
        parameters = {}
        if action == "speed":
            speed = data.get("speed")
            if not number(speed, .5, 2) or float(speed) not in (.5, 1.0, 2.0):
                raise ApiError(422, "invalid_speed", "Choose 0.5×, 1× or 2×")
            parameters["speed"] = float(speed)
        if not self.worker_row()["online"]:
            raise ApiError(503, "comparison_offline", "Comparison worker is unavailable")
        if self.worker["active_id"] != run_id:
            raise ApiError(409, "comparison_inactive", "This comparison is no longer active")
        if any(c["run_id"] == run_id and c["status"] == "pending" for c in self.run_commands.values()):
            raise ApiError(409, "command_pending", "Wait for the worker to acknowledge the current command")
        return {"id": run_id, "command_id": self.comparison_command(run_id, action, parameters)}

    def comparison_detail(self, run_id):
        run = self.found(self.runs.get(run_id))
        records = [{k: v for k, v in b["payload"].items() if k != "true_net_g"}
                   for b in sorted(self.bottles.values(), key=lambda b: (b["trial"], b["side"]))
                   if b["run_id"] == run_id]
        summary = {}
        for side in ("conventional", "ml"):
            rows = [r for r in records if r["station_id"] == side]
            done = [r for r in rows if r["status"] == "completed"]
            count = len(done)
            summary[side] = {
                "completed": count, "faulted": sum(1 for r in rows if r["status"] == "fault"),
                "within": sum(1 for r in done if r["within_tolerance"] is True),
                "mae_g": sum(abs(r["error_g"]) for r in done) / count if count else None,
                "mean_cycle_s": sum(r["cycle_duration_s"] for r in done) / count if count else None}
        return {**run, "origin": "simulation", "bottles": records, "worker": self.worker_row(), "summary": summary}


def response(lab, method, path, query_json="{}", body_json=None):
    """JSON bridge for the browser worker."""
    status, data = lab.request(method, path, json.loads(query_json),
                               None if body_json is None else json.loads(body_json))
    if isinstance(data, Download):
        return json.dumps({"status": status, "download": {"content": data.content, "type": data.content_type,
                                                          "filename": data.filename}})
    if status < 400:
        data = {"data": data, "meta": {"request_id": str(uuid4())}}
    return json.dumps({"status": status, "body": data})
