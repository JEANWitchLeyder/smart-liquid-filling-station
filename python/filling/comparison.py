"""Real-time paired demonstration using the production simulator and controllers."""
from collections import deque
import signal
from time import monotonic, sleep
from uuid import NAMESPACE_URL, uuid5

from .config import ROOT, canonical, derive, load_json, numeric, scenario_config
from .controllers import controller_for
from .ml import load_model
from .simulation import Fill

DT = 0.01
SPEEDS = (0.5, 1.0, 2.0)
SIDES = ("conventional", "ml")
SCENARIOS = ("nominal", "flow_shift", "delayed_noisy", "pump_delay", "sensor_noise")
REFERENCE_DENSITY = 1.0
BOTTLE_RADIUS_CM = 2.4
BOTTLE_HEIGHT_CM = 13.0


def identifier(*parts):
    return str(uuid5(NAMESPACE_URL, "filling-comparison:" + ":".join(map(str, parts))))


def model_path(model_id):
    import re
    if not isinstance(model_id, str) or not re.fullmatch(r"ml-[a-f0-9]{24}", model_id):
        raise ValueError("Invalid model ID")
    models = load_json(ROOT / "config/station.json")["models"]
    return ROOT / models / model_id


def comparison_predictor(model_id, registered_sha):
    if not model_id:
        return None, {"status": "unavailable", "message": "No trained model is registered. Fixed-weight fallback."}
    try:
        predictor, metadata = load_model(model_path(model_id))
        if metadata["id"] != model_id or metadata["sha256"] != registered_sha:
            raise ValueError("Registry and artifact mismatch")
        return predictor, {"status": "ready", "id": model_id, "name": metadata["selected_name"],
                           "version": metadata["format_version"], "sha256": metadata["sha256"]}
    except (OSError, ValueError, TypeError, KeyError):
        return None, {"status": "unavailable", "id": model_id,
                      "message": "Registered artifact is missing or incompatible. Fixed-weight fallback."}


def validate(config):
    if not numeric(config.get("target_g"), 20, 200) or not numeric(config.get("tolerance_g"), .1, 10):
        raise ValueError("Invalid target or tolerance")
    if config.get("mode") not in ("timer", "fixed", "adaptive") or config.get("scenario") not in SCENARIOS:
        raise ValueError("Invalid controller or scenario")
    if type(config.get("batch_size")) is not int or not 1 <= config["batch_size"] <= 50:
        raise ValueError("Invalid batch size")
    if type(config.get("seed")) is not int or not 0 <= config["seed"] <= 4294967295:
        raise ValueError("Invalid seed")
    if type(config.get("speed")) not in (float, int) or config["speed"] not in SPEEDS:
        raise ValueError("Invalid playback speed")


class Pair:
    def __init__(self, run_id, config, predictor=None, model=None):
        validate(config)
        self.id = run_id
        self.config = config
        self.speed = config["speed"]
        self.model = model or {"status": "unavailable"}
        self.status = "running"
        self.ticks = 0
        self.trial = 0
        self.next_trial_at = None
        self.pending = []
        self.frames = deque(maxlen=12)
        self.recorded = set()
        self.fallbacks = set()
        timer = load_json(ROOT / "config/timer_calibration.json")["coefficient_g_s"]
        self.modes = {"conventional": config["mode"], "ml": "ml"}
        self.controllers = {
            side: controller_for(mode, config["target_g"], timer, predictor if side == "ml" else None)
            for side, mode in self.modes.items()
        }
        self.start_trial()

    def start_trial(self):
        self.trial += 1
        self.trial_id = identifier(self.id, self.trial)
        # Mode and run ID are excluded so reruns have identical plant and sensor streams.
        self.seed = derive("paired-demonstration-v1", self.config["seed"], self.config["scenario"], self.trial)
        cfg = scenario_config(self.config["scenario"], self.trial, DT)
        self.fills = {side: Fill(cfg, self.seed, self.config["target_g"], self.config["tolerance_g"], controller)
                      for side, controller in self.controllers.items()}
        self.frames.clear()
        self.fallbacks.clear()
        self.next_trial_at = None
        self.capture()

    def action(self, action, params):
        if self.status not in {"running", "paused"}:
            raise ValueError("Comparison has already ended")
        if action == "pause" and self.status == "running":
            self.status = "paused"
            self.capture()
        elif action == "resume" and self.status == "paused":
            self.status = "running"
        elif action == "speed" and type(params.get("speed")) in (int, float) and params["speed"] in SPEEDS:
            self.speed = params["speed"]
        elif action == "reset":
            for side, fill in self.fills.items():
                if fill.result is None:
                    fill.abort()
                    self.save(side, fill)
            self.status = "canceled"
            self.capture()
        else:
            raise ValueError("Action is unavailable in the current state")

    def save(self, side, fill):
        key = self.trial, side
        if key in self.recorded:
            return
        self.recorded.add(key)
        bottle = {"id": identifier(self.trial_id, side), "trial_id": self.trial_id,
                  "trial": self.trial, "comparison_id": self.id, "station_id": side,
                  "controller": self.modes[side], "paired_seed": str(self.seed),
                  "model_id": self.model.get("id") if side == "ml" else None, **fill.result}
        if side == "ml":
            bottle["runtime_fallbacks"] = sorted(self.fallbacks)
        self.pending.append((bottle, fill.trace))

    def step(self):
        if self.status != "running":
            return
        self.ticks += 1
        if self.next_trial_at is not None:
            if self.ticks >= self.next_trial_at:
                self.start_trial()
            return
        stage_changed = False
        for side, fill in self.fills.items():
            if fill.result is None:
                previous_stage = fill.state
                fill.advance()
                stage_changed |= fill.state != previous_stage
                if side == "ml" and fill.decision and fill.decision.fallback in {"missing_model", "inference_failure"}:
                    self.fallbacks.add(fill.decision.fallback)
                if fill.result is not None:
                    self.save(side, fill)
        if stage_changed or self.ticks % 10 == 0:
            self.capture()
        if all(fill.result for fill in self.fills.values()):
            if self.trial == self.config["batch_size"]:
                self.status = "completed"
            else:
                # Hold both terminal states briefly and align the next pair at t=0.
                self.next_trial_at = self.ticks + 50

    def capture(self):
        stations = {}
        for side, fill in self.fills.items():
            telemetry = fill.telemetry()
            visual = fill.visualization()
            stations[side] = {
                "station_id": side, "bottle_id": identifier(self.trial_id, side),
                "controller": self.modes[side], "time_s": fill.time,
                "model_id": self.model.get("id") if side == "ml" else None,
                "stage": visual["stage"], "stage_elapsed_s": visual["stage_elapsed_s"],
                **telemetry, "visualization": visual,
                "fill_duration_s": ((fill.fill_stop if fill.fill_stop is not None else fill.tick)
                                    - fill.fill_start) * DT if fill.fill_start is not None else None,
                "stop_time_s": None if fill.fill_stop is None else fill.fill_stop * DT,
                "stop_measured_g": fill.stop_observation.measured_net_g if fill.stop_observation else None,
                "runtime_fallbacks": sorted(self.fallbacks) if side == "ml" else [],
                "final": {key: fill.result[key] for key in ("reference_net_g", "settled_sensor_g",
                          "error_g", "within_tolerance", "fault_code", "status")} if fill.result else None,
            }
        self.frames.append({"tick": self.ticks, "trial_id": self.trial_id, "trial": self.trial, "stations": stations})

    def snapshot(self):
        return {
            "comparison_id": self.id, "origin": "simulation", "sim_time_s": self.ticks * DT,
            "speed": self.speed, "trial": self.trial, "trial_id": self.trial_id,
            "frames": list(self.frames), "model": self.model,
            "bottle": {"density_g_ml": REFERENCE_DENSITY, "inner_radius_cm": BOTTLE_RADIUS_CM,
                       "body_height_cm": BOTTLE_HEIGHT_CM},
        }


class Pacer:
    """Wall pacing only. Each authorized step integrates exactly DT simulated seconds."""
    def __init__(self):
        self.credit = 0.0

    def advance(self, pair, wall_s):
        if pair.status != "running":
            self.credit = 0.0
            return
        self.credit += min(wall_s, .2) * pair.speed
        steps = int((self.credit + 1e-10) / DT)
        self.credit = max(0, self.credit - steps * DT)
        for _ in range(steps):
            pair.step()


class ComparisonWorker:
    def __init__(self):
        self.pair = None
        self.running = True
        self.pacer = Pacer()
        self.locked = False
        self.applied = {}

    def recover(self, db):
        with db.cursor() as cur:
            cur.execute("SELECT GET_LOCK('filling_comparison_worker',0) AS owner")
            if cur.fetchone()["owner"] != 1:
                raise RuntimeError("Another comparison worker owns the SQL lock")
            cur.execute("UPDATE comparison_runs SET status='interrupted',updated_at=UTC_TIMESTAMP(6) "
                        "WHERE status IN ('running','paused')")
            cur.execute("UPDATE comparison_commands SET status='rejected',reason='Comparison worker restarted',"
                        "acknowledged_at=UTC_TIMESTAMP(6) WHERE status='pending' AND run_id IN "
                        "(SELECT id FROM comparison_runs WHERE status='interrupted')")
            cur.execute("UPDATE comparison_worker SET active_id=NULL WHERE id=1 AND active_id IN "
                        "(SELECT id FROM comparison_runs WHERE status='interrupted')")
        db.commit()

    def begin(self, row, cur):
        import json
        cfg = json.loads(row["config_json"])
        cur.execute("SELECT sha256 FROM models WHERE id=%s", (row["model_id"],))
        current = cur.fetchone()
        predictor, model = comparison_predictor(row["model_id"], current["sha256"] if current else None)
        self.pair = Pair(row["id"], cfg, predictor, model)
        self.pacer.credit = 0

    def exchange(self, db, quitting=False):
        import json
        with db.cursor() as cur:
            cur.execute("SELECT active_id FROM comparison_worker WHERE id=1 FOR UPDATE")
            active = cur.fetchone()["active_id"]
            if active is None and self.pair is None:
                cur.execute("UPDATE comparison_worker SET seen_at=UTC_TIMESTAMP(6) WHERE id=1")
                db.commit()
                return
            if active is None or (self.pair is not None and self.pair.id != active):
                self.pair = None
            cur.execute("SELECT id,status,config_json,model_id FROM comparison_runs WHERE id=%s", (active,))
            run = cur.fetchone()
            if run and self.pair is None and run["status"] == "queued":
                if quitting:
                    db.commit()
                    return
                self.begin(run, cur)
            if self.pair:
                pair = self.pair
                if quitting and pair.status in {"running", "paused"}:
                    for side, fill in pair.fills.items():
                        if fill.result is None:
                            fill.abort("WORKER_INTERRUPTED")
                            pair.save(side, fill)
                    pair.status = "interrupted"
                    pair.capture()
                cur.execute("SELECT id,action,parameters_json FROM comparison_commands "
                            "WHERE run_id=%s AND status='pending' ORDER BY created_at,id FOR UPDATE", (pair.id,))
                for cmd in cur.fetchall():
                    if cmd["id"] not in self.applied:
                        status, reason = "completed", None
                        try:
                            if cmd["action"] != "start":
                                pair.action(cmd["action"], json.loads(cmd["parameters_json"]))
                        except ValueError as exc:
                            status, reason = "rejected", str(exc)
                        self.applied[cmd["id"]] = status, reason
                    status, reason = self.applied[cmd["id"]]
                    cur.execute("UPDATE comparison_commands SET status=%s,reason=%s,"
                                "acknowledged_at=UTC_TIMESTAMP(6) WHERE id=%s", (status, reason, cmd["id"]))
                for bottle, trace in pair.pending:
                    cur.execute("INSERT INTO comparison_bottles(id,run_id,trial,side,payload_json,trace_json) "
                                "VALUES (%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE id=id",
                                (bottle["id"], pair.id, bottle["trial"], bottle["station_id"],
                                 canonical(bottle), canonical(trace)))
                cur.execute("UPDATE comparison_runs SET status=%s,snapshot_json=%s,updated_at=UTC_TIMESTAMP(6) WHERE id=%s",
                            (pair.status, canonical(pair.snapshot()), pair.id))
                if pair.status not in {"running", "paused"}:
                    cur.execute("UPDATE comparison_worker SET active_id=NULL WHERE id=1")
            cur.execute("UPDATE comparison_worker SET seen_at=UTC_TIMESTAMP(6) WHERE id=1")
        db.commit()
        self.applied.clear()
        if self.pair:
            self.pair.pending.clear()
            if self.pair.status not in {"running", "paused"}:
                self.pair = None

    def run(self):
        # MySQL is imported here so the browser edition can reuse Pair and Pacer without it.
        import pymysql
        from .db import connect

        db = None
        previous = monotonic()
        next_exchange = 0
        try:
            while self.running:
                try:
                    if db is None:
                        db = connect()
                        if not self.locked:
                            self.recover(db)
                            self.locked = True
                        else:
                            with db.cursor() as cur:
                                cur.execute("SELECT GET_LOCK('filling_comparison_worker',0) AS owner")
                                if cur.fetchone()["owner"] != 1:
                                    raise RuntimeError("Another comparison worker owns the SQL lock")
                    now = monotonic()
                    if now >= next_exchange:
                        self.exchange(db)
                        next_exchange = now + (.08 if self.pair else .3)
                    if self.pair:
                        self.pacer.advance(self.pair, now - previous)
                    previous = now
                    sleep(.01 if self.pair else .06)
                except pymysql.MySQLError as exc:
                    if db:
                        db.close()
                    db = None
                    self.pacer.credit = 0
                    print("Comparison database temporarily unavailable:", exc.args[0], flush=True)
                    sleep(.5)
                    previous = monotonic()
        finally:
            if db:
                try:
                    if self.pair:
                        self.exchange(db, quitting=True)
                finally:
                    db.close()


if __name__ == "__main__":
    worker = ComparisonWorker()

    def stop(*_):
        worker.running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    worker.run()
