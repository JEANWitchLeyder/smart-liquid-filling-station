from datetime import timedelta
import json
from pathlib import Path
from uuid import uuid4

import pytest

from filling.config import canonical
from filling.protocol import Envelope, command, decode, job_hash, now, stamp, validate_payload
from filling.spool import Spool


def test_contract_example_and_envelope_validation():
    e = json.loads(Path("contracts/telemetry.example.json").read_text())
    validate_payload(decode(canonical(e)))
    bad = {**e, "sim_time_s": float("nan")}
    with pytest.raises(ValueError):
        decode(json.dumps(bad))
    with pytest.raises(ValueError, match="64 KiB"):
        decode("x" * 65537)
    e["payload"]["true_net_g"] = 120
    with pytest.raises(ValueError, match="Invalid telemetry"):
        validate_payload(e)


def test_command_config_hash_is_checked_and_cents_match():
    params = {"target_g": 80, "controller": "fixed", "scenario_id": "nominal", "batch_size": 4,
              "seed": 20, "model_id": None}
    params["config_hash"] = job_hash(params)
    p = {"command_id": str(uuid4()), "job_id": str(uuid4()), "action": "start_batch",
         "issued_at": stamp(), "expires_at": (now() + timedelta(seconds=10)).isoformat().replace("+00:00", "Z"),
         "parameters": params}
    command(p)
    params["target_g"] = 80.01
    with pytest.raises(ValueError, match="hash"):
        command(p)
    params["target_g"] = 80.001
    with pytest.raises(ValueError, match="Target"):
        command(p)


def test_local_spool_survives_restart_and_duplicate_ack(tmp_path):
    file = tmp_path / "station.sqlite"
    first = Spool(file, 1000)
    event = Envelope().make("acknowledgment", {"note": "persistent"})
    key = str(uuid4())
    with first.db:
        first.acknowledge(key, event)
        first.acknowledge(key, event)
    first.db.close()
    recovered = Spool(file, 1000)
    assert recovered.db.execute("SELECT id FROM queue").fetchall() == [(event["event_id"],)]
    recovered.remove(event["event_id"])
    assert not recovered.db.execute("SELECT id FROM queue").fetchone()
    assert recovered.db.execute("SELECT id FROM acknowledgments").fetchone() == (key,)


@pytest.mark.parametrize("speed", [0, -1, 3, True, None, "2"])
def test_invalid_station_pacing(speed):
    with pytest.raises(ValueError, match="Unsupported speed"):
        command({"command_id": str(uuid4()), "job_id": str(uuid4()), "action": "speed",
                 "issued_at": stamp(), "expires_at": stamp(), "parameters": {"speed": speed}})


def test_station_scene_fields_validate_separately():
    e = json.loads(Path("contracts/telemetry.example.json").read_text())
    e["payload"].update(stop_time_s=None, visualization={
        "stage": "FILLING", "true_liquid_g": 11.1, "simulated_flow_g_s": 12, "stage_elapsed_s": 1.2})
    validate_payload(e)
    e["payload"]["visualization"]["true_liquid_g"] = -1
    with pytest.raises(ValueError, match="true_liquid_g"):
        validate_payload(e)
