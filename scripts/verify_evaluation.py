"""Recompute the published comparison independently from the raw CSV."""
import argparse
from collections import defaultdict
from math import fsum, isclose
from pathlib import Path

from filling.experiments import verified_run


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="artifacts/evaluation", type=Path)
    args = parser.parse_args()
    document, rows = verified_run(args.input)
    paired = defaultdict(dict)
    metrics = defaultdict(list)
    for row in rows:
        expected = float(row["target_g"])
        assert expected == 80 and float(row["tolerance_g"]) == 1
        assert row["origin"] == "simulation" and row["config_hash"] == document["config_hash"]
        assert row["evaluation_model_id"] == document["model_id"]
        errors = None
        if row["status"] == "completed":
            errors = float(row["reference_net_g"]) - expected
            assert isclose(errors, float(row["error_g"]), abs_tol=1e-9)
            assert (abs(errors) <= 1) == (row["within_tolerance"] == "True")
        trial = paired[row["scenario"], row["block"], row["ordinal"]]
        assert row["mode"] not in trial
        trial[row["mode"]] = row["seed"]
        metrics[row["scenario"], row["mode"]].append((row["status"], errors))
        metrics["all", row["mode"]].append((row["status"], errors))
    assert len(paired) == 60
    assert all(len(modes) == 4 and len(set(modes.values())) == 1 for modes in paired.values())
    for row in document["summaries"]:
        records = metrics[row["scenario"], row["mode"]]
        count = len(records)
        valid = [error for status, error in records if status == "completed" and error is not None]
        within = sum(abs(error) <= 1 for error in valid)
        assert row["scheduled"] == count
        assert row["completed"] == len(valid)
        assert row["faults"] == sum(status == "fault" for status, _ in records)
        assert row["interrupted"] == sum(status == "interrupted" for status, _ in records)
        assert row["not_started"] == sum(status == "not_started" for status, _ in records)
        assert isclose(row["successful_attempt_rate"], within / count)
        if valid:
            assert isclose(row["within_completed_rate"], within / len(valid))
            assert isclose(row["mae_g"], fsum(abs(error) for error in valid) / len(valid))
            assert isclose(row["bias_g"], fsum(valid) / len(valid))
    print(f"Verified 240 simulated records, 60 four-way paired seeds and {len(document['summaries'])} recomputed metric rows.")


if __name__ == "__main__":
    main()
