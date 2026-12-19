"""The same bottle state machine drives headless experiments and live filling."""
from collections import deque
from dataclasses import asdict
from random import Random
from statistics import mean

from .config import PlantConfig, derive
from .controllers import Observation, Timer, features, window_slope
from .plant import Plant, Scale, ScaleActuator


class Fill:
    def __init__(self, cfg, seed, target, tolerance, controller):
        self.cfg, self.target, self.tolerance, self.controller = cfg, target, tolerance, controller
        self._plant = Plant(cfg, seed)
        self._io: ScaleActuator = self._plant
        self._scale = Scale(cfg.filter_samples)
        self.sample_ticks = round(0.05 / cfg.dt_s)
        self.tick = self.stage_tick = 0
        self.state = "POSITIONING"
        self.pump_on = False
        self.measured = self.settled = self.stop_observation = None
        self.decision = None
        self.history = deque(maxlen=43)
        self.stability = deque(maxlen=10)
        self.trace = []
        self.fill_start = self.last_sample = self.fill_stop = None
        self.fault = None
        self.injection = None
        self.injection_until = 0
        self.result = None
        # Optional live anomaly monitor (anomaly.Monitor). It only observes; experiments leave it unset.
        self.monitor = None
        self._burst = Random(derive(seed, "noise-burst"))

    @property
    def time(self):
        return self.tick * self.cfg.dt_s

    @property
    def elapsed(self):
        return (self.tick - self.stage_tick) * self.cfg.dt_s

    def transition(self, state):
        self.state, self.stage_tick = state, self.tick

    def inject(self, fault, duration):
        self.injection, self.injection_until = fault, self.time + duration

    def abort(self, code="ABORTED"):
        if self.result is None:
            self._finish("interrupted" if code == "WORKER_INTERRUPTED" else "aborted", code)

    def _finish(self, outcome, fault=None):
        self.pump_on = False
        self.fault = fault
        if self.fill_start is not None and self.fill_stop is None:
            self.fill_stop = self.tick
        valid = outcome == "completed"
        reference = self._plant.reference_net() if valid else None
        error = reference - self.target if valid else None
        self.result = {
            "origin": "simulation", "status": outcome, "target_g": self.target,
            "tolerance_g": self.tolerance, "cutoff_g": self.decision.cutoff_g if self.decision else None,
            "settled_sensor_g": self.settled if valid else None, "reference_net_g": reference,
            "true_net_g": self._plant.mass_g if valid else None, "error_g": error,
            "within_tolerance": abs(error) <= self.tolerance if valid else None,
            "fill_duration_s": ((self.fill_stop - self.fill_start) * self.cfg.dt_s
                                if self.fill_start is not None else None),
            "cycle_duration_s": self.time, "fault_code": fault,
            "model_fallback": self.decision.fallback if self.decision else None,
            "prediction_g": self.decision.prediction_g if self.decision else None,
            "prediction_clipped": self.decision.clipped if self.decision else False,
            "stop_time_s": self.fill_stop * self.cfg.dt_s if self.fill_stop is not None else None,
            "stop_measured_g": self.stop_observation.measured_net_g if self.stop_observation else None,
            "adaptive_clamp_hits": getattr(self.controller, "clamp_hits", 0),
        }
        if self.monitor is not None:
            self.result["anomaly"] = self.monitor.summary()
        self.transition({"completed": "COMPLETE", "fault": "FAULT"}.get(outcome, "ABORTED"))

    def telemetry(self):
        recent = tuple(point for point in self.history if not self.history or
                       point[0] >= self.history[-1][0] - 0.5)
        return {
            "state": self.state, "measured_net_g": self.measured,
            "target_g": self.target, "pump_on": self.pump_on,
            "flow_estimate_g_s": window_slope(recent) if self.state == "FILLING" else None,
            "cutoff_g": self.decision.cutoff_g if self.decision else None,
            "prediction_g": self.decision.prediction_g if self.decision else None,
            "model_fallback": self.decision.fallback if self.decision else None,
            **({"anomaly": self.monitor.telemetry()} if self.monitor is not None else {}),
            **({"model_input": list(self.controller.last_input)}
               if getattr(self.controller, "last_input", None) is not None else {}),
        }

    def visualization(self):
        """Read-only schematic state. Controllers receive Observation exclusively."""
        stage = self.state
        if stage == "SETTLING" and self._plant.flow_g_s > 0.05:
            stage = "RESIDUAL_FLOW"
        return {
            "stage": stage,
            "stage_elapsed_s": self.elapsed,
            "true_liquid_g": self._plant.mass_g,
            "simulated_flow_g_s": self._plant.flow_g_s,
        }

    def advance(self):
        if self.result is not None:
            return
        self.tick += 1
        injected = self.injection if self.time <= self.injection_until else None
        if injected == "partial_clog":
            self._io.step(self.pump_on, False, flow_scale=0.45)
        else:
            self._io.step(self.pump_on, injected == "no_flow")
        if self.state == "POSITIONING" and self.elapsed >= 0.5:
            self.transition("TARING")
        elif self.state == "TARING" and self.tick % self.sample_ticks == 0:
            self._scale.tare_sample(self._io.sample())
            if self._scale.tare is not None:
                self.transition("FILLING")
                self.fill_start = self.last_sample = self.tick
                self.measured = 0.0
                self.history.append((0.0, 0.0))
                self.pump_on = True
        elif self.state in ("FILLING", "SETTLING"):
            self._observe(injected)
        elif self.state == "RECORDING":
            self.transition("REMOVING")
        elif self.state == "REMOVING" and self.elapsed >= 0.5:
            self.controller.completed(self.settled, self.target)
            self._finish("completed")
        if self.tick % (2 * self.sample_ticks) == 0:
            self.trace.append([self.time, self.measured, self.state, self.pump_on])

    def _observe(self, injected):
        if self.tick % self.sample_ticks == 0:
            gross = self._io.sample()
            if injected == "noise_burst":
                gross += self._burst.gauss(0, 1.5)
            if injected != "sensor_timeout":
                self.last_sample = self.tick
                self.measured = self._scale.net(gross)
                if self.measured > self.target + 10:
                    self._finish("fault", "OVERFILL_LIMIT")
                    return
                if self.state == "FILLING":
                    self._control()
                else:
                    unstable = 0.65 * (-1 if self.tick // self.sample_ticks % 2 else 1)
                    self.stability.append(self.measured + (unstable if injected == "settle_timeout" else 0))
                    if (self.elapsed >= 1 and len(self.stability) == 10 and
                            max(self.stability) - min(self.stability) <= 0.6):
                        self.settled = mean(self.stability)
                        self.transition("RECORDING")
        if self.result is not None:
            return
        if (self.tick - self.last_sample) * self.cfg.dt_s > 0.5:
            self._finish("fault", "SENSOR_TIMEOUT")
        elif self.state == "FILLING" and self.elapsed >= 30:
            self._finish("fault", "FILL_TIMEOUT")
        elif self.state == "SETTLING" and self.elapsed >= 5:
            self._finish("fault", "SETTLE_TIMEOUT")

    def _control(self):
        elapsed = self.elapsed
        self.history.append((elapsed, self.measured))
        if self.monitor is not None:
            self.monitor.update(elapsed, tuple(self.history))
        if (elapsed >= 3 and len(self.history) >= 41 and
                self.measured - self.history[-41][1] < 0.2):
            self._finish("fault", "NO_FLOW")
            return
        obs = Observation(self.measured, self.target, elapsed, tuple(self.history))
        self.decision = self.controller.decide(obs)
        if self.decision.stop:
            self.stop_observation = obs
            self.pump_on = False
            self.fill_stop = self.tick
            self.transition("SETTLING")


def run_fill(config, seed, target, tolerance, controller):
    fill = Fill(config, seed, target, tolerance, controller)
    while fill.result is None:
        fill.advance()
    return fill


def calibrate(dt_s=0.01):
    """Ten independent 6 s commanded fills against the settled station scale."""
    master = 61377
    duration = 6.0
    values = []
    cfg = PlantConfig(dt_s=dt_s)
    for index in range(10):
        fill = run_fill(cfg, derive("timer-calibration", master, index), 80, 1, Timer(duration))
        if fill.result["status"] != "completed":
            raise RuntimeError("Calibration fill did not settle")
        values.append(fill.result["settled_sensor_g"])
    return {"seed": master, "config": asdict(cfg), "commanded_s": duration,
            "settled_sensor_g": values, "coefficient_g_s": mean(values) / duration}
