"""Verify the registered predictor executes during a real worker batch."""
import json
from pathlib import Path

from smoke import api, command_status, fills, job_status, start

metadata = json.loads(Path("artifacts/models/selected/metadata.json").read_text())
model = metadata["id"]
assert any(row["id"] == model for row in api("/models"))
request = start(size=1, mode="ml", model=model)
job = request["job_id"]
command_status(request["command_id"], "completed")
job_status(job, "completed", 20)
[row] = fills(job)
detail = api("/fills/" + row["id"])["detail"]
assert row["model_id"] == model and row["model_fallback"] is None
assert 0 <= detail["prediction_g"] <= 8
assert detail["stop_measured_g"] + detail["prediction_g"] >= row["target_g"]
print(json.dumps({"origin": "simulation", "job_id": job, "model_id": model,
                  "prediction_g": detail["prediction_g"], "reference_net_g": row["reference_net_g"],
                  "error_g": row["error_g"], "fallback": row["model_fallback"]}))
