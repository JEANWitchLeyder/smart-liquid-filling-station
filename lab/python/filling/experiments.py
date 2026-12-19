"""Freeze schedules, run paired controller comparisons and import verified exports."""
from collections import defaultdict
from dataclasses import asdict, replace
import csv
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import json
from math import sqrt
from pathlib import Path
from random import Random
from statistics import mean, median, pstdev
from time import perf_counter
from uuid import NAMESPACE_URL, uuid5

from .config import MODES, ROOT, canonical, derive, digest, load_json, provenance, scenario_config
from .controllers import controller_for
from .ml import NOTICE, csv_file, load_model, peak_mib, write_json
from .simulation import calibrate, run_fill

PRIMARY_SCENARIOS = ("nominal", "flow_shift", "delayed_noisy")
MODE_NAMES = {"timer": "Timer", "fixed": "Fixed weight", "adaptive": "Adaptive", "ml": "Machine learning"}


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def stable_id(*parts):
    return str(uuid5(NAMESPACE_URL, "liquid-filling:" + ":".join(map(str, parts))))


def quantile(values, fraction):
    if not values:
        return None
    sorted_values = sorted(values)
    index = (len(values) - 1) * fraction
    lower = int(index)
    upper = min(lower + 1, len(values) - 1)
    return sorted_values[lower] + (index - lower) * (sorted_values[upper] - sorted_values[lower])


def metrics(rows):
    valid = [row for row in rows if row["status"] == "completed" and row["error_g"] is not None]
    errors = [row["error_g"] for row in valid]
    cycles = [row["cycle_duration_s"] for row in valid]
    durations = [row["fill_duration_s"] for row in valid]
    n = len(rows)
    success = sum(bool(row["within_tolerance"]) for row in valid)
    faults = sum(row["status"] == "fault" for row in rows)
    over = [value for value in errors if value > 0]
    under = [-value for value in errors if value < 0]
    return {
        "origin": "simulation", "scheduled": n, "completed": len(valid), "within_tolerance": success,
        "faults": faults, "interrupted": sum(row["status"] == "interrupted" for row in rows),
        "not_started": sum(row["status"] == "not_started" for row in rows),
        "mae_g": mean(map(abs, errors)) if errors else None, "bias_g": mean(errors) if errors else None,
        "rmse_g": sqrt(mean(value**2 for value in errors)) if errors else None,
        "error_sd_g": pstdev(errors) if errors else None,
        "within_completed_rate": success / len(valid) if valid else None,
        "successful_attempt_rate": success / n if n else None, "fault_rate": faults / n if n else None,
        "median_cycle_s": median(cycles) if cycles else None, "p95_cycle_s": quantile(cycles, 0.95),
        "mean_fill_duration_s": mean(durations) if durations else None,
        "simulated_duration_s": sum(row["cycle_duration_s"] or 0 for row in rows),
        "mean_overfill_g": mean(over) if over else None, "mean_underfill_g": mean(under) if under else None,
    }


def frozen_plan(plan, metadata):
    if (tuple(plan["modes"]) != MODES or tuple(plan["scenarios"]) != PRIMARY_SCENARIOS
            or (plan["target_g"], plan["tolerance_g"], plan["blocks_per_scenario"],
                plan["fills_per_block"], plan["scheduled_attempts"]) != (80, 1, 4, 5, 240)
            or (plan["physics_dt_s"], plan["sensor_hz"], plan["telemetry_hz"],
                plan["adaptive_alpha"]) != (0.01, 20, 10, 0.5)):
        raise ValueError("The primary experiment uses the fixed 240-attempt protocol")
    if plan["master_seed"] == metadata["seed"]:
        raise ValueError("The evaluation master seed must be distinct from development")
    setups = [(scenario, block, mode) for scenario in PRIMARY_SCENARIOS for block in range(1, 5) for mode in MODES]
    order_seed = derive("primary-execution-order", plan["master_seed"])
    Random(order_seed).shuffle(setups)
    seed_rows = [{"scenario": scenario, "block": block, "ordinal": ordinal,
                  "seed": derive("primary-disturbances", plan["master_seed"], scenario, block, ordinal)}
                 for scenario in PRIMARY_SCENARIOS for block in range(1, 5) for ordinal in range(1, 6)]
    master = metadata["seed"]
    dev_seeds = {derive("development-fill", master, batch, index)
                 for split in metadata["batch_ids"].values() for batch in split
                 for index in range(1, metadata["generation"]["fills_per_batch"] + 1)}
    if dev_seeds & {item["seed"] for item in seed_rows}:
        raise ValueError("Training development and final attempt seeds overlap")
    versions = provenance()
    cfg = {**plan, **versions, "specification_only": False, "notice": NOTICE,
           "model_id": metadata["id"], "model_sha256": metadata["sha256"],
           "timer_calibration": load_json(ROOT / "config/timer_calibration.json"),
           "execution_order_seed": order_seed, "trial_seeds": seed_rows,
           "execution_order": [{"scenario": s, "block": b, "mode": m, "order": i}
                               for i, (s, b, m) in enumerate(setups, 1)],
           "scenario_configurations": {scenario: [asdict(scenario_config(scenario, i)) for i in range(1, 6)]
                                       for scenario in PRIMARY_SCENARIOS},
           "error_definition": "synthetic reference net mass - target mass",
           "percentile_method": "Linear interpolation at index (n - 1) * p",
           "error_sd_method": "Population standard deviation of valid completed errors",
           "notice_for_stress": "The delayed/noisy scenario is outside training delays and noise."}
    hash_value = digest(cfg)
    return {"id": stable_id("evaluation", hash_value), "config_hash": hash_value, "frozen_at": utc(), **cfg}


def not_completed(target, tolerance, status):
    fields = ("cutoff_g", "settled_sensor_g", "reference_net_g", "true_net_g", "error_g",
              "within_tolerance", "fill_duration_s", "cycle_duration_s", "fault_code",
              "model_fallback", "prediction_g", "prediction_clipped", "stop_time_s",
              "stop_measured_g", "adaptive_clamp_hits")
    return {"origin": "simulation", "status": status, "target_g": target, "tolerance_g": tolerance,
            **dict.fromkeys(fields)}


def closed_loop(cfg, predictor):
    started = perf_counter()
    seeds = {(r["scenario"], r["block"], r["ordinal"]): r["seed"] for r in cfg["trial_seeds"]}
    rows, traces = [], {}
    interrupted = False
    target, tolerance = cfg["target_g"], cfg["tolerance_g"]
    for block in cfg["execution_order"]:
        scenario, ordinal_block, mode = block["scenario"], block["block"], block["mode"]
        block_id = stable_id(cfg["id"], scenario, ordinal_block, mode)
        controller = controller_for(mode, target, cfg["timer_calibration"]["coefficient_g_s"], predictor,
                                    cfg["adaptive_alpha"])
        for ordinal in range(1, cfg["fills_per_block"] + 1):
            seed = seeds[scenario, ordinal_block, ordinal]
            row_id = stable_id(block_id, ordinal)
            wall_start = utc()
            attempt_start = perf_counter()
            if interrupted:
                result = not_completed(target, tolerance, "not_started")
            else:
                try:
                    fill = run_fill(scenario_config(scenario, ordinal, cfg["physics_dt_s"]),
                                    seed, target, tolerance, controller)
                    result = fill.result
                    traces[row_id] = fill.trace
                except KeyboardInterrupt:
                    interrupted = True
                    result = not_completed(target, tolerance, "interrupted")
            rows.append({"id": row_id, "job_id": block_id, "experiment_id": cfg["id"], **block,
                         "ordinal": ordinal, "seed": seed, "config_hash": cfg["config_hash"],
                         "model_id": cfg["model_id"] if mode == "ml" else None,
                         "evaluation_model_id": cfg["model_id"], **result, "started_at": wall_start,
                         "finished_at": utc(), "wall_runtime_s": perf_counter() - attempt_start})
    if len(rows) != cfg["scheduled_attempts"]:
        raise RuntimeError("Incorrect attempt count")
    return rows, traces, perf_counter() - started, interrupted


def summaries_for(rows):
    groups = defaultdict(list)
    blocks = defaultdict(list)
    for row in rows:
        groups[row["scenario"], row["mode"]].append(row)
        groups["all", row["mode"]].append(row)
        blocks[row["scenario"], row["mode"], row["block"]].append(row)
    summaries = [{"scenario": scenario, "mode": mode, **metrics(groups[scenario, mode])}
                 for scenario in ("all", *PRIMARY_SCENARIOS) for mode in MODES]
    block_rows = [{"scenario": scenario, "mode": mode, "block": block, **metrics(blocks[scenario, mode, block])}
                  for scenario in PRIMARY_SCENARIOS for block in range(1, 5) for mode in MODES]
    improvements = []
    scores = {(row["scenario"], row["mode"]): row["mae_g"] for row in summaries}
    for scenario in ("all", *PRIMARY_SCENARIOS):
        ml = scores[scenario, "ml"]
        for baseline in MODES[:3]:
            error = scores[scenario, baseline]
            improvements.append({"origin": "simulation", "scenario": scenario, "baseline": baseline,
                                 "improvement_pct": (error - ml) / error * 100 if error and ml is not None else None})
    return summaries, block_rows, improvements


def sensitivity(cfg, predictor, output):
    variants = {
        "primary_settings": {}, "half_step": {"dt_s": 0.005}, "no_smoothing": {"filter_samples": 1},
        "longer_sensor_delay": {"sensor_delay_s": 0.15},
    }
    master = derive("sensitivity", cfg["master_seed"])
    seed_rows = [derive("sensitivity-fill", master, ordinal) for ordinal in range(1, 6)]
    rows = []
    for name, changes in variants.items():
        for mode in MODES:
            controller = controller_for(mode, 80, cfg["timer_calibration"]["coefficient_g_s"], predictor, cfg["adaptive_alpha"])
            settings = replace(scenario_config("nominal", 1), **changes)
            for ordinal, seed in enumerate(seed_rows, 1):
                fill = run_fill(settings, seed, 80, 1, controller)
                rows.append({"check": name, "mode": mode, "ordinal": ordinal, "seed": seed,
                             "parent_config_hash": cfg["config_hash"], "model_id": cfg["model_id"], **fill.result})
    csv_file(output / "sensitivity.csv", rows[0].keys(), rows)
    summary = [{"check": name, "mode": mode,
                **metrics([row for row in rows if row["check"] == name and row["mode"] == mode])}
               for name in variants for mode in MODES]
    baseline = {(row["mode"], row["ordinal"]): row["true_net_g"] for row in rows
                if row["check"] == "primary_settings"}
    for grouped in summary:
        changes = [abs(row["true_net_g"] - baseline[row["mode"], row["ordinal"]])
                   for row in rows if row["check"] == grouped["check"] and row["mode"] == grouped["mode"]
                   and row["true_net_g"] is not None and baseline[row["mode"], row["ordinal"]] is not None]
        grouped["max_paired_true_mass_difference_g"] = max(changes, default=None)
    write_json(output / "sensitivity.json", {
        "origin": "simulation", "notice": NOTICE, "study": "Exploratory sensitivity, outside the primary experiment",
        "seed": master, "attempt_seeds": seed_rows, "settings": variants, "summaries": summary,
    })


def plot_results(rows, output):
    import os
    os.environ.setdefault("MPLCONFIGDIR", str(ROOT / ".local/matplotlib"))
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 3, sharex=True, sharey=True, figsize=(12.5, 4.5), layout="constrained")
    fig.suptitle("SIMULATION — synthetic data\nSigned reference mass error by scenario", fontsize=14)
    names = ["Nominal", "Flow shift", "Delayed/noisy stress"]
    for ax, scenario, title in zip(axes, PRIMARY_SCENARIOS, names):
        ax.axvspan(-1, 1, color="#e5f4ec", label="±1 g tolerance")
        ax.axvline(0, color="#5b6664", linestyle="--", linewidth=1)
        ax.set_title(title)
        ax.set_axisbelow(True)
        ax.grid(axis="x", color="#e0e4ea")
        for k, mode in enumerate(MODES):
            for block in range(1, 5):
                errors = [r["error_g"] for r in rows if r["mode"] == mode and r["scenario"] == scenario
                          and r["block"] == block and r["error_g"] is not None]
                ax.scatter(errors, [k + (block - 2.5) * 0.15] * len(errors), color="#2761c1",
                           alpha=0.66, s=18, linewidth=0.25, edgecolor="white")
        ax.set_yticks(range(4), [MODE_NAMES[k] for k in MODES])
        ax.set_xlabel("Reference mass − target (g)")
        ax.spines.top.set_visible(False)
        ax.spines.right.set_visible(False)
    axes[0].invert_yaxis()
    fig.savefig(output / "comparison.png", dpi=160)
    fig.savefig(output / "comparison.svg")
    plt.close(fig)


def evaluate(args):
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    predictor, model = load_model(args.model)
    plan = frozen_plan(load_json(args.manifest), model)
    existing = output / "frozen.json"
    frozen = json.dumps(plan, indent=2, allow_nan=False) + "\n"
    with existing.open("x") as stream:
        stream.write(frozen)
    rows, traces, elapsed, interrupted = closed_loop(plan, predictor)
    summaries, block_rows, improvements = summaries_for(rows)
    csv_file(output / "attempts.csv", rows[0].keys(), rows)
    csv_file(output / "summaries.csv", summaries[0].keys(), summaries)
    csv_file(output / "blocks.csv", block_rows[0].keys(), block_rows)
    csv_file(output / "ml_comparison.csv", improvements[0].keys(), improvements)
    write_json(output / "summaries.json", {"origin": "simulation", "notice": NOTICE, "config_hash": plan["config_hash"],
                                          "summaries": summaries, "blocks": block_rows, "ml_improvements": improvements})
    (output / "traces.json.gz").write_bytes(gzip.compress(canonical(
        {"origin": "simulation", "notice": NOTICE, "trace_columns": ["sim_time_s", "measured_net_g", "state", "pump_on"],
         "traces": traces}).encode(), mtime=0))
    (output / "MODEL_CARD.md").write_text((Path(args.model) / "MODEL_CARD.md").read_text())
    if not interrupted:
        sensitivity(plan, predictor, output)
        plot_results(rows, output)
    result = {**plan, "status": "interrupted" if interrupted else "completed", "completed_at": utc(),
              "wall_runtime_s": elapsed, "simulated_duration_s": sum(r["cycle_duration_s"] or 0 for r in rows),
              "peak_mib": peak_mib(), "summaries": summaries, "blocks": block_rows, "ml_improvements": improvements,
              "points": [{key: r[key] for key in ("id", "scenario", "mode", "block", "ordinal", "error_g")}
                         for r in rows if r["error_g"] is not None],
              "file_sha256": {p.name: sha256(p.read_bytes()).hexdigest() for p in output.iterdir()
                              if p.is_file() and p.name != "manifest.json"}}
    write_json(output / "manifest.json", result)
    print(f"{NOTICE}. Accounted for {len(rows)} attempts. Run {plan['id']} {result['status']}.")


def registry_path(model_id):
    config = load_json(ROOT / "config/station.json")
    return ROOT / config["models"] / model_id


def save_model(db, model_folder):
    from shutil import copyfile

    _, model = load_model(model_folder)
    target = registry_path(model["id"])
    if target.resolve() != Path(model_folder).resolve():
        target.mkdir(parents=True, exist_ok=True)
        if (target / "metadata.json").exists():
            _, known = load_model(target)
            if known["dataset_file_sha256"] != model["dataset_file_sha256"]:
                raise ValueError("Model registry already has that model ID with another dataset")
        else:
            for name in ("model.json", "MODEL_CARD.md", "metadata.json"):
                copyfile(Path(model_folder) / name, target / name)
    with db.cursor() as cur:
        cur.execute("INSERT INTO models(id,artifact_path,sha256,feature_schema_json,metadata_json,created_at)"
                    "VALUES (%s,%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE id=id",
                    (model["id"], str(target), model["sha256"], canonical(model["feature_order"]),
                     canonical(model), sql_time(model["created_at"])))
    return model


def sql_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc).replace(tzinfo=None)


def register_model(args):
    from .db import connect

    with connect() as db:
        metadata = save_model(db, args.model)
        db.commit()
    print(f"{NOTICE}. Registered {metadata['id']}.")


def verified_run(path):
    run = load_json(path / "manifest.json")
    frozen = load_json(path / "frozen.json")
    computed = digest({k: v for k, v in frozen.items() if k not in {"id", "config_hash", "frozen_at"}})
    if (computed != run["config_hash"] or frozen["config_hash"] != computed
            or stable_id("evaluation", computed) != run["id"]):
        raise ValueError("Frozen experiment identity does not match")
    for filename, expected in run["file_sha256"].items():
        if Path(filename).name != filename or sha256((path / filename).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Export did not match its integrity record: {filename}")
    with (path / "attempts.csv").open(newline="") as stream:
        attempts = list(csv.DictReader(stream))
    if (run["origin"] != "simulation" or len(attempts) != 240
            or len({r["id"] for r in attempts}) != 240):
        raise ValueError("Expected 240 uniquely identified simulated attempts")
    return run, attempts


def db_attempt(row):
    display_fields = ("prediction_g", "stop_time_s", "stop_measured_g", "prediction_clipped", "adaptive_clamp_hits")
    detail = {key: row[key] if key in ("prediction_clipped", "adaptive_clamp_hits") else float(row[key])
              for key in display_fields if row[key] != ""}
    numeric_fields = ("target_g", "cutoff_g", "settled_sensor_g", "reference_net_g", "true_net_g", "error_g",
                      "fill_duration_s", "cycle_duration_s")
    number = {key: float(row[key]) if row[key] != "" else None for key in numeric_fields}
    return (row["id"], row["job_id"], int(row["ordinal"]), row["status"], number["target_g"], number["cutoff_g"],
            number["settled_sensor_g"], number["reference_net_g"], number["true_net_g"], number["error_g"],
            None if row["within_tolerance"] == "" else row["within_tolerance"] == "True",
            number["fill_duration_s"], number["cycle_duration_s"] or 0, row["fault_code"] or None,
            row["model_id"] or None, row["model_fallback"] or None, row["origin"],
            sql_time(row["started_at"]), sql_time(row["finished_at"]), canonical(detail))


def import_results(args):
    from .db import connect

    location = Path(args.input).resolve()
    if not location.is_relative_to(ROOT / "artifacts"):
        raise ValueError("Save exports under the project's artifacts directory before importing")
    run, attempts = verified_run(location)
    grouped = defaultdict(list)
    for attempt in attempts:
        grouped[attempt["job_id"]].append(attempt)
    with connect() as db:
        model_folder = registry_path(run["model_id"])
        model = save_model(db, model_folder)
        if model["sha256"] != run["model_sha256"]:
            raise ValueError("Evaluation model differs from the registered artifact")
        with db.cursor() as cur:
            cur.execute("INSERT IGNORE INTO experiments(id,status,manifest_json,config_hash,source_revision,"
                        "created_at,completed_at,artifact_path) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                        (run["id"], run["status"], canonical(run), run["config_hash"], run["source_revision"],
                         sql_time(run["frozen_at"]), sql_time(run["completed_at"]), str(location)))
            if cur.rowcount:
                for job_id, block in grouped.items():
                    first, last = block[0], block[-1]
                    scenario, mode = first["scenario"], first["mode"]
                    status = "completed" if all(row["status"] == "completed" for row in block) else "recorded"
                    start, end = sql_time(first["started_at"]), sql_time(last["finished_at"])
                    cur.execute("INSERT INTO jobs(id,station_id,status,mode,target_g,tolerance_g,batch_size,"
                                "scenario_json,seed,config_hash,model_id,created_at,started_at,finished_at,source)"
                                " VALUES (%s,'station-01',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'experiment')",
                                (job_id, status, mode, run["target_g"], run["tolerance_g"], len(block),
                                 canonical({"id": scenario, "block": int(first["block"])}),
                                 run.get("master_seed", int(first["seed"])), run["config_hash"], first["model_id"] or None, start, start, end))
                    cur.execute("INSERT INTO experiment_jobs VALUES (%s,%s,%s,%s,%s)",
                                (run["id"], job_id, scenario, int(first["block"]), int(first["order"])))
                cur.executemany("INSERT INTO fills(id,job_id,ordinal,status,target_g,cutoff_g,settled_sensor_g,"
                                "reference_net_g,true_net_g,error_g,within_tolerance,fill_duration_s,cycle_duration_s,"
                                "fault_code,model_id,model_fallback,origin,started_at,finished_at,detail_json) VALUES ("
                                + ",".join(["%s"] * 20) + ")", [db_attempt(row) for row in attempts])
        db.commit()
    print(f"{NOTICE}. Imported experiment {run['id']} and verified {len(attempts)} attempts.")
