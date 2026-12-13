"""Re-run the 240 recorded simulation inputs without refitting or opening a database."""
import gzip
import json
from math import isclose
from pathlib import Path
from filling.experiments import closed_loop, verified_run, summaries_for
from filling.ml import load_model

root = Path("artifacts/evaluation")
plan, saved = verified_run(root)
predictor, model = load_model("artifacts/models/selected")
assert model["sha256"] == plan["model_sha256"]
rows, traces, _, interrupted = closed_loop(plan, predictor)
assert not interrupted
for row, expected in zip(rows, saved):
    for key, value in row.items():
        if key in {"started_at", "finished_at", "wall_runtime_s"}:
            continue
        if type(value) is float:
            assert isclose(value, float(expected[key]), abs_tol=1e-9), (row["id"], key)
        else:
            assert ("" if value is None else str(value)) == expected[key], (row["id"], key)
with gzip.open(root / "traces.json.gz") as stream:
    stored = json.load(stream)["traces"]
assert set(traces) == set(stored)
# Newer telemetry can include a fifth visual-only column.
for key, points in traces.items():
    assert [list(p[:4]) for p in points] == [p[:4] for p in stored[key]], key
summaries, blocks, comparisons = summaries_for(rows)
assert summaries == plan["summaries"] and blocks == plan["blocks"] and comparisons == plan["ml_improvements"]
print("Reproduced 240 simulated attempts, all measured traces, 48 blocks and 16 summaries.")
