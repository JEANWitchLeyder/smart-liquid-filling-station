from argparse import Namespace
import csv
import gzip
import json
from pathlib import Path

import pytest

from filling.config import PlantConfig, canonical
from filling.controllers import FEATURES, Fixed, Learned, features
from filling.experiments import frozen_plan, metrics, quantile
from filling.ml import JsonPredictor, batch_split, dataset, load_model
from filling.simulation import run_fill


def test_dataset_parts_are_disjoint_and_input_matches_inference(tmp_path, monkeypatch):
    from filling import ml

    default = json.loads(Path("config/training.json").read_text())
    groups = batch_split(default)
    assert [len(group) for group in groups.values()] == [84, 18, 18]
    assert len(set().union(*map(set, groups.values()))) == 120
    cfg = {**default, "batches": 3, "fills_per_batch": 2, "train_batches": 1, "validation_batches": 1}
    config_path = tmp_path / "training.json"
    config_path.write_text(canonical(cfg))
    seen = []

    def record(*args):
        fill = run_fill(*args)
        if fill.result["status"] == "completed":
            seen.append(fill.stop_observation)
        return fill

    monkeypatch.setattr(ml, "run_fill", record)
    dataset(Namespace(config=config_path, output=tmp_path / "data"))
    with gzip.open(tmp_path / "data/features.csv.gz", "rt") as stream:
        samples = list(csv.DictReader(stream))
    assert len(samples) == len(seen) > 0
    for row, obs in zip(samples, seen):
        assert not {"residual_g", "true_net_g", "reference_net_g", "scenario"} & set(row)
        vector = tuple(float(row[field]) for field in FEATURES)
        assert vector == features(obs)

        class Capture:
            def predict(self, inputs):
                assert inputs == [vector]
                return [0.0]

        Learned(Capture()).decide(obs)


def test_selected_artifact_integrity_and_primary_schedule(tmp_path):
    folder = Path("artifacts/models/selected")
    if not folder.exists():
        pytest.skip("Run the model training command to verify the delivered artifact")
    model, metadata = load_model(folder)
    assert len(model.predict([[75, 12, 2, 6, 80]])) == 1
    (tmp_path / "metadata.json").write_bytes((folder / "metadata.json").read_bytes())
    (tmp_path / "model.json").write_bytes((folder / "model.json").read_bytes() + b" ")
    with pytest.raises(ValueError, match="identity"):
        load_model(tmp_path)
    plan = frozen_plan(json.loads(Path("config/evaluation.json").read_text()), metadata)
    assert len(plan["trial_seeds"]) == 60 and len(plan["execution_order"]) == 48
    assert len({row["seed"] for row in plan["trial_seeds"]}) == 60
    assert plan["scheduled_attempts"] == 240


def test_denominators_and_percentile():
    rows = [
        {"status": "completed", "error_g": -0.5, "within_tolerance": True, "cycle_duration_s": 8, "fill_duration_s": 5},
        {"status": "completed", "error_g": 1.5, "within_tolerance": False, "cycle_duration_s": 10, "fill_duration_s": 7},
        {"status": "fault", "cycle_duration_s": 2}, {"status": "not_started", "cycle_duration_s": None},
    ]
    result = metrics(rows)
    assert result["mae_g"] == 1
    assert result["within_completed_rate"] == 0.5
    assert result["successful_attempt_rate"] == 0.25
    assert result["fault_rate"] == 0.25
    assert result["p95_cycle_s"] == pytest.approx(9.9)
    assert quantile([], 0.95) is None
