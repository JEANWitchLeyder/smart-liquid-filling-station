"""AI lab: model leaderboard, physics-informed predictor, anomaly detector, RL agent and waste costs.

Run with `python -m filling ai-lab --config config/ai_lab.json --output artifacts/ai`. Everything is
simulated. Training uses the development seeds only; the closed-loop checks reuse the frozen study seeds
and add a confirmation study with seeds that no part of this work has seen.
"""
from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import gzip
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from statistics import mean, median
from time import perf_counter

from . import anomaly
from .config import ROOT, PlantConfig, canonical, derive, digest, load_json, provenance, scenario_config
from .controllers import FEATURES, PHYSICS_FEATURES, Fixed, controller_for, physics_features
from .experiments import MODE_NAMES, PRIMARY_SCENARIOS
from .ml import NOTICE, RANGES, JsonPredictor, batch_split, csv_file, peak_mib, write_json
from .simulation import Fill, run_fill

FEATURE_LABELS = {
    "measured_net_g": "Scale reading", "measured_slope_g_s": "Flow (0.5 s)", "trailing_std_g": "Reading spread",
    "elapsed_fill_s": "Fill time", "target_g": "Target", "slope_2s_g_s": "Flow (2 s fit)",
    "inflight_g": "In-flight mass (physics)",
}
SET_NAMES = {"v1": "Original 5 features", "v2": "Physics-informed 7 features"}


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def plant_for(ranges, master, batch, ordinal):
    params_rng = Random(derive("development-plant", master, batch))
    base = {key: params_rng.uniform(low, high) for key, (low, high, _) in ranges.items()}
    seed = derive("development-fill", master, batch, ordinal)
    rng = Random(derive(seed, "nuisance"))
    # The batch base is drawn once per batch; recomputing it per fill reproduces ml.dataset exactly.
    changed = {key: min(high, max(low, base[key] + rng.uniform(-jitter, jitter)))
               for key, (low, high, jitter) in ranges.items()}
    return seed, changed


# ---- 1. Physics-informed development dataset -----------------------------------------------------
def physics_dataset(training, output):
    """Re-run the published development fills and keep the 7-feature vector at each pump stop."""
    splits = batch_split(training)
    master = training["seed"]
    rows = []
    for split, groups in splits.items():
        for batch in sorted(groups):
            for ordinal in range(1, training["fills_per_batch"] + 1):
                seed, changed = plant_for(RANGES, master, batch, ordinal)
                cfg = replace(PlantConfig(dt_s=training["dt_s"]), **changed)
                cutoff = Random(derive(seed, "threshold")).uniform(65, 85)
                fill = run_fill(cfg, seed, training["target_g"], training["tolerance_g"], Fixed(cutoff))
                if fill.result["status"] != "completed" or fill.stop_observation is None:
                    continue
                x = physics_features(fill.stop_observation)
                if x is None:
                    continue
                rows.append({"attempt_id": f"{batch}-{ordinal:02}", "batch_id": batch, "split": split,
                             **dict(zip(PHYSICS_FEATURES, x)),
                             "residual_g": fill.settled - fill.stop_observation.measured_net_g})
    output.mkdir(parents=True, exist_ok=True)
    csv_file(output / "physics_features.csv.gz", rows[0].keys(), rows)
    return rows, splits


def check_against_published(rows):
    """The first five columns must equal the published development features."""
    published = {}
    with gzip.open(ROOT / "artifacts/dataset/features.csv.gz", "rt") as stream:
        import csv
        for row in csv.DictReader(stream):
            published[row["attempt_id"]] = [float(row[f]) for f in FEATURES]
    matched = 0
    for row in rows:
        if row["attempt_id"] in published:
            if any(abs(a - row[f]) > 1e-9 for a, f in zip(published[row["attempt_id"]], FEATURES)):
                raise RuntimeError("Re-generated development features differ from the published dataset")
            matched += 1
    return matched


def arrays(rows, columns):
    import numpy as np
    parts = {}
    for split in ("train", "validation", "test"):
        subset = [r for r in rows if r["split"] == split]
        parts[split] = (np.asarray([[r[c] for c in columns] for r in subset]),
                        np.asarray([r["residual_g"] for r in subset]))
    return parts


# ---- 2. Leaderboard candidates ---------------------------------------------------------------------
def candidates(seed):
    from sklearn.dummy import DummyRegressor
    from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
    from sklearn.linear_model import LinearRegression
    from sklearn.neural_network import MLPRegressor
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    for set_key, columns in (("v1", FEATURES), ("v2", PHYSICS_FEATURES)):
        yield set_key, columns, "mean", "Mean residual (baseline)", DummyRegressor()
        yield set_key, columns, "linear", "Linear regression", LinearRegression()
        yield set_key, columns, "forest", "Random forest", RandomForestRegressor(
            n_estimators=100, max_depth=8, min_samples_leaf=5, n_jobs=1, random_state=seed)
        yield set_key, columns, "gbm", "Gradient boosting", GradientBoostingRegressor(
            n_estimators=200, max_depth=3, learning_rate=0.05, subsample=0.8, random_state=seed)
        yield set_key, columns, "mlp", "Neural network (MLP 32-16)", make_pipeline(
            StandardScaler(), MLPRegressor(hidden_layer_sizes=(32, 16), alpha=1e-3, learning_rate_init=3e-3,
                                           max_iter=3000, early_stopping=True, n_iter_no_change=40,
                                           random_state=seed))


def tree_rows(tree, value=None):
    values = tree.value[:, 0, 0] if value is None else value
    return list(zip(tree.children_left.tolist(), tree.children_right.tolist(), tree.feature.tolist(),
                    tree.threshold.tolist(), [float(v) for v in values]))


def export(kind, est, columns):
    base = {"features": list(columns)}
    if kind == "mean":
        return {**base, "kind": "mean", "value": float(est.constant_[0, 0])}
    if kind == "linear":
        return {**base, "kind": "linear", "coefficients": est.coef_.tolist(), "intercept": float(est.intercept_)}
    if kind == "forest":
        return {**base, "kind": "forest", "trees": [tree_rows(t.tree_) for t in est.estimators_]}
    if kind == "gbm":
        return {**base, "kind": "gbm", "init": float(est.init_.constant_[0, 0]), "learning_rate": est.learning_rate,
                "trees": [tree_rows(t[0].tree_) for t in est.estimators_]}
    scaler, net = est[0], est[1]
    return {**base, "kind": "mlp", "mean": scaler.mean_.tolist(), "scale": scaler.scale_.tolist(),
            "layers": [[w.tolist(), b.tolist()] for w, b in zip(net.coefs_, net.intercepts_)]}


def residual_metrics(expected, predicted):
    import numpy as np
    errors = np.asarray(predicted) - expected
    return {"mae_g": float(np.mean(np.abs(errors))), "bias_g": float(np.mean(errors)), "n": int(len(errors))}


# ---- 3. Closed-loop checks ---------------------------------------------------------------------------
def frozen_seeds():
    frozen = load_json(ROOT / "artifacts/evaluation/frozen.json")
    return {(r["scenario"], r["block"], r["ordinal"]): r["seed"] for r in frozen["trial_seeds"]}, frozen


def confirmation_seeds(master):
    return {(s, b, o): derive("ai-lab-confirmation", master, s, b, o)
            for s in PRIMARY_SCENARIOS for b in range(1, 5) for o in range(1, 6)}


def run_controller(mode, seeds, timer, predictor=None, alpha=0.5, target=80, tolerance=1):
    """Blocks of five fills, a fresh controller per block, as in the frozen protocol."""
    rows = []
    for scenario in PRIMARY_SCENARIOS:
        for block in range(1, 5):
            controller = controller_for(mode, target, timer, predictor, alpha)
            for ordinal in range(1, 6):
                fill = run_fill(scenario_config(scenario, ordinal), seeds[scenario, block, ordinal],
                                target, tolerance, controller)
                r = fill.result
                rows.append({"scenario": scenario, "block": block, "ordinal": ordinal, "status": r["status"],
                             "error_g": r["error_g"], "within": bool(r["within_tolerance"]),
                             "cycle_s": r["cycle_duration_s"], "fallback": r["model_fallback"]})
    return rows


def outcome(rows, tolerance=1):
    def stats(subset):
        done = [r for r in subset if r["status"] == "completed"]
        errors = [r["error_g"] for r in done]
        n = len(subset)
        return {"scheduled": n, "completed": len(done), "within": sum(r["within"] for r in done),
                "compliance": sum(r["within"] for r in done) / n if n else None,
                "mae_g": mean(abs(e) for e in errors) if errors else None,
                "bias_g": mean(errors) if errors else None,
                "giveaway_g": mean(max(e, 0.0) for e in errors) if errors else None,
                "underfill_rate": sum(e < -tolerance for e in errors) / len(errors) if errors else None,
                "overfill_rate": sum(e > tolerance for e in errors) / len(errors) if errors else None,
                "median_cycle_s": median(r["cycle_s"] for r in done) if done else None,
                "fallbacks": sum(r["fallback"] is not None for r in done)}
    result = {"all": stats(rows)}
    for scenario in PRIMARY_SCENARIOS:
        result[scenario] = stats([r for r in rows if r["scenario"] == scenario])
    return result


def match_frozen(mode_rows):
    """Re-running the four study controllers must reproduce the archived attempts exactly."""
    import csv
    recorded = {}
    with (ROOT / "artifacts/evaluation/attempts.csv").open(newline="") as stream:
        for row in csv.DictReader(stream):
            recorded[row["mode"], row["scenario"], int(row["block"]), int(row["ordinal"])] = float(row["error_g"])
    checked = 0
    for mode, rows in mode_rows.items():
        for r in rows:
            if abs(recorded[mode, r["scenario"], r["block"], r["ordinal"]] - r["error_g"]) > 1e-9:
                raise RuntimeError(f"Re-run of {mode} differs from the archived study")
            checked += 1
    return checked


# ---- 4. Explainability -------------------------------------------------------------------------------
def importance(est, x, y, columns, seed):
    from sklearn.inspection import permutation_importance
    result = permutation_importance(est, x, y, scoring="neg_mean_absolute_error", n_repeats=10,
                                    random_state=seed, n_jobs=1)
    return [{"feature": c, "label": FEATURE_LABELS[c], "mae_increase_g": float(m), "sd_g": float(s)}
            for c, m, s in zip(columns, result.importances_mean, result.importances_std)]


# ---- 5. Anomaly detector (robust covariance) -----------------------------------------------------------------------------
FAULTS = ("no_flow", "partial_clog", "noise_burst")


def anomaly_runs(master, batches, training, fills, faults, monitor_factory, inject=True, start_range=(2.0, 4.0),
                 duration_range=(2.0, 3.0)):
    """Fills on development plants. Returns per-fill score streams and injection times."""
    out = []
    for batch in sorted(batches):
        for ordinal in range(1, fills + 1):
            seed, changed = plant_for(RANGES, master, batch, ordinal)
            cfg = replace(PlantConfig(dt_s=training["dt_s"]), **changed)
            rng = Random(derive(seed, "anomaly-injection"))
            fault = faults[ordinal % len(faults)] if inject else None
            start = rng.uniform(*start_range)
            out.append(stream_fill(cfg, seed, fault, start, rng.uniform(*duration_range), monitor_factory))
    return out


def stream_fill(cfg, seed, fault, start, duration, monitor_factory, target=80):
    fill = Fill(cfg, seed, target, 1, Fixed())
    fill.monitor = monitor_factory()
    injected_at = None
    rows = []
    last = None
    extractor = anomaly.Extractor()
    while fill.result is None:
        fill.advance()
        if fault and injected_at is None and fill.state == "FILLING" and fill.elapsed >= start:
            fill.inject(fault, duration)
            injected_at = fill.elapsed
        if fill.history and fill.history[-1] is not last and fill.state == "FILLING":
            last = fill.history[-1]
            row = extractor.update(tuple(fill.history))
            if row is not None:
                rows.append((last[0], row))
    return {"fault": fault, "injected_at": injected_at, "rows": rows, "status": fill.result["status"],
            "fault_code": fill.result["fault_code"], "fill_end": fill.result["fill_duration_s"],
            "monitor": fill.monitor}


def train_anomaly(cfg, training, splits, output):
    import numpy as np
    from sklearn.covariance import MinCovDet

    a = cfg["anomaly"]
    master = training["seed"]
    no_monitor = lambda: None  # noqa: E731
    normal_train = anomaly_runs(master, splits["train"], training, a["fills_per_batch"], FAULTS, no_monitor, False)
    x = np.asarray([row for run in normal_train for _, row in run["rows"]])
    mcd = MinCovDet(random_state=master).fit(x[:, 1:])
    normal_val = anomaly_runs(master, splits["validation"], training, a["fills_per_batch"], FAULTS, no_monitor, False)
    flows = [row[0] for run in normal_train + normal_val for _, row in run["rows"]]
    model = {"kind": "robust_covariance", "features": list(anomaly.FEATURES),
             "location": mcd.location_.tolist(), "precision": mcd.get_precision().tolist(),
             "scale": np.sqrt(np.diag(mcd.covariance_)).tolist(), "alert_distance": 1.0,
             "flow_range": [round(min(flows) * a["flow_margin"][0], 4), round(max(flows) * a["flow_margin"][1], 4)]}
    scorer = anomaly.Detector(model)
    probe = x[:: max(1, len(x) // 400)]
    if not np.allclose(np.sqrt(mcd.mahalanobis(probe[:, 1:])), [scorer.distance(r) for r in probe],
                       rtol=1e-9, atol=1e-9):
        raise RuntimeError("Exported robust covariance differs from scikit-learn")

    # Alert distance from validation normal fills: the highest two-sample (debounced) peak, times a margin.
    def debounced_peak(run):
        scores = [scorer.distance(r) for _, r in run["rows"]]
        return max((min(a_, b_) for a_, b_ in zip(scores, scores[1:])), default=0.0)

    peaks = sorted(debounced_peak(run) for run in normal_val)
    model["alert_distance"] = round(quantile(peaks, a["normal_quantile"]) * a["margin_factor"], 3)
    threshold = 1.0
    scorer = anomaly.Detector(model)

    encoded = (canonical(model) + "\n").encode()
    (output / "anomaly.json").write_bytes(encoded)
    meta = {"sha256": sha256(encoded).hexdigest(), "threshold": threshold, "consecutive": 2,
            "alert_distance": model["alert_distance"], "flow_range": model["flow_range"],
            "trained_windows": int(len(x)), "trained_fills": len(normal_train), "validation_fills": len(normal_val),
            "features": list(anomaly.FEATURES), "method": "Minimum Covariance Determinant (robust Mahalanobis distance)",
            "support_fraction": float(mcd.support_.mean()),
            "threshold_rule": (f"Alert distance = {a['normal_quantile']:.3f} quantile of validation normal-fill "
                               f"debounced peaks x {a['margin_factor']}; flow range = training and validation "
                               f"min/max x {a['flow_margin']}")}
    write_json(output / "anomaly.meta.json", meta)

    # Test: held-out development plants, one normal and three fault fills per plant, plus the study scenarios.
    monitor = lambda: anomaly.Monitor(scorer, threshold)  # noqa: E731
    test_faults = anomaly_runs(master, splits["test"], training, a["fills_per_batch"], FAULTS, monitor, True)
    test_normal = anomaly_runs(master, splits["test"], training, a["fills_per_batch"], FAULTS, monitor, False)
    by_fault = {}
    for fault in FAULTS:
        runs = [r for r in test_faults if r["fault"] == fault]
        latencies, detected, rule = [], 0, []
        for run in runs:
            first = run["monitor"].first_alert_s
            if first is not None and first >= run["injected_at"]:
                detected += 1
                latencies.append(first - run["injected_at"])
            # Any rule-based station fault (NO_FLOW, SENSOR_TIMEOUT, ...) counts as caught by the existing rules.
            if run["fault_code"] is not None:
                rule.append(run["fill_end"] - run["injected_at"])
        by_fault[fault] = {"fills": len(runs), "detected": detected, "detection_rate": detected / len(runs),
                           "median_latency_s": median(latencies) if latencies else None,
                           "rule_detected": len(rule),
                           "rule_median_latency_s": median(rule) if rule else None}
    # A clog present for the whole fill, before the bottle has any normal flow to compare against.
    from_start = anomaly_runs(master, splits["test"], training, a["fills_per_batch"], ("partial_clog",), monitor,
                              True, (0.0, 0.0), (20.0, 20.0))
    caught = [r["monitor"].first_alert_s - r["injected_at"] for r in from_start
              if r["monitor"].first_alert_s is not None and r["monitor"].first_alert_s >= r["injected_at"]]
    early_clog = {"fills": len(from_start), "detected": len(caught), "detection_rate": len(caught) / len(from_start),
                  "median_latency_s": median(caught) if caught else None,
                  "rule_detected": sum(r["fault_code"] is not None for r in from_start)}
    expected = {"no_flow": "flow_low", "partial_clog": "flow_low", "noise_burst": "noise"}
    alerted = [r for r in test_faults if r["monitor"].first_alert_s is not None]
    cause = {"alerts": len(alerted), "correct": sum(r["monitor"].kind == expected[r["fault"]] for r in alerted)}
    early = sum(1 for r in test_faults if r["monitor"].first_alert_s is not None
                and r["monitor"].first_alert_s < r["injected_at"])
    false_fills = sum(1 for r in test_normal if r["monitor"].first_alert_s is not None)
    scenario_alarms = {}
    seeds, _ = frozen_seeds()
    for scenario in PRIMARY_SCENARIOS:
        flagged = total = 0
        for (s, b, o), seed in seeds.items():
            if s != scenario:
                continue
            run = stream_fill(scenario_config(s, o), seed, None, 0, 0, monitor)
            total += 1
            flagged += run["monitor"].first_alert_s is not None
        scenario_alarms[scenario] = {"fills": total, "flagged": flagged}
    examples = {}
    for fault in FAULTS:
        run = next((r for r in test_faults if r["fault"] == fault and r["monitor"].first_alert_s is not None), None)
        if run is None:
            continue
        examples[fault] = {"injected_at": run["injected_at"], "first_alert_s": run["monitor"].first_alert_s,
                           "threshold": threshold, "kind": run["monitor"].kind,
                           "points": [[round(t, 2), round(scorer.score(r), 3)] for t, r in run["rows"]]}
    return {"meta": meta, "faults": by_fault, "clog_from_start": early_clog, "cause_named": cause, "normal_test": {"fills": len(test_normal), "flagged": false_fills},
            "alerts_before_injection": early, "study_scenarios": scenario_alarms, "examples": examples,
            "fault_labels": {"no_flow": "Full blockage", "partial_clog": "Partial clog (45% flow)",
                             "noise_burst": "Scale noise burst (1.5 g)"}}


def quantile(values, fraction):
    values = sorted(values)
    index = (len(values) - 1) * fraction
    lower = int(index)
    upper = min(lower + 1, len(values) - 1)
    return values[lower] + (index - lower) * (values[upper] - values[lower])


# ---- 6. Reinforcement learning stop policy -------------------------------------------------------------
def rl_bins(cfg):
    r = cfg["rl"]
    gap = [round(-1.0 + i * r["gap_step_g"], 4) for i in range(round((r["gap_max_g"] + 1.0) / r["gap_step_g"]) + 1)]
    inflight = [round(r["inflight_step_g"] * i, 4) for i in range(1, round(r["inflight_max_g"] / r["inflight_step_g"]))]
    return gap, inflight


class Agent:
    """Tabular Q-learning: state = (in-flight mass bin, remaining-gap bin); actions = keep pumping or stop.

    Exploration is per episode: with probability epsilon the agent follows a random stop gap, which visits every
    stop state evenly. Q-learning is off-policy, so those episodes still train the greedy policy.
    """

    def __init__(self, gap_edges, inflight_edges, rng, epsilon):
        self.gap_edges, self.inflight_edges = gap_edges, inflight_edges
        shape = (len(inflight_edges) + 1, len(gap_edges) + 1)
        self.q = [[[0.0, 0.0] for _ in range(shape[1])] for _ in range(shape[0])]
        self.n = [[[0, 0] for _ in range(shape[1])] for _ in range(shape[0])]
        self.rng, self.epsilon = rng, epsilon
        self.explore_gap = None
        self.trajectory = []

    def state(self, x):
        gap = x[4] - x[0]
        inflight = x[6]
        return (sum(inflight >= e for e in self.inflight_edges), sum(gap >= e for e in self.gap_edges))

    def greedy_stop(self, s):
        (keep, stop), (n_keep, n_stop) = self.q[s[0]][s[1]], self.n[s[0]][s[1]]
        return bool(n_stop) and (not n_keep or stop >= keep)

    def begin(self):
        explore = self.rng.random() < self.epsilon
        self.explore_gap = self.rng.uniform(-0.5, self.gap_edges[-1]) if explore else None
        self.trajectory = []

    def act(self, x):
        gap = x[4] - x[0]
        if gap > self.gap_edges[-1]:
            return False
        s = self.state(x)
        stop = gap <= self.explore_gap if self.explore_gap is not None else self.greedy_stop(s)
        self.trajectory.append((s, stop))
        return stop

    def value(self, s):
        visited = [q for q, n in zip(self.q[s[0]][s[1]], self.n[s[0]][s[1]]) if n]
        return max(visited) if visited else None

    def learn(self, reward):
        """Backward Q-learning sweep: stop targets the terminal reward, keep targets the next state's best value."""
        for i in range(len(self.trajectory) - 1, -1, -1):
            s, stop = self.trajectory[i]
            if stop or i + 1 == len(self.trajectory):
                target = reward
            else:
                target = self.value(self.trajectory[i + 1][0])
                if target is None:
                    continue
            a = int(stop)
            self.n[s[0]][s[1]][a] += 1
            q = self.q[s[0]][s[1]]
            q[a] += (target - q[a]) / self.n[s[0]][s[1]][a]

    def margins(self):
        """The greedy policy as a stop margin per in-flight bin: stop once the remaining gap is inside it."""
        table = []
        for i in range(len(self.q)):
            margin = -1.0
            for j in range(len(self.gap_edges) + 1):
                if self.greedy_stop((i, j)):
                    margin = self.gap_edges[min(j, len(self.gap_edges) - 1)]
                elif j > 0 and self.gap_edges[j - 1] >= 0 and sum(self.n[i][j]):
                    break
            table.append(round(margin, 4))
        return table


class AgentController(Fixed):
    def __init__(self, agent, explore):
        super().__init__()
        self.agent, self.explore = agent, explore

    def decide(self, obs):
        from .controllers import Decision
        x = physics_features(obs)
        if x is None:
            return Decision(False, obs.target_g)
        return Decision(self.agent.act(x), None)


def train_rl(cfg, training, splits):
    r = cfg["rl"]
    gap_edges, inflight_edges = rl_bins(cfg)
    rng = Random(derive("rl-agent", r["seed"]))
    agent = Agent(gap_edges, inflight_edges, rng, r["epsilon_start"])
    master = training["seed"]
    batches = sorted(splits["train"])
    curve, window = [], []
    started = perf_counter()
    for episode in range(1, r["episodes"] + 1):
        agent.epsilon = max(r["epsilon_end"], r["epsilon_start"] * (1 - episode / (0.8 * r["episodes"])))
        batch = batches[rng.randrange(len(batches))]
        ordinal = rng.randrange(1, training["fills_per_batch"] + 1)
        seed, changed = plant_for(RANGES, master, batch, ordinal)
        seed = derive("rl-episode", r["seed"], episode)
        plant = replace(PlantConfig(dt_s=training["dt_s"]), **changed)
        agent.begin()
        fill = run_fill(plant, seed, training["target_g"], 1, AgentController(agent, True))
        if fill.result["status"] != "completed":
            reward = -10.0
        else:
            # The agent sees only the settled station scale, never the evaluator's reference balance.
            reward = -abs(fill.settled - training["target_g"])
        agent.learn(reward)
        if agent.explore_gap is None:
            window.append(-reward)
        if episode % r["curve_every"] == 0:
            curve.append({"episode": episode, "mean_abs_error_g": mean(window) if window else None,
                          "greedy_episodes": len(window), "epsilon": round(agent.epsilon, 3)})
            window = []
    margins = agent.margins()
    model = {"kind": "policy", "features": list(PHYSICS_FEATURES),
             "bins": [["inflight_g", inflight_edges]], "margins": margins}
    return model, {"curve": curve, "episodes": r["episodes"], "train_wall_s": perf_counter() - started,
                   "states": len(margins) * (len(gap_edges) + 1), "margins": margins,
                   "inflight_edges": inflight_edges, "gap_step_g": r["gap_step_g"], "alpha": "1/visits (sample average)",
                   "epsilon": [r["epsilon_start"], r["epsilon_end"]],
                   "reward": "minus the absolute settled station-scale error (g); -10 for a faulted fill"}


# ---- Registry --------------------------------------------------------------------------------------------
def register(model, name, kind, scores, test_scores, training, extra, card, created_at=None):
    encoded = (canonical(model) + "\n").encode()
    model_sha = sha256(encoded).hexdigest()
    model_id = "ml-" + model_sha[:24]
    folder = ROOT / load_json(ROOT / "config/station.json")["models"] / model_id
    folder.mkdir(parents=True, exist_ok=True)
    published = ROOT / "artifacts/dataset/manifest.json"
    manifest = load_json(published)
    metadata = {
        "id": model_id, "notice": NOTICE, "origin": "simulation", "format_version": 1, "sha256": model_sha,
        "selected_name": name, "kind": kind, "created_at": created_at or utc(),
        "validation_scores": scores, "test_metrics": test_scores, "feature_order": model["features"],
        "batch_ids": manifest["split"], "batch_counts": {p: len(v) for p, v in manifest["split"].items()},
        "seed": training["seed"], "dataset_config_hash": manifest["config_hash"],
        "dataset_file_sha256": manifest["file_sha256"], "usable_development_labels": manifest["usable"],
        "generation": manifest["config"], "training_ranges_and_max_uniform_jitter": RANGES, **extra,
    }
    (folder / "model.json").write_bytes(encoded)
    write_json(folder / "metadata.json", metadata)
    (folder / "MODEL_CARD.md").write_text(card(metadata))
    return metadata


def physics_card(m):
    return f"""# Physics-informed residual model card

{NOTICE}. This model uses synthetic datasets exclusively.

**Predictor** {m['selected_name']} (`{m['id']}`), artifact SHA-256 `{m['sha256']}`.

It is trained on the same 120 development batches, split and seeds as the original model. Two features are added
to the original five: the flow from a least-squares line through the last 2 s of filtered scale readings, and the
negative intercept of that line. The intercept is the mass that is already delivered or still in flight, because a
delayed scale reading lags the bottle by flow x total dead time. Training covers only the original ranges
(actuator delay 0.04-0.12 s, sensor delay 0.05-0.15 s, noise 0.05-0.25 g).

Validation residual MAE **{m['validation_scores'][m['kind']]['mae_g']:.4f} g**; held-out residual MAE
**{m['test_metrics']['mae_g']:.4f} g** over {m['test_metrics']['n']} labels. See `artifacts/ai/report.json` for the
closed-loop results, including the delayed and noisy stress scenario that lies outside the training ranges.
Predictions are bounded to 0-8 g; missing history, invalid values or inference errors use the fixed threshold.
"""


def policy_card(m):
    return f"""# Reinforcement-learning stop policy card

{NOTICE}. A tabular Q-learning agent learned when to stop the pump by trial and error in the simulator.

**Policy** {m['selected_name']} (`{m['id']}`), artifact SHA-256 `{m['sha256']}`.

State: in-flight mass bin and remaining-gap bin. Actions: keep pumping or stop. Reward: minus the absolute settled
station-scale error. Episodes use plants drawn from the 84 training batches' ranges only. The learned policy is
stored as a stop margin per in-flight bin and runs through the same bounded, fallback-protected controller as the
regression models. See `artifacts/ai/report.json` for the learning curve and closed-loop results.
"""


# ---- Main ----------------------------------------------------------------------------------------------------
def run(args):
    import numpy as np
    from threadpoolctl import threadpool_limits

    started = perf_counter()
    cfg = load_json(args.config)
    training = load_json(ROOT / "config/training.json")
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    seed = training["seed"]
    log = lambda text: print(f"[{perf_counter() - started:6.1f}s] {text}", flush=True)  # noqa: E731

    rows, splits = physics_dataset(training, output)
    matched = check_against_published(rows)
    log(f"Physics dataset: {len(rows)} labels, {matched} rows match the published features")

    frozen_map, frozen = frozen_seeds()
    confirm_map = confirmation_seeds(cfg["confirmation_seed"])
    if set(frozen_map.values()) & set(confirm_map.values()):
        raise RuntimeError("Confirmation seeds overlap the frozen study")
    timer = frozen["timer_calibration"]["coefficient_g_s"]

    baselines = {}
    for mode in ("timer", "fixed", "adaptive"):
        f_rows = run_controller(mode, frozen_map, timer)
        baselines[mode] = {"frozen_rows": f_rows, "confirm": outcome(run_controller(mode, confirm_map, timer))}
    from .ml import load_model
    original, original_meta = load_model(ROOT / "artifacts/models/selected")
    orig_rows = run_controller("ml", frozen_map, timer, original)
    checked = match_frozen({**{m: b["frozen_rows"] for m, b in baselines.items()}, "ml": orig_rows})
    log(f"Re-ran the four study controllers: {checked} attempts match the archive exactly")

    board = []
    fitted = {}
    with threadpool_limits(limits=1):
        for set_key, columns, kind, name, est in candidates(seed):
            data = arrays(rows, columns)
            t0 = perf_counter()
            est.fit(*data["train"])
            fit_s = perf_counter() - t0
            exported = export(kind, est, columns)
            predictor = JsonPredictor(exported)
            test_x, test_y = data["test"]
            if not np.allclose(est.predict(test_x), predictor.predict(test_x.tolist()), atol=1e-7, rtol=1e-7):
                raise RuntimeError(f"Exported {kind} differs from scikit-learn")
            key = f"{kind}_{set_key}"
            fitted[key] = (est, exported, predictor, columns, data)
            entry = {"key": key, "kind": kind, "name": name, "feature_set": set_key, "features": list(columns),
                     "validation": residual_metrics(data["validation"][1], est.predict(data["validation"][0])),
                     "test": residual_metrics(test_y, est.predict(test_x)), "fit_s": fit_s,
                     "parameters": parameter_count(exported)}
            entry["closed_loop"] = outcome(run_controller("ml", frozen_map, timer, predictor))
            entry["confirmation"] = outcome(run_controller("ml", confirm_map, timer, predictor))
            entry["importance"] = importance(est, test_x, test_y, columns, seed)
            board.append(entry)
            log(f"{key:12s} val {entry['validation']['mae_g']:.3f} g · study "
                f"{entry['closed_loop']['all']['within']}/60 · confirmation {entry['confirmation']['all']['within']}/60")

    margin = training["selection_margin_g"]
    best = min(e["validation"]["mae_g"] for e in board)
    chosen = next(e for e in board if e["validation"]["mae_g"] <= best + margin)
    log(f"Selected {chosen['key']} by validation MAE (best {best:.4f} g, margin {margin} g)")

    agent_model, rl_info = train_rl(cfg, training, splits)
    rl_predictor = JsonPredictor(agent_model)
    rl_info["closed_loop"] = outcome(run_controller("ml", frozen_map, timer, rl_predictor))
    rl_info["confirmation"] = outcome(run_controller("ml", confirm_map, timer, rl_predictor))
    log(f"RL agent: study {rl_info['closed_loop']['all']['within']}/60, "
        f"confirmation {rl_info['confirmation']['all']['within']}/60")

    anomaly_report = train_anomaly(cfg, training, splits, output)
    log(f"Anomaly detector: {anomaly_report['faults']}")

    # Register the RL policy first, then the selected model, so the newest registered model is the selected one.
    rl_meta = register(agent_model, "Q-learning stop policy (reinforcement learning)", "rl_policy",
                       {"rl_policy": {"mae_g": None, "bias_g": None, "n": 0}},
                       {"mae_g": None, "bias_g": None, "n": 0}, training,
                       {"selection_rule": "Reinforcement learning; no residual regression",
                        "rl": {k: rl_info[k] for k in ("episodes", "reward", "alpha", "epsilon")}}, policy_card)
    est, exported, predictor, columns, data = fitted[chosen["key"]]
    scores = {e["key"]: e["validation"] for e in board}
    selected_meta = register(exported, f"{chosen['name']} · {SET_NAMES[chosen['feature_set']]}", chosen["key"],
                             scores, chosen["test"], training,
                             {"selection_rule": f"Lowest validation residual MAE; simplest within {margin} g",
                              "physics_dataset_sha256": sha256((output / "physics_features.csv.gz").read_bytes()).hexdigest()},
                             physics_card,
                             # One second after the policy, so the selected model is the newest registry entry.
                             (datetime.fromisoformat(rl_meta["created_at"].replace("Z", "+00:00")) + timedelta(seconds=1))
                             .isoformat(timespec="seconds").replace("+00:00", "Z"))

    explanation = None
    if chosen["kind"] == "linear":
        train_x = data["train"][0]
        explanation = {"model_id": selected_meta["id"], "features": list(columns),
                       "labels": [FEATURE_LABELS[c] for c in columns], "coefficients": exported["coefficients"],
                       "intercept": exported["intercept"], "baseline": train_x.mean(axis=0).tolist(),
                       "baseline_prediction": float(est.predict(train_x.mean(axis=0, keepdims=True))[0])}

    controllers = [{"key": m, "name": MODE_NAMES[m], "type": "conventional",
                    "closed_loop": outcome(baselines[m]["frozen_rows"]), "confirmation": baselines[m]["confirm"]}
                   for m in ("timer", "fixed", "adaptive")]
    controllers.append({"key": "ml_original", "name": "Original ML (linear, 5 features)", "type": "ml",
                        "model_id": original_meta["id"], "closed_loop": outcome(orig_rows),
                        "confirmation": outcome(run_controller("ml", confirm_map, timer, original))})
    controllers.append({"key": "ml_physics", "name": selected_meta["selected_name"], "type": "ml",
                        "model_id": selected_meta["id"], "closed_loop": chosen["closed_loop"],
                        "confirmation": chosen["confirmation"]})
    controllers.append({"key": "rl", "name": "RL agent (Q-learning)", "type": "rl", "model_id": rl_meta["id"],
                        "closed_loop": rl_info["closed_loop"], "confirmation": rl_info["confirmation"]})

    report = {
        "origin": "simulation", "notice": NOTICE, "generated_at": utc(), "config": cfg, "config_hash": digest(cfg),
        "training_config_hash": digest(training),
        "dataset": {"labels": len(rows), "matched_published_rows": matched,
                    "splits": {k: len(v) for k, v in splits.items()},
                    "sha256": sha256((output / "physics_features.csv.gz").read_bytes()).hexdigest()},
        "study": {"frozen_id": frozen["id"], "attempts_rechecked": checked,
                  "confirmation_seed": cfg["confirmation_seed"],
                  "note": ("Study = the 60 seeds per controller of the frozen experiment. Confirmation = 60 new seeds "
                           "drawn after the models were trained.")},
        "leaderboard": board, "selected": {"key": chosen["key"], "model_id": selected_meta["id"],
                                          "rule": selected_meta["selection_rule"]},
        "controllers": controllers, "explanation": explanation, "rl": {**rl_info, "model_id": rl_meta["id"]},
        "anomaly": anomaly_report,
        "costs": {"bottles": 100000, "default_price_per_kg": 2.0, "default_reject_cost": 0.35, "currency": "USD",
                  "note": "Assumed prices; edit them in the dashboard."},
        "provenance": {k: v for k, v in provenance().items() if k != "source_revision"},
        "wall_runtime_s": perf_counter() - started, "peak_mib": peak_mib(),
    }
    write_json(output / "report.json", report)
    log(f"Wrote {output / 'report.json'}")


def parameter_count(model):
    kind = model["kind"]
    if kind == "mean":
        return 1
    if kind == "linear":
        return len(model["coefficients"]) + 1
    if kind in ("forest", "gbm"):
        return sum(len(t) for t in model["trees"])
    return sum(len(w) * len(b) + len(b) for w, b in model["layers"])
