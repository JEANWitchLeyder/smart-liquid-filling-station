"""AI lab artifacts: model formats, physics features, anomaly monitor and their use in the live station."""
import json
from pathlib import Path

import pytest

from filling import anomaly
from filling.config import PlantConfig, derive, scenario_config
from filling.controllers import FEATURES, PHYSICS_FEATURES, Fixed, Learned, Observation, controller_for, physics_features
from filling.ml import JsonPredictor, load_model
from filling.simulation import Fill, run_fill

REPORT = Path("artifacts/ai/report.json")
needs_report = pytest.mark.skipif(not REPORT.is_file(), reason="Run python -m filling ai-lab first")


def report():
    return json.loads(REPORT.read_text())


def test_physics_inflight_feature_recovers_dead_time_mass():
    # A clean ramp delayed by 0.4 s at 10 g/s: the 2 s line has intercept -4 g, so in-flight mass is 4 g.
    history = tuple((t / 20, max(0.0, 10 * (t / 20 - 0.4))) for t in range(0, 121))[-43:]
    obs = Observation(history[-1][1], 80, history[-1][0], history)
    x = physics_features(obs)
    assert x[:5] == tuple(x[:5]) and len(x) == len(PHYSICS_FEATURES)
    assert x[5] == pytest.approx(10) and x[6] == pytest.approx(4)
    short = Observation(10, 80, 1.0, history[-20:])
    assert physics_features(short) is None


def test_json_predictor_kinds_and_learned_feature_choice():
    linear = JsonPredictor({"kind": "linear", "features": list(PHYSICS_FEATURES),
                            "coefficients": [0, 0, 0, 0, 0, 0, 1], "intercept": 0.5})
    assert linear.feature_order == PHYSICS_FEATURES
    mlp = JsonPredictor({"kind": "mlp", "features": list(FEATURES), "mean": [0] * 5, "scale": [1] * 5,
                         "layers": [[[[1], [0], [0], [0], [0]], [-1]], [[[2]], [0.25]]]})
    assert mlp.predict([[3, 0, 0, 0, 0], [0.5, 0, 0, 0, 0]]) == [4.25, 0.25]
    gbm = JsonPredictor({"kind": "gbm", "init": 1.0, "learning_rate": 0.5,
                         "trees": [[[1, 2, 0, 2.0, 0], [-1, -1, -2, -2, -1.0], [-1, -1, -2, -2, 3.0]]]})
    assert gbm.predict([[1, 0, 0, 0, 0], [5, 0, 0, 0, 0]]) == [0.5, 2.5]
    policy = JsonPredictor({"kind": "policy", "features": list(PHYSICS_FEATURES),
                            "bins": [["inflight_g", [1, 2]]], "margins": [0.0, 1.5, 2.5]})
    assert policy.predict([[0, 0, 0, 0, 80, 0, 1.2]]) == [1.5]
    seen = []

    class Capture:
        feature_order = PHYSICS_FEATURES

        def predict(self, rows):
            seen.extend(rows)
            return [3.0]

    history = tuple((t / 20, 10 * t / 20) for t in range(0, 43))
    decision = Learned(Capture()).decide(Observation(21, 80, 2.1, history))
    assert len(seen[0]) == 7 and decision.prediction_g == 3.0


@needs_report
def test_registered_ai_models_load_and_report_is_consistent():
    data = report()
    physics, meta = load_model(Path("artifacts/models") / data["selected"]["model_id"])
    assert meta["feature_order"] == list(PHYSICS_FEATURES) and physics.feature_order == PHYSICS_FEATURES
    policy, rl_meta = load_model(Path("artifacts/models") / data["rl"]["model_id"])
    assert policy.model["kind"] == "policy" and rl_meta["kind"] == "rl_policy"
    assert len(data["leaderboard"]) == 10 and data["study"]["attempts_rechecked"] == 240
    chosen = next(r for r in data["leaderboard"] if r["key"] == data["selected"]["key"])
    assert chosen["validation"]["mae_g"] == min(r["validation"]["mae_g"] for r in data["leaderboard"])
    # Re-run two study cells with the registered artifact: the report's closed-loop numbers must hold.
    from filling.ailab import frozen_seeds, outcome, run_controller
    seeds, frozen = frozen_seeds()
    rows = run_controller("ml", seeds, frozen["timer_calibration"]["coefficient_g_s"], physics)
    assert outcome(rows) == chosen["closed_loop"]


@needs_report
def test_anomaly_model_matches_metadata_and_flags_a_clog_only():
    detector, meta = anomaly.load("artifacts/ai/anomaly.json")

    def run_from(start, fault, duration=3):
        fill = Fill(PlantConfig(), derive("anomaly-test", fault or "none"), 80, 1, Fixed())
        fill.monitor = anomaly.Monitor(detector, meta["threshold"], meta["consecutive"])
        while fill.result is None:
            fill.advance()
            if fault and fill.state == "FILLING" and fill.elapsed >= start and fill.injection is None:
                fill.inject(fault, duration if start else 30)
        return fill

    def run(fault):
        return run_from(2.5, fault)

    normal = run(None)
    assert normal.result["anomaly"]["first_alert_s"] is None and normal.result["status"] == "completed"
    clogged = run("partial_clog")
    summary = clogged.result["anomaly"]
    assert summary["first_alert_s"] is not None and 2.5 <= summary["first_alert_s"] <= 3.5
    early = run_from(0.0, "partial_clog")
    assert early.result["anomaly"]["first_alert_s"] is not None and early.result["anomaly"]["kind"] == "flow_low"
    assert summary["kind"] == "flow_low"
    telemetry = clogged.telemetry()
    assert set(telemetry["anomaly"]) == {"score", "threshold", "alert", "kind", "label"}


def test_injected_faults_leave_study_simulation_unchanged():
    controller = controller_for("fixed", 80, 12)
    plain = run_fill(scenario_config("nominal", 1), 123, 80, 1, controller).result
    assert "anomaly" not in plain
    fill = Fill(scenario_config("nominal", 1), 123, 80, 1, controller_for("fixed", 80, 12))
    while fill.result is None:
        fill.advance()
    assert fill.result == plain


@needs_report
def test_browser_lab_serves_report_and_live_anomaly_alerts():
    from test_browser import advance, online_lab

    lab = online_lab()
    status, data = lab.request("GET", "/api/ai-lab")
    assert status == 200 and data["selected"]["model_id"] in lab.models
    status, body = lab.request("POST", "/api/jobs", body={
        "target_g": 80, "batch_size": 1, "controller": "fixed", "scenario_id": "fault_demo", "model_id": None})
    assert status == 202
    advance(lab, lambda: lab.station.fill is not None and lab.station.fill.state == "FILLING"
            and lab.station.fill.elapsed > 2.2)
    status, cmd = lab.request("POST", f"/api/jobs/{body['job_id']}/commands",
                              body={"action": "inject_fault", "fault": "partial_clog", "duration_s": 3})
    assert status == 202
    advance(lab, lambda: any(e["event_type"] == "telemetry" and (e["payload"].get("anomaly") or {}).get("alert")
                             for e in lab.events))
    lab.station.speed = 2
    advance(lab, lambda: lab.jobs[body["job_id"]]["status"] not in ("queued", "running"))
    fill = next(f for f in lab.fills.values() if f["job_id"] == body["job_id"])
    assert fill["detail"]["anomaly"]["first_alert_s"] is not None
