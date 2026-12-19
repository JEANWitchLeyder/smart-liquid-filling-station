"""Wire validation shared by the MQTT peers."""
from datetime import datetime, timezone
import json
from math import isfinite
from uuid import UUID, uuid4

from .config import canonical, digest, env, numeric, validate_job

STATION = "station-01"
ROOT_TOPIC = f"filling/v1/stations/{STATION}/"
TOPICS = {"telemetry": "telemetry", "result": "results", "event": "events",
          "status": "status", "command": "commands", "acknowledgment": "acknowledgments"}
STATES = {"IDLE", "POSITIONING", "TARING", "FILLING", "SETTLING", "RECORDING",
          "REMOVING", "COMPLETE", "ABORTED", "FAULT", "OFFLINE"}
FAULTS = {"no_flow", "sensor_timeout", "settle_timeout", "partial_clog", "noise_burst"}
ACTIONS = {"start_batch", "stop_after_current", "abort", "reset_fault", "inject_fault", "pause", "resume", "speed"}


def now():
    return datetime.now(timezone.utc)


def stamp():
    return now().isoformat(timespec="microseconds").replace("+00:00", "Z")


def date(value):
    if not isinstance(value, str) or "T" not in value or not value.endswith("Z"):
        raise ValueError("Expected UTC timestamp")
    return datetime.fromisoformat(value[:-1] + "+00:00")


def mysql_time(value):
    return date(value).replace(tzinfo=None)


def uid(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("Invalid UUID")
    return value


def job_hash(p):
    return digest([format(p["target_g"], ".2f"), p["controller"], p["scenario_id"],
                   p["batch_size"], p["seed"], p.get("model_id")])


def command(p):
    uid(p["command_id"])
    uid(p["job_id"])
    date(p["expires_at"])
    date(p["issued_at"])
    if p["action"] not in ACTIONS or not isinstance(p["parameters"], dict):
        raise ValueError("Unsupported command")
    params = p["parameters"]
    if p["action"] == "start_batch":
        validate_job(params)
        if params.get("config_hash") != job_hash(params):
            raise ValueError("Configuration hash mismatch")
    elif p["action"] == "speed":
        if type(params.get("speed")) not in (int, float) or params["speed"] not in (.5, 1, 2):
            raise ValueError("Unsupported speed")
    elif p["action"] == "inject_fault":
        if params.get("fault") not in FAULTS or not numeric(params.get("duration_s"), 1, 30):
            raise ValueError("Unsupported fault or duration")


class Envelope:
    def __init__(self):
        self.boot = str(uuid4())
        self.sequence = 0

    def make(self, kind, p, elapsed=0):
        self.sequence += 1
        return {"schema_version": 1, "event_id": str(uuid4()), "station_id": STATION,
                "boot_id": self.boot, "sequence": self.sequence, "timestamp": stamp(),
                "sim_time_s": elapsed, "origin": "simulation", "type": kind, "payload": p}


def decode(raw):
    if len(raw) > 65536:
        raise ValueError("Message exceeds 64 KiB")
    e = json.loads(raw)
    canonical(e)  # reject NaN or infinity even inside nested structures
    fields = {"schema_version", "event_id", "station_id", "boot_id", "sequence",
              "timestamp", "sim_time_s", "origin", "type", "payload"}
    if (not isinstance(e, dict) or set(e) != fields or type(e["schema_version"]) is not int or
            e["schema_version"] != 1 or e["station_id"] != STATION or e["origin"] != "simulation"
            or type(e["sequence"]) is not int or not 0 <= e["sequence"] < 2**63
            or not numeric(e["sim_time_s"], 0, 1e8) or not isinstance(e["payload"], dict)):
        raise ValueError("Invalid event envelope")
    uid(e["event_id"])
    uid(e["boot_id"])
    date(e["timestamp"])
    return e


def number(p, name, low, high, nullable=False):
    value = p[name]
    if not (nullable and value is None) and not numeric(value, low, high):
        raise ValueError(f"Invalid {name}")


def validate_payload(e):
    p, kind = e["payload"], e["type"]
    if kind == "command":
        command(p)
        return
    if kind == "status":
        if (p["state"] not in STATES or type(p["online"]) is not bool or
                type(p["pump_on"]) is not bool or p["boot_id"] != e["boot_id"]):
            raise ValueError("Invalid status")
        if type(p.get("paused", False)) is not bool or not numeric(p.get("speed", 1), .5, 2):
            raise ValueError("Invalid pacing")
        date(p["heartbeat_at"])
        if p["active_job_id"] is not None:
            uid(p["active_job_id"])
        return
    uid(p["job_id"])
    if kind == "telemetry":
        uid(p["fill_id"])
        if p["state"] not in STATES or type(p["pump_on"]) is not bool or "true_net_g" in p:
            raise ValueError("Invalid telemetry")
        number(p, "target_g", 20, 200)
        number(p, "measured_net_g", -20, 300, True)
        number(p, "flow_estimate_g_s", -200, 200, True)
        number(p, "cutoff_g", 0, 220, True)
        if "visualization" in p:
            visual = p["visualization"]
            if not isinstance(visual, dict) or visual.get("stage") not in STATES | {"RESIDUAL_FLOW"}:
                raise ValueError("Invalid visual stage")
            number(visual, "stage_elapsed_s", 0, 38)
            number(visual, "true_liquid_g", 0, 350)
            number(visual, "simulated_flow_g_s", 0, 100)
            number(p, "stop_time_s", 0, 38, True)
    elif kind == "result":
        uid(p["id"])
        date(p["started_at"])
        date(p["finished_at"])
        if p["origin"] != "simulation" or p["status"] not in {"completed", "aborted", "fault", "interrupted"}:
            raise ValueError("Invalid result state")
        if type(p["ordinal"]) is not int or not 1 <= p["ordinal"] <= 100:
            raise ValueError("Invalid ordinal")
        number(p, "target_g", 20, 200)
        number(p, "tolerance_g", 1, 1)
        for field in ("settled_sensor_g", "true_net_g", "reference_net_g", "error_g", "cutoff_g"):
            number(p, field, -200, 350, True)
        number(p, "fill_duration_s", 0, 30.1, True)
        number(p, "cycle_duration_s", 0, 38)
        trace = p["trace"]
        if not isinstance(trace, list) or len(trace) > 400:
            raise ValueError("Invalid trace")
        if "visual_trace" in p:
            samples = p["visual_trace"]
            if not isinstance(samples, list) or len(samples) != len(trace) or any(
                    not isinstance(row, list) or len(row) != 3 or not numeric(row[0], 0, 350)
                    or not numeric(row[1], 0, 100) or not numeric(row[2], 0, 38) for row in samples):
                raise ValueError("Invalid visual samples")
        previous = -1
        for point in trace:
            if (not isinstance(point, list) or len(point) != 4 or not numeric(point[0], 0, 38)
                    or point[0] <= previous or (point[1] is not None and not numeric(point[1], -20, 300))
                    or point[2] not in STATES or type(point[3]) is not bool):
                raise ValueError("Invalid trace point")
            previous = point[0]
        if p["status"] == "completed":
            error = p["reference_net_g"] - p["target_g"]
            if (not all(isfinite(p[f]) for f in ("settled_sensor_g", "true_net_g", "error_g"))
                    or abs(error - p["error_g"]) > 1e-7
                    or p["within_tolerance"] is not (abs(error) <= p["tolerance_g"])):
                raise ValueError("Inconsistent evaluation values")
        elif any(p[f] is not None for f in ("settled_sensor_g", "true_net_g", "reference_net_g",
                                            "error_g", "within_tolerance")):
            raise ValueError("Partial result has evaluation values")
    elif kind == "acknowledgment":
        uid(p["command_id"])
        if p["status"] not in {"accepted", "completed", "rejected", "expired"}:
            raise ValueError("Invalid acknowledgment")
        if p["reason"] is not None and (not isinstance(p["reason"], str) or len(p["reason"]) > 255):
            raise ValueError("Invalid acknowledgment reason")
        if p["action"] not in ACTIONS:
            raise ValueError("Invalid acknowledged action")
    elif kind == "event":
        if p["code"] not in {"JOB_FINISHED", "JOB_INTERRUPTED", "FILL_FAULT", "STORAGE_EXHAUSTED"}:
            raise ValueError("Invalid event")
        if p["status"] not in {"completed", "stopped", "aborted", "fault", "interrupted"}:
            raise ValueError("Invalid terminal status")
    else:
        raise ValueError("Unsupported message type")


def mqtt_client(role, on_connect, on_message, persistent=True):
    import paho.mqtt.client as mqtt

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"filling-{role}",
                         clean_session=not persistent, protocol=mqtt.MQTTv311,
                         manual_ack=True)
    client.username_pw_set(role, env(f"FILLING_{role.upper()}_PASSWORD"))
    client.max_inflight_messages_set(20)
    client.max_queued_messages_set(250)
    client.reconnect_delay_set(1, 2)
    client.on_connect = on_connect
    client.on_message = on_message
    return client


def start_client(client):
    client.connect_async(env("FILLING_MQTT_HOST", "127.0.0.1"),
                         int(env("FILLING_MQTT_PORT", "11883")), 5)
    client.loop_start()
