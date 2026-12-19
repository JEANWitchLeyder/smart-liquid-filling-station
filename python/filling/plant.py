"""Private physical state, deterministic disturbances and the delayed scale."""
from collections import deque
from random import Random
from statistics import mean
from typing import Protocol

from .config import derive


class ScaleActuator(Protocol):
    """Station-side actuator and scale boundary for a future hardware adapter.

    The blocked-flow flag belongs to simulated fault injection. A physical
    implementation also needs its own timing, calibration and safety handling.
    """

    def step(self, pump_on: bool, flow_blocked: bool = False, flow_scale: float = 1.0) -> None:
        ...

    def sample(self) -> float:
        ...


class Plant:
    def __init__(self, config, seed):
        self.config = config
        self.mass_g = 0.0
        self.flow_g_s = 0.0
        self.tare_g = Random(derive(seed, "tare")).gauss(15, 0.50)
        self.drive = deque([False] * round(config.actuator_delay_s / config.dt_s))
        self.gross_history = deque([self.tare_g] * round(config.sensor_delay_s / config.dt_s))
        self.delayed_gross = self.tare_g
        noise_rng = Random(derive(seed, "sensor"))
        self.noise = iter([noise_rng.gauss(0, config.noise_g) for _ in range(800)])
        reference_rng = Random(derive(seed, "reference"))
        self.reference_empty_offset = reference_rng.gauss(0, 0.05)
        self.reference_gross_offset = reference_rng.gauss(0, 0.05)

    def step(self, pump_on, flow_blocked=False, flow_scale=1.0):
        cfg = self.config
        self.drive.append(pump_on)
        delayed_command = self.drive.popleft()
        requested = cfg.nominal_g_s * cfg.flow_factor * (delayed_command and not flow_blocked)
        if flow_scale != 1.0:
            # Simulated partial blockage, used only by fault injection.
            requested *= flow_scale
        self.flow_g_s = max(0.0, self.flow_g_s + (requested - self.flow_g_s) * cfg.dt_s / cfg.tau_s)
        self.mass_g += self.flow_g_s * cfg.dt_s
        self.gross_history.append(self.tare_g + self.mass_g)
        self.delayed_gross = self.gross_history.popleft()

    def sample(self):
        return self.delayed_gross + self.config.sensor_bias_g + next(self.noise)

    def reference_net(self):
        gross = self.tare_g + self.mass_g + self.reference_gross_offset
        empty = self.tare_g + self.reference_empty_offset
        return gross - empty


class Scale:
    def __init__(self, samples):
        self.empty = []
        self.filtered = deque(maxlen=samples)
        self.tare = None

    def tare_sample(self, gross_g):
        self.empty.append(gross_g)
        if len(self.empty) == 20:
            self.tare = mean(self.empty)
            self.filtered.extend(self.empty[-self.filtered.maxlen:])

    def net(self, gross_g):
        self.filtered.append(gross_g)
        return mean(self.filtered) - self.tare
