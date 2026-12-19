"""Live anomaly detection on the scale signal, stored as data-only JSON.

Two learned parts make one score:
- a robust-covariance model (Minimum Covariance Determinant) of how flow changes and signal noise vary together in
  normal fills; its robust Mahalanobis distance is divided by the alert distance learned on validation fills;
- the normal operating range of absolute flow learned from the same fills; a flow outside it scores above 1.
The score is the larger of the two, so 1.0 is the alert level. The monitor reads only the causal (time, filtered
mass) history that the controller also sees and never changes a pump decision: it raises an alert for the operator
while the rule-based faults stay in charge.
"""
from hashlib import sha256
import json
import math
from pathlib import Path

from .controllers import line_fit

FEATURES = ("flow_g_s", "flow_vs_reference", "noise_0_5s_g", "flow_ratio_to_2s")
KINDS = {
    "flow_low": "Flow drop (possible clog or air in line)",
    "flow_high": "Flow surge",
    "noise": "Erratic scale signal (vibration or sensor noise)",
}


class Extractor:
    """Per-bottle features. The reference flow is the highest 2 s line-fit flow seen so far in this bottle."""

    def __init__(self):
        self.reference = None

    def update(self, history):
        if len(history) < 41 or history[-1][0] < 1.0:
            return None
        long_slope, _ = line_fit(history[-41:])
        self.reference = max(self.reference or 1.0, long_slope)
        short = history[-11:]
        slope, intercept = line_fit(short)
        noise = math.sqrt(sum((y - (intercept + slope * t)) ** 2 for t, y in short) / len(short))
        values = (slope, slope / self.reference, noise, slope / max(long_slope, 1.0))
        return values if all(map(math.isfinite, values)) else None


class Detector:
    """Score = max(robust Mahalanobis distance of the dynamics / alert distance, flow-range excess)."""

    def __init__(self, model):
        if model.get("kind") != "robust_covariance" or tuple(model["features"]) != FEATURES:
            raise ValueError("Unknown anomaly model")
        self.model = model

    def distance(self, row):
        """sqrt(MinCovDet.mahalanobis) over the dynamics features (all but absolute flow)."""
        d = [float(x) - m for x, m in zip(row[1:], self.model["location"])]
        squared = sum(d[i] * p * d[j] for i, line in enumerate(self.model["precision"]) for j, p in enumerate(line))
        return math.sqrt(max(squared, 0.0))

    def flow_score(self, row):
        low, high = self.model["flow_range"]
        flow = float(row[0])
        return max(low / flow if flow > 0 else math.inf, flow / high) if flow > 0 else 10.0

    def score(self, row):
        return max(self.distance(row) / self.model["alert_distance"], min(self.flow_score(row), 10.0))

    def kind(self, row, history=()):
        """Name the likely cause (rule chosen on validation fills). Erratic readings change direction on most samples, so their median second
        difference is large; a flow drop bends the trace once and leaves that median small."""
        absolute, flow, noise, ratio = row
        low, high = self.model["flow_range"]
        recent = [y for _, y in history[-11:]]
        bends = sorted(abs(a - 2 * b + c) for a, b, c in zip(recent, recent[1:], recent[2:]))
        if bends and bends[len(bends) // 2] > 4 * self.model["location"][1]:
            return "noise"
        if flow < 0.8 or absolute < low:
            return "flow_low"
        if absolute > high:
            return "flow_high"
        return "noise"


def load(path):
    path = Path(path)
    data = path.read_bytes()
    meta = json.loads((path.parent / "anomaly.meta.json").read_text())
    if meta["sha256"] != sha256(data).hexdigest():
        raise ValueError("Anomaly model digest differs from its metadata")
    return Detector(json.loads(data)), meta


class Monitor:
    """Scores every scale sample while filling and keeps a debounced alert for the operator."""

    def __init__(self, detector, threshold, consecutive=2):
        self.detector, self.threshold, self.consecutive = detector, threshold, consecutive
        self.score = None
        self.streak = 0
        self.alert = False
        self.kind = None
        self.first_alert_s = None
        self.max_score = None
        self.alerts = 0
        self.features = Extractor()

    def update(self, elapsed, history):
        row = self.features.update(history)
        if row is None:
            return
        self.score = self.detector.score(row)
        self.max_score = self.score if self.max_score is None else max(self.max_score, self.score)
        self.streak = self.streak + 1 if self.score >= self.threshold else 0
        active = self.streak >= self.consecutive
        if active and not self.alert:
            self.alerts += 1
            self.kind = self.detector.kind(row, history)
            if self.first_alert_s is None:
                self.first_alert_s = elapsed
        self.alert = active

    def telemetry(self):
        return {"score": self.score, "threshold": self.threshold, "alert": self.alert,
                "kind": self.kind if self.alert else None, "label": KINDS.get(self.kind) if self.alert else None}

    def summary(self):
        return {"first_alert_s": self.first_alert_s, "max_score": self.max_score, "alerts": self.alerts,
                "kind": self.kind, "threshold": self.threshold}
