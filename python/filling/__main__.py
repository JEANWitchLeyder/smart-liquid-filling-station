"""Local simulation, services and scientific workflows."""
import argparse
import csv
from pathlib import Path

from .config import derive, load_json, scenario_config, validate_job
from .controllers import controller_for
from .simulation import calibrate, run_fill


def simulate(args):
    cfg = validate_job(load_json(args.config), allow_unregistered=True)
    dt = cfg.get("dt_s", 0.01)
    target = cfg["target_g"]
    controller = controller_for(cfg["controller"], target, calibrate(dt)["coefficient_g_s"])
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    for i in range(1, cfg["batch_size"] + 1):
        trial = run_fill(scenario_config(cfg["scenario_id"], i, dt),
                         derive("demo", cfg["seed"], i), target, cfg.get("tolerance_g", 1), controller)
        rows.append({"ordinal": i, "controller": cfg["controller"], **trial.result})
    with (output / "attempts.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)
    print(f"SIMULATION — synthetic data. Wrote {len(rows)} attempts to {output}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, flags in {
        "simulate": ("config", "output"), "station": ("config",), "gateway": ("config",),
        "dataset": ("config", "output"), "train": ("dataset", "output"),
        "evaluate": ("manifest", "model", "output"), "import-results": ("input",),
        "register-model": ("model",), "ai-lab": ("config", "output"),
    }.items():
        sub = commands.add_parser(name)
        for flag in flags:
            sub.add_argument("--" + flag, required=True)
    args = parser.parse_args()
    if args.command == "simulate":
        simulate(args)
    elif args.command in ("station", "gateway"):
        from importlib import import_module
        import_module(f".{args.command}", __package__).run(load_json(args.config))
    elif args.command == "ai-lab":
        from . import ailab
        ailab.run(args)
    elif args.command in ("dataset", "train"):
        from . import ml
        getattr(ml, args.command)(args)
    else:
        from . import experiments
        getattr(experiments, args.command.replace("-", "_"))(args)


if __name__ == "__main__":
    main()
