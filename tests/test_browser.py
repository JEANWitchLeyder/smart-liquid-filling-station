"""The cloud edition must behave like the local stack: same records, same API shapes and checks."""
from filling.browser import Lab
from filling.config import derive, scenario_config
from filling.controllers import controller_for
from filling.ml import load_model
from filling.simulation import run_fill


def advance(lab, done, limit=2000):
    for _ in range(limit):
        if done():
            return
        lab.tick(0.2)
    raise AssertionError("Lab did not reach the expected state")


def online_lab():
    lab = Lab()
    advance(lab, lab.fresh)
    return lab


def test_batch_matches_headless_simulation():
    lab = online_lab()
    model = next(iter(lab.models))
    status, body = lab.request("POST", "/api/jobs", body={
        "target_g": 80, "batch_size": 3, "controller": "ml", "scenario_id": "flow_shift", "model_id": model})
    assert status == 202
    lab.station.speed = 2
    advance(lab, lambda: lab.jobs[body["job_id"]]["status"] == "completed")
    assert lab.request("GET", "/api/commands/" + body["command_id"])[1]["status"] == "completed"
    fills = sorted((f for f in lab.fills.values() if f["job_id"] == body["job_id"]), key=lambda f: f["ordinal"])
    # Replay the same seeds without the API, transport or pacing.
    seed = lab.jobs[body["job_id"]]["seed"]
    predictor, _ = load_model(f"artifacts/models/{model}")
    controller = controller_for("ml", 80, lab.station.timer, predictor)
    for fill in fills:
        expected = run_fill(scenario_config("flow_shift", fill["ordinal"]), derive("live", seed, fill["ordinal"]),
                            80, 1, controller).result
        assert fill["reference_net_g"] == expected["reference_net_g"]
        assert fill["trace"] and fill["detail"]["visual_trace"]
    page = lab.request("GET", "/api/fills", {"limit": "2"})[1]
    assert [r["ordinal"] for r in page["items"]] == [3, 2] and page["next_cursor"] == page["items"][-1]["id"]
    assert "true_net_g" not in page["items"][0]
    evaluator = lab.request("GET", f"/api/fills/{fills[0]['id']}/evaluator")[1]
    assert evaluator["measurement"] == "Simulator ground truth"


def test_validation_and_conflicts_match_php_api():
    lab = online_lab()
    status, body = lab.request("POST", "/api/jobs", body={"target_g": 500, "batch_size": 0,
                                                         "controller": "x", "scenario_id": "y"})
    assert status == 422 and set(body["error"]["fields"]) == {"target_g", "batch_size", "controller", "scenario_id"}
    ok = {"target_g": 80, "batch_size": 5, "controller": "fixed", "scenario_id": "nominal"}
    assert lab.request("POST", "/api/jobs", body=ok)[0] == 202
    assert lab.request("POST", "/api/jobs", body=ok)[1]["error"]["code"] == "station_busy"
    assert lab.request("GET", "/api/nothing")[0] == 404


def test_abort_and_fault_reset():
    lab = online_lab()
    status, body = lab.request("POST", "/api/jobs", body={
        "target_g": 80, "batch_size": 5, "controller": "fixed", "scenario_id": "fault_demo"})
    job = body["job_id"]
    advance(lab, lambda: lab.jobs[job]["status"] == "running")
    advance(lab, lambda: lab.station.fill and lab.station.fill.state == "FILLING")
    lab.request("POST", f"/api/jobs/{job}/commands", body={"action": "inject_fault", "fault": "no_flow",
                                                           "duration_s": 10})
    advance(lab, lambda: lab.jobs[job]["status"] == "fault")
    advance(lab, lambda: lab.row["state"] == "FAULT")
    status, reset = lab.request("POST", f"/api/jobs/{job}/commands", body={"action": "reset_fault"})
    assert status == 202
    advance(lab, lambda: lab.commands[reset["command_id"]]["status"] == "completed")
    fill = next(f for f in lab.fills.values() if f["job_id"] == job)
    assert fill["fault_code"] == "NO_FLOW"


def test_paired_comparison_and_persistence():
    lab = online_lab()
    status, body = lab.request("POST", "/api/comparisons", body={
        "target_g": 80, "tolerance_g": 1, "mode": "timer", "scenario": "flow_shift",
        "batch_size": 3, "seed": 7, "speed": 2})
    assert status == 202
    advance(lab, lambda: lab.runs[body["id"]]["status"] == "completed")
    detail = lab.request("GET", "/api/comparisons/" + body["id"])[1]
    assert detail["summary"]["conventional"]["completed"] == 3 and detail["summary"]["ml"]["completed"] == 3
    # Trial 3 has the flow drop: the timer short-fills, the model does not.
    third = {b["station_id"]: b for b in detail["bottles"] if b["trial"] == 3}
    assert third["conventional"]["error_g"] < -5 and abs(third["ml"]["error_g"]) <= 1
    export = lab.request("GET", f"/api/comparisons/{body['id']}/export")[1]
    assert export.content.count("\n") == 7
    restored = Lab(lab.state())
    assert restored.request("GET", "/api/comparisons/" + body["id"])[1]["bottles"] == detail["bottles"]


def test_study_and_registry_are_verified_imports():
    lab = Lab()
    experiments = lab.request("GET", "/api/experiments")[1]
    assert len(experiments) == 1
    detail = lab.request("GET", "/api/experiments/" + experiments[0]["id"])[1]
    assert len(detail["manifest"]["summaries"]) == 16
    download = lab.request("GET", f"/api/experiments/{experiments[0]['id']}/export", {"format": "csv"})[1]
    assert download.content.count("\n") == 241
    assert lab.request("GET", "/api/models")[1][0]["metadata"]["selected_name"]
