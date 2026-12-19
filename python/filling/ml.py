"""Grouped offline regression and a small, inspectable JSON inference format."""
import csv
from dataclasses import asdict, replace
from datetime import datetime, timezone
import gzip
from hashlib import sha256
import io
import json
from pathlib import Path
from random import Random
from statistics import mean
from time import perf_counter

from .config import ROOT, PlantConfig, canonical, derive, digest, load_json, provenance
from .controllers import FEATURE_SETS, FEATURES, Fixed, features
from .simulation import run_fill

NOTICE = "SIMULATION — synthetic data"
RANGES = {
    "flow_factor": (0.8, 1.2, 0.015), "actuator_delay_s": (0.04, 0.12, 0.004),
    "sensor_delay_s": (0.05, 0.15, 0.005), "tau_s": (0.08, 0.18, 0.005),
    "noise_g": (0.05, 0.25, 0.01),
}


def write_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def csv_file(path, columns, rows):
    """Quote spreadsheet-evaluated text while preserving real numeric values."""
    path = Path(path)
    if path.suffix == ".gz":
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=columns)
    else:
        buffer = path.open("w", newline="")
        writer = csv.DictWriter(buffer, fieldnames=columns)
    with buffer:
        writer.writeheader()
        writer.writerows({key: "'" + value if isinstance(value, str) and
                          value.lstrip().startswith(("=", "+", "-", "@")) else value
                          for key, value in row.items()} for row in rows)
        if path.suffix == ".gz":
            path.write_bytes(gzip.compress(buffer.getvalue().encode(), mtime=0))


def peak_mib():
    import resource
    import sys
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024**2 if sys.platform == "darwin" else 1024)


def batch_split(cfg):
    master = cfg["seed"]
    groups = [f"development-{i + 1:03d}" for i in range(cfg["batches"])]
    Random(derive("development-split", master)).shuffle(groups)
    t, v = cfg["train_batches"], cfg["validation_batches"]
    if not (0 < t < t + v < len(groups)):
        raise ValueError("Expected nonempty disjoint training, validation and predictor-test splits")
    return dict(zip(("train", "validation", "test"), (groups[:t], groups[t:t+v], groups[t+v:])))


def dataset(args):
    cfg = load_json(args.config)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    start = perf_counter()
    splits = batch_split(cfg)
    master = cfg["seed"]
    inputs, labels, audit = [], [], []
    for split, groups in splits.items():
        for batch in sorted(groups):
            params_rng = Random(derive("development-plant", master, batch))
            base = {key: params_rng.uniform(low, high) for key, (low, high, _) in RANGES.items()}
            for ordinal in range(1, cfg["fills_per_batch"] + 1):
                seed = derive("development-fill", master, batch, ordinal)
                rng = Random(derive(seed, "nuisance"))
                changed = {key: min(high, max(low, base[key] + rng.uniform(-jitter, jitter)))
                           for key, (low, high, jitter) in RANGES.items()}
                trial_config = replace(PlantConfig(dt_s=cfg["dt_s"]), **changed)
                cutoff = Random(derive(seed, "threshold")).uniform(65, 85)
                fill = run_fill(trial_config, seed, cfg["target_g"], cfg["tolerance_g"], Fixed(cutoff))
                attempt_id = f"{batch}-{ordinal:02}"
                fields = {"attempt_id": attempt_id, "batch_id": batch, "split": split, "origin": "simulation"}
                snap = features(fill.stop_observation) if fill.stop_observation else None
                audit.append({**fields, "seed": seed, "planned_cutoff_g": cutoff,
                              "status": fill.result["status"], "fault_code": fill.result["fault_code"],
                              "usable": fill.result["status"] == "completed" and snap is not None})
                if audit[-1]["usable"]:
                    inputs.append({**fields, **dict(zip(FEATURES, snap))})
                    labels.append({"attempt_id": attempt_id, "origin": "simulation",
                                   "residual_g": fill.settled - fill.stop_observation.measured_net_g})
    csv_file(output / "features.csv.gz", inputs[0].keys(), inputs)
    csv_file(output / "labels.csv.gz", labels[0].keys(), labels)
    csv_file(output / "attempts.csv.gz", audit[0].keys(), audit)
    data_hashes = {name: sha256((output / name).read_bytes()).hexdigest() for name in
                   ("features.csv.gz", "labels.csv.gz", "attempts.csv.gz")}
    write_json(output / "manifest.json", {
        "notice": NOTICE, "origin": "simulation", "config": cfg, "config_hash": digest(cfg),
        "split": splits, "feature_order": list(FEATURES), "attempts": len(audit),
        "usable": len(inputs), "faults": sum(row["status"] == "fault" for row in audit),
        "generation_ranges_and_max_uniform_jitter": RANGES,
        "seed_derivation": "SHA-256 namespaces development-split, development-plant, development-fill",
        "label": "settled_sensor_net_g - measured_net_g_at_stop_command", "file_sha256": data_hashes,
        "wall_runtime_s": perf_counter() - start, "peak_mib": peak_mib(), **provenance(),
    })
    print(f"{NOTICE}. {len(audit)} development attempts; {len(inputs)} usable labels.")


def read_groups(root, manifest):
    import numpy as np

    for filename, expected in manifest["file_sha256"].items():
        if sha256((root / filename).read_bytes()).hexdigest() != expected:
            raise ValueError("Dataset file hash differs from its manifest")
    split = manifest["split"]
    batch_ids = [bid for ids in split.values() for bid in ids]
    if len(batch_ids) != len(set(batch_ids)):
        raise ValueError("Development groups overlap")
    with gzip.open(root / "labels.csv.gz", "rt") as stream:
        labels = {row["attempt_id"]: float(row["residual_g"]) for row in csv.DictReader(stream)}
    x, y = {s: [] for s in split}, {s: [] for s in split}
    with gzip.open(root / "features.csv.gz", "rt") as stream:
        for row in csv.DictReader(stream):
            part = row["split"]
            if row["batch_id"] not in split[part]:
                raise ValueError("Feature row is in the wrong group")
            x[part].append([float(row[field]) for field in FEATURES])
            y[part].append(labels.pop(row["attempt_id"]))
    if labels:
        raise ValueError("Unmatched label rows")
    return {s: (np.asarray(x[s]), np.asarray(y[s])) for s in split}


def train(args):
    import numpy as np
    from sklearn.dummy import DummyRegressor
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.linear_model import LinearRegression
    from threadpoolctl import threadpool_limits

    started = perf_counter()
    root = Path(args.dataset)
    manifest = load_json(root / "manifest.json")
    groups = read_groups(root, manifest)
    training, validation = groups["train"], groups["validation"]
    seed = manifest["config"]["seed"]
    candidates = [("mean", "Mean residual", DummyRegressor()),
                  ("linear", "Linear regression", LinearRegression())]
    for depth in (4, 8):
        for leaf in (10, 5):
            estimator = RandomForestRegressor(n_estimators=100, max_depth=depth,
                                              min_samples_leaf=leaf, n_jobs=1, random_state=seed)
            candidates.append((f"forest_{depth}_{leaf}", f"Random forest (depth {depth}, leaf {leaf})", estimator))

    def metrics(expected, predicted):
        errors = predicted - expected
        return {"mae_g": float(np.mean(np.abs(errors))), "bias_g": float(np.mean(errors)), "n": len(errors)}

    validation_scores = {}
    with threadpool_limits(limits=1):
        for key, _, estimator in candidates:
            estimator.fit(*training)
            validation_scores[key] = metrics(validation[1], estimator.predict(validation[0]))
        best_mae = min(value["mae_g"] for value in validation_scores.values())
        margin = manifest["config"]["selection_margin_g"]
        kind, name, selected = next(item for item in candidates
                                    if validation_scores[item[0]]["mae_g"] <= best_mae + margin)
        # Open the held-out predictor-test set only after selecting the model.
        test_x, test_y = groups["test"]
        test_predictions = selected.predict(test_x)
        test_scores = metrics(test_y, test_predictions)
    exported = export_estimator(kind, selected)
    if not np.allclose(test_predictions, JsonPredictor(exported).predict(test_x), atol=1e-8, rtol=1e-8):
        raise RuntimeError("Exported local inference differs from trained estimator")
    encoded = (canonical(exported) + "\n").encode()
    model_sha = sha256(encoded).hexdigest()
    model_id = "ml-" + model_sha[:24]
    base = Path(args.output)
    registry = base / model_id
    alias = base / "selected"
    metadata = {
        "id": model_id, "notice": NOTICE, "origin": "simulation", "format_version": 1,
        "sha256": model_sha, "selected_name": name, "kind": kind,
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "selection_rule": f"Choose simplest candidate within {margin} g of minimum validation residual MAE",
        "validation_scores": validation_scores, "test_metrics": test_scores,
        "feature_order": list(FEATURES), "batch_ids": manifest["split"],
        "batch_counts": {part: len(ids) for part, ids in manifest["split"].items()},
        "seed": seed, "dataset_config_hash": manifest["config_hash"],
        "dataset_file_sha256": manifest["file_sha256"],
        "usable_development_labels": manifest["usable"], "generation": manifest["config"],
        "training_ranges_and_max_uniform_jitter": RANGES,
        "training_wall_runtime_s": perf_counter() - started, "peak_mib": peak_mib(), **provenance(),
    }
    for path in (registry, alias):
        path.mkdir(parents=True, exist_ok=True)
        if path == registry and (path / "metadata.json").is_file():
            existing = load_json(path / "metadata.json")
            if existing["dataset_file_sha256"] != metadata["dataset_file_sha256"]:
                raise ValueError("Identical predictions came from another dataset; use a new output directory")
            metadata = existing
        (path / "model.json").write_bytes(encoded)
        write_json(path / "metadata.json", metadata)
        (path / "MODEL_CARD.md").write_text(model_card(metadata))
    print(f"{NOTICE}. Selected {name} ({model_id}), held-out residual MAE {test_scores['mae_g']:.6f} g.")


def export_estimator(kind, model):
    if kind == "mean":
        return {"kind": "mean", "value": float(model.constant_[0, 0])}
    if kind == "linear":
        return {"kind": "linear", "coefficients": model.coef_.tolist(), "intercept": float(model.intercept_)}
    trees = []
    for fitted in model.estimators_:
        tree = fitted.tree_
        trees.append(list(zip(tree.children_left.tolist(), tree.children_right.tolist(),
                              tree.feature.tolist(), tree.threshold.tolist(), tree.value[:, 0, 0].tolist())))
    return {"kind": "forest", "trees": trees}


def tree_value(tree, values):
    index = 0
    while True:
        left, right, feature, threshold, value = tree[index]
        if left == -1:
            return value
        index = left if values[feature] <= threshold else right


class JsonPredictor:
    """Pure-Python inference for data-only model files, so the same file runs in CPython and Pyodide."""
    KINDS = {"mean", "linear", "forest", "gbm", "mlp", "policy"}

    def __init__(self, model):
        self.model = model
        self.feature_order = tuple(model.get("features", FEATURES))

    def predict(self, rows):
        from struct import pack, unpack

        model = self.model
        kind = model["kind"]

        def one(row):
            if len(row) != len(self.feature_order):
                raise ValueError("Wrong feature count")
            if kind == "mean":
                return model["value"]
            if kind == "linear":
                return model["intercept"] + sum(float(x) * c for x, c in zip(row, model["coefficients"]))
            if kind == "mlp":
                layer = [(float(x) - m) / s for x, m, s in zip(row, model["mean"], model["scale"])]
                last = len(model["layers"]) - 1
                for depth, (weights, bias) in enumerate(model["layers"]):
                    layer = [b + sum(v * w[j] for v, w in zip(layer, weights)) for j, b in enumerate(bias)]
                    if depth < last:
                        layer = [v if v > 0 else 0.0 for v in layer]
                return layer[0]
            if kind == "policy":
                # Tabular Q-learning policy: the learned stop margin for the current flow and in-flight state.
                index = []
                for name, edges in model["bins"]:
                    value = float(row[self.feature_order.index(name)])
                    index.append(sum(value >= edge for edge in edges))
                table = model["margins"]
                for i in index:
                    table = table[i]
                return table
            # sklearn casts tree inputs to float32 before following branches.
            values = [unpack("f", pack("f", x))[0] for x in row]
            if kind == "gbm":
                return model["init"] + model["learning_rate"] * sum(tree_value(tree, values) for tree in model["trees"])
            return mean(tree_value(tree, values) for tree in model["trees"])
        return [one(row) for row in rows]


def load_model(path):
    folder = Path(path)
    metadata = load_json(folder / "metadata.json")
    data = (folder / "model.json").read_bytes()
    actual = sha256(data).hexdigest()
    model = json.loads(data)
    order = tuple(metadata.get("feature_order", ()))
    if (metadata.get("sha256") != actual or metadata.get("id") != "ml-" + actual[:24] or
            metadata.get("origin") != "simulation" or metadata.get("format_version") != 1 or
            order not in FEATURE_SETS or tuple(model.get("features", FEATURES)) != order):
        raise ValueError("Model artifact failed identity or feature-schema checks")
    if model["kind"] not in JsonPredictor.KINDS:
        raise ValueError("Unknown model representation")
    return JsonPredictor(model), metadata


def model_card(m):
    test = m["test_metrics"]
    validation = "\n".join(f"| {name} | {score['mae_g']:.6f} |"
                           for name, score in m["validation_scores"].items())
    return f"""# Liquid Filling Lab model card

{NOTICE}. This model uses synthetic datasets exclusively.

**Selected predictor** {m['selected_name']} (`{m['id']}`). Dataset configuration SHA-256 `{m['dataset_config_hash']}`. Inference artifact SHA-256 `{m['sha256']}`.

## Data and selection

The 120 independent development batches were split by batch into 84 training, 18 validation, and 18 predictor-test batches. The selected pipeline used {m['usable_development_labels']} usable residual labels across those splits. Each attempted example stopped at its sampled sensor threshold before measuring the settled label. Training excludes simulator truth, parameters, future observations, synthetic reference readings and scenario IDs. The separate closed-loop evaluation uses a distinct seed namespace.

The target label is settled **station sensor** net mass minus the reading at the pump-stop decision. Closed-loop accuracy is scored using a separate synthetic balance. The training domain includes flow factors 0.8–1.2, actuator delays 0.04–0.12 s, sensor delays 0.05–0.15 s, time constants 0.08–0.18 s and sensor noise SD 0.05–0.25 g. The delayed/noisy evaluation condition is outside those training delays and noise.

{m['selection_rule']}. The candidate order is mean residual, linear regression, then forests ordered by shallower depth and larger minimum leaf.

| Validation candidate | Residual MAE (g) |
| --- | ---: |
{validation}

Held-out predictor residual MAE was **{test['mae_g']:.6f} g** with signed prediction-minus-label bias **{test['bias_g']:+.6f} g** across {test['n']} held-out labels. These scores characterize regression on simulated observations.

## Inference and limitations

Features in order are `{', '.join(m['feature_order'])}`. Slope and population standard deviation use a trailing 0.5 s of filtered station data. Predictions are bounded to 0–8 g. Insufficient history, invalid values or prediction errors use the fixed threshold. Artifact loading checks SHA-256 and feature order and reads data-only JSON.

Seed `{m['seed']}`. Fitting and inline inference-parity checks took {m['training_wall_runtime_s']:.2f} s with process peak RSS {m['peak_mib']:.1f} MiB on the tested Mac. Library versions and dataset split identities are in the model metadata. No hardware validation, process certification or physical accuracy claims follow from the simulated scores.
"""
