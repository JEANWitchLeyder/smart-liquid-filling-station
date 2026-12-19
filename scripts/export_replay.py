"""Recover the visual layer for the recorded study. Reject any disagreement with the saved traces."""
from pathlib import Path
import gzip
import json
from filling.config import scenario_config
from filling.controllers import controller_for
from filling.experiments import verified_run
from filling.ml import load_model
from filling.simulation import Fill


def same_trace(actual, recorded):
    """Python 3.12 made sum() compensated, so a few filtered readings differ in the 15th digit.
    Times, states and pump commands must match exactly; readings within 1e-9 g."""
    if len(actual) != len(recorded):
        return False
    for a, b in zip(actual, recorded):
        if a[0] != b[0] or a[2:] != b[2:] or (a[1] is None) != (b[1] is None):
            return False
        if a[1] is not None and abs(a[1] - b[1]) > 1e-9:
            return False
    return True

root = Path("artifacts/evaluation")
output = Path("frontend/dist-replay")
output.mkdir(exist_ok=True)
plan, rows = verified_run(root)
with gzip.open(root / "traces.json.gz") as stream:
    traces = json.load(stream)["traces"]
predictor, model = load_model("artifacts/models/selected")
assert model["sha256"] == plan["model_sha256"]
groups = {}
for row in rows:
    scenario, mode, ordinal = row["scenario"], row["mode"], int(row["ordinal"])
    if ordinal == 1:
        control = controller_for(mode, plan["target_g"], plan["timer_calibration"]["coefficient_g_s"],
                                 predictor, plan["adaptive_alpha"])
    fill = Fill(scenario_config(scenario, ordinal), int(row["seed"]), plan["target_g"], plan["tolerance_g"], control)
    frames = []
    while True:
        visual = fill.visualization()
        if fill.tick % 10 == 0 or fill.result or (frames and frames[-1][3] != visual["stage"]):
            frames.append([fill.time, fill.measured, fill.pump_on, visual["stage"], visual["stage_elapsed_s"],
                           visual["true_liquid_g"], visual["simulated_flow_g_s"]])
        if fill.result:
            break
        fill.advance()
    assert same_trace(fill.trace, traces[row["id"]])
    for key in ("reference_net_g", "error_g", "cycle_duration_s", "stop_time_s"):
        assert fill.result[key] == float(row[key])
    index = (int(row["block"]) - 1) * 5 + ordinal
    groups.setdefault(scenario + "-" + str(index), {})[mode] = dict(
        frames=frames, error=fill.result["error_g"], reference=fill.result["reference_net_g"],
        cycle=fill.result["cycle_duration_s"], stop=fill.result["stop_time_s"], prediction=fill.result["prediction_g"])
assert len(groups) == 60 and all(len(group) == 4 for group in groups.values())
for key, data in groups.items():
    (output / (key + ".json")).write_text(json.dumps(dict(origin="simulation", records=data), separators=(",", ":")))
(output / "study.json").write_text(json.dumps(plan["summaries"]))
(output / ".nojekyll").touch()
print("Exported 60 matched simulated trials, each with 4 verified controller traces.")
