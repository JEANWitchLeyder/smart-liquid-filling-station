"""Shared simulation settings and safe local configuration."""
import hashlib
import json
import math
import os
from dataclasses import asdict, dataclass, replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODES = ("timer", "fixed", "adaptive", "ml")
SCENARIOS = {
    "nominal": "Nominal",
    "flow_shift": "Flow shift after two fills",
    "delayed_noisy": "Delayed and noisy (outside training range)",
    "fault_demo": "Fault demonstration",
}


def load_json(path):
    return json.loads(Path(path).read_text())


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def derive(*parts):
    return int(digest(parts)[:15], 16)


def env(key, default=None):
    if key in os.environ:
        return os.environ[key]
    path = ROOT / ".env"
    if path.is_file():
        for line in path.read_text().splitlines():
            name, _, value = line.partition("=")
            if name == key:
                return value
    if default is None:
        raise ValueError(f"Missing {key}. Run scripts/setup-local.sh.")
    return default


def numeric(value, low, high):
    return type(value) in (int, float) and low <= value <= high and math.isfinite(value)


@dataclass(frozen=True)
class PlantConfig:
    dt_s: float = 0.01
    nominal_g_s: float = 12.0
    flow_factor: float = 1.0
    tau_s: float = 0.12
    actuator_delay_s: float = 0.08
    sensor_delay_s: float = 0.10
    noise_g: float = 0.15
    sensor_bias_g: float = 0.0
    filter_samples: int = 3

    def __post_init__(self):
        if not any(math.isclose(self.dt_s, step) for step in (0.01, 0.005)):
            raise ValueError("Physics step must be 0.01 or 0.005 s")
        for name, bounds in {
            "tau_s": (self.dt_s, 1.0), "nominal_g_s": (1, 50),
            "flow_factor": (0, 2), "actuator_delay_s": (0, 1),
            "sensor_delay_s": (0, 1), "noise_g": (0, 2), "sensor_bias_g": (-5, 5),
        }.items():
            if not numeric(getattr(self, name), *bounds):
                raise ValueError(f"Invalid {name}")
        if type(self.filter_samples) is not int or not 1 <= self.filter_samples <= 5:
            raise ValueError("Invalid filter length")


def scenario_config(name, ordinal, dt_s=0.01):
    base = PlantConfig(dt_s=dt_s)
    if name == "flow_shift" and ordinal >= 3:
        return replace(base, flow_factor=0.8)
    if name == "pump_delay":
        return replace(base, actuator_delay_s=0.18)
    if name == "sensor_noise":
        return replace(base, noise_g=0.30)
    if name == "delayed_noisy":
        return replace(base, actuator_delay_s=0.18, sensor_delay_s=0.18, noise_g=0.30)
    if name not in SCENARIOS:
        raise ValueError("Unknown scenario")
    return base


def validate_job(data, allow_unregistered=False):
    target = data.get("target_g")
    size = data.get("batch_size")
    mode = data.get("controller")
    scenario = data.get("scenario_id")
    seed = data.get("seed")
    model_id = data.get("model_id")
    if not numeric(target, 20, 200) or abs(target - round(target, 2)) > 1e-8:
        raise ValueError("Target must be between 20 and 200 g")
    if type(size) is not int or not 1 <= size <= 100:
        raise ValueError("Batch size must be an integer from 1 to 100")
    if mode not in MODES or scenario not in SCENARIOS:
        raise ValueError("Unknown controller or scenario")
    if type(seed) is not int or not 0 <= seed < 2**63:
        raise ValueError("Invalid seed")
    if mode == "ml" and not allow_unregistered and (not isinstance(model_id, str) or not model_id):
        raise ValueError("A registered model is required")
    return data


def provenance():
    import platform
    import subprocess
    from importlib.metadata import version, PackageNotFoundError
    from . import __version__
    revision = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=ROOT, text=True,
                              capture_output=True, check=False)
    committed = revision.stdout.strip() if revision.returncode == 0 else ""
    hashes = hashlib.sha256()
    for directory, suffix in (("python", "*.py"), ("config", "*.json")):
        for path in sorted((ROOT / directory).rglob(suffix)):
            hashes.update(str(path.relative_to(ROOT)).encode())
            hashes.update(path.read_bytes())
    packages = {}
    for name in ("numpy", "scipy", "joblib", "scikit-learn", "threadpoolctl", "matplotlib"):
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            continue
    return {"simulator_version": __version__, "python": platform.python_version(),
            "packages": packages, "source_revision": committed or "uncommitted",
            "source_sha256": hashes.hexdigest(), "plant_defaults": asdict(PlantConfig())}
