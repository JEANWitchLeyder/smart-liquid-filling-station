"""Controllers accept only causal scale observations."""
from dataclasses import dataclass
import math
from statistics import mean, pstdev
from typing import Optional, Tuple

FEATURES = ("measured_net_g", "measured_slope_g_s", "trailing_std_g", "elapsed_fill_s", "target_g")
# Physics-informed set: a 2 s line fit of the filtered scale estimates the flow and the mass that is
# already delivered or still in flight (the negative intercept of the line equals flow x total dead time).
PHYSICS_FEATURES = FEATURES + ("slope_2s_g_s", "inflight_g")
FEATURE_SETS = {FEATURES: "v1", PHYSICS_FEATURES: "v2"}


@dataclass(frozen=True)
class Observation:
    measured_net_g: float
    target_g: float
    elapsed_fill_s: float
    history: Tuple[Tuple[float, float], ...]


@dataclass(frozen=True)
class Decision:
    stop: bool
    cutoff_g: Optional[float] = None
    prediction_g: Optional[float] = None
    fallback: Optional[str] = None
    clipped: bool = False


def window_slope(points):
    if len(points) < 2:
        return 0.0
    tx, yx = zip(*points)
    tm, ym = mean(tx), mean(yx)
    divisor = sum((t - tm) ** 2 for t in tx)
    if not divisor:
        return 0.0
    return sum((t - tm) * (y - ym) for t, y in points) / divisor


def features(obs):
    window = tuple(point for point in obs.history if point[0] >= obs.elapsed_fill_s - 0.50000001)
    if len(window) < 11 or window[-1][0] - window[0][0] < 0.499999:
        return None
    values = (obs.measured_net_g, window_slope(window), pstdev(y for _, y in window),
              obs.elapsed_fill_s, obs.target_g)
    return values if all(map(math.isfinite, values)) else None


def line_fit(points):
    """Least-squares slope and intercept of (time, mass) points."""
    tx, yx = zip(*points)
    tm, ym = mean(tx), mean(yx)
    divisor = sum((t - tm) ** 2 for t in tx)
    slope = sum((t - tm) * (y - ym) for t, y in points) / divisor if divisor else 0.0
    return slope, ym - slope * tm


def physics_features(obs):
    base = features(obs)
    window = obs.history[-41:]
    if base is None or len(window) < 41 or window[-1][0] - window[0][0] < 1.999:
        return None
    slope, intercept = line_fit(window)
    values = base + (slope, -intercept)
    return values if all(map(math.isfinite, values)) else None


EXTRACTORS = {FEATURES: features, PHYSICS_FEATURES: physics_features}


class Fixed:
    def __init__(self, cutoff=None):
        self.cutoff = cutoff

    def decide(self, obs):
        cutoff = obs.target_g if self.cutoff is None else self.cutoff
        return Decision(obs.measured_net_g >= cutoff, cutoff)

    def completed(self, settled_g, target_g):
        pass


class Timer(Fixed):
    def __init__(self, duration):
        super().__init__()
        self.duration = duration

    def decide(self, obs):
        return Decision(obs.elapsed_fill_s + 1e-9 >= self.duration)


class Adaptive(Fixed):
    def __init__(self, alpha=0.5):
        super().__init__()
        self.alpha = alpha
        self.clamp_hits = 0

    def completed(self, settled_g, target_g):
        previous = target_g if self.cutoff is None else self.cutoff
        updated = previous - self.alpha * (settled_g - target_g)
        self.cutoff = min(target_g + 3, max(target_g - 8, updated))
        self.clamp_hits += int(self.cutoff != updated)


class Learned(Fixed):
    def __init__(self, predictor):
        super().__init__()
        self.predictor = predictor
        self.extract = EXTRACTORS[tuple(getattr(predictor, "feature_order", FEATURES))]
        self.last_input = None

    def decide(self, obs):
        prediction_input = self.extract(obs) if self.predictor is not None else None
        self.last_input = prediction_input
        reason = "missing_model" if self.predictor is None else "insufficient_or_invalid_history"
        if prediction_input is not None:
            try:
                raw = float(self.predictor.predict([prediction_input])[0])
                if not math.isfinite(raw):
                    raise ValueError("Non-finite residual")
                bounded = min(8.0, max(0.0, raw))
                cutoff = obs.target_g - bounded
                return Decision(obs.measured_net_g >= cutoff, cutoff, bounded, clipped=raw != bounded)
            except Exception:
                reason = "inference_failure"
        fixed = super().decide(obs)
        return Decision(fixed.stop, fixed.cutoff_g, fallback=reason)


def controller_for(mode, target, timer_coefficient, predictor=None, alpha=0.5):
    if mode == "timer":
        return Timer(target / timer_coefficient)
    if mode == "fixed":
        return Fixed()
    if mode == "adaptive":
        return Adaptive(alpha)
    if mode == "ml":
        return Learned(predictor)
    raise ValueError("Unknown controller")
