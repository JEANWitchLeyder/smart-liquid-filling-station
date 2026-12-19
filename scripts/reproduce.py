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
# Python 3.12 made sum() compensated, so a few filtered readings differ in the 15th digit.
# Times, states and pump commands must match exactly; readings within 1e-9 g.
def same_point(a, b):
    if list(a[:1]) + list(a[2:4]) != b[:1] + b[2:4] or (a[1] is None) != (b[1] is None):
        return False
    return a[1] is None or isclose(a[1], b[1], abs_tol=1e-9)
for key, points in traces.items():
    assert len(points) == len(stored[key]) and all(map(same_point, points, stored[key])), key
summaries, blocks, comparisons = summaries_for(rows)
def close(a, b):
    """Exact for counts and labels; floats within 1e-9 because sums changed in Python 3.12."""
    if isinstance(a, dict):
        return isinstance(b, dict) and a.keys() == b.keys() and all(close(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return isinstance(b, list) and len(a) == len(b) and all(map(close, a, b))
    if type(a) is float and type(b) in (float, int):
        return isclose(a, b, rel_tol=1e-12, abs_tol=1e-9)
    return a == b
assert close(summaries, plan["summaries"]) and close(blocks, plan["blocks"])
assert close(comparisons, plan["ml_improvements"])
print("Reproduced 240 simulated attempts, all measured traces, 48 blocks and 16 summaries.")
