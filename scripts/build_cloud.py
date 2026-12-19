"""Assemble the cloud edition in frontend/dist-cloud after the Vite builds.

The page loads Pyodide and these lab files, then runs python/filling/browser.py in the visitor's
browser. The seed records are generated now by the same code, faster than real time.
"""
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
OUT = ROOT / "frontend/dist-cloud"
PYODIDE = ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")
SEED_BATCHES = (("flow_shift", "timer"), ("flow_shift", "adaptive"), ("flow_shift", "ml"), ("nominal", "fixed"))


def lab_files():
    names = [p.relative_to(ROOT) for p in sorted((ROOT / "python/filling").glob("*.py"))]
    names += [p.relative_to(ROOT) for p in sorted((ROOT / "config").glob("*.json"))]
    for folder in sorted((ROOT / "artifacts/models").glob("ml-*")):
        names += [folder.relative_to(ROOT) / n for n in ("metadata.json", "model.json", "MODEL_CARD.md")]
    # AI lab report and the live anomaly detector (python -m filling ai-lab).
    names += [Path("artifacts/ai") / n for n in ("report.json", "anomaly.json", "anomaly.meta.json")
              if (ROOT / "artifacts/ai" / n).is_file()]
    evaluation = ROOT / "artifacts/evaluation"
    manifest = json.loads((evaluation / "manifest.json").read_text())
    names += [Path("artifacts/evaluation") / n for n in ["manifest.json", *sorted(manifest["file_sha256"])]]
    return [str(n) for n in names]


def run_until(lab, done, limit_s=900):
    elapsed = 0.0
    while not done() and elapsed < limit_s:
        lab.tick(0.2)
        elapsed += 0.2
    if not done():
        raise RuntimeError("Seed run did not finish")


def seed_state():
    from filling.browser import Lab

    lab = Lab()
    run_until(lab, lab.fresh)
    # The newest registered model is the production default (the physics-informed AI lab model).
    model = max(lab.models.values(), key=lambda m: (m["created_at"], m["id"]))["id"]
    for scenario, mode in SEED_BATCHES:
        status, body = lab.request("POST", "/api/jobs", body={
            "target_g": 80, "batch_size": 5, "controller": mode, "scenario_id": scenario,
            "model_id": model if mode == "ml" else None})
        if status != 202:
            raise RuntimeError(body)
        lab.station.speed = 2
        run_until(lab, lambda: lab.jobs[body["job_id"]]["status"] not in ("queued", "running"))
        run_until(lab, lambda: lab.fresh() and not (lab.row["payload"] or {}).get("active_job_id"))
    status, body = lab.request("POST", "/api/comparisons", body={
        "target_g": 80, "tolerance_g": 1, "mode": "timer", "scenario": "flow_shift",
        "batch_size": 5, "seed": 20261213, "speed": 2})
    if status != 202:
        raise RuntimeError(body)
    run_until(lab, lambda: lab.runs[body["id"]]["status"] not in ("queued", "running", "paused"))
    return lab.state()


def main():
    if not (OUT / "index.html").is_file():
        raise SystemExit("Run the Vite cloud build first (scripts/build-cloud.sh).")
    pyodide = ROOT / "frontend/node_modules/pyodide"
    (OUT / "pyodide").mkdir(exist_ok=True)
    for name in PYODIDE:
        shutil.copyfile(pyodide / name, OUT / "pyodide" / name)
    lab = OUT / "lab"
    shutil.rmtree(lab, ignore_errors=True)
    files = lab_files()
    for name in files:
        (lab / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, lab / name)
    (lab / "files.json").write_text(json.dumps(files))
    (lab / "seed.json").write_text(json.dumps(seed_state(), separators=(",", ":")))
    replay = ROOT / "frontend/dist-replay"
    if replay.is_dir():
        shutil.rmtree(OUT / "replay", ignore_errors=True)
        shutil.copytree(replay, OUT / "replay")
    (OUT / ".nojekyll").write_text("")
    print(f"Cloud edition ready in {OUT.relative_to(ROOT)} with {len(files)} lab files.")


if __name__ == "__main__":
    main()
