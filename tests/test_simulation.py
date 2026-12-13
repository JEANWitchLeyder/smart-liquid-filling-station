from dataclasses import replace

import pytest

from filling.config import PlantConfig
from filling.controllers import Adaptive, Fixed, Learned, Observation, Timer, features
from filling.plant import Plant, Scale
from filling.simulation import Fill, calibrate, run_fill


def test_monotonic_and_analytical():
    from math import exp

    config = PlantConfig(noise_g=0, actuator_delay_s=0, sensor_delay_s=0)
    for dt in (0.01, 0.005):
        plant = Plant(replace(config, dt_s=dt), 3)
        previous = 0
        for _ in range(round(2 / dt)):
            plant.step(True)
            assert plant.mass_g > previous and plant.flow_g_s >= 0
            previous = plant.mass_g
        exact_mass = 12 * (2 - config.tau_s * (1 - exp(-2 / config.tau_s)))
        assert abs(plant.mass_g - exact_mass) < 0.13
    # Compare discretizations at identical commanded durations, as in calibration.
    for seed in (0, 4, 14):
        first = run_fill(PlantConfig(), seed, 80, 1, Timer(6.7)).result
        second = run_fill(PlantConfig(dt_s=0.005), seed, 80, 1, Timer(6.7)).result
        assert abs(first["true_net_g"] - second["true_net_g"]) < 0.2


def test_threshold_can_move_between_control_ticks_when_dt_changes():
    first = run_fill(PlantConfig(), 14, 80, 1, Fixed()).result
    second = run_fill(PlantConfig(dt_s=0.005), 14, 80, 1, Fixed()).result
    assert second["fill_duration_s"] - first["fill_duration_s"] == pytest.approx(0.05)
    assert second["true_net_g"] - first["true_net_g"] == pytest.approx(0.6, abs=0.001)


def test_reproducibility_and_independent_reference():
    a, b = [run_fill(PlantConfig(), 9, 80, 1, Fixed()) for _ in range(2)]
    c = run_fill(PlantConfig(), 10, 80, 1, Fixed())
    assert a.result == b.result and a.trace == b.trace
    assert a.trace != c.trace
    noisy = Plant(PlantConfig(), 9)
    noiseless = Plant(PlantConfig(noise_g=0), 9)
    assert noisy.sample() != noiseless.sample()
    assert noisy.reference_net() == noiseless.reference_net()
    assert noisy.reference_net() != noisy.mass_g


@pytest.mark.parametrize("empty", [11.1, 19.3])
def test_scale_tare(empty):
    scale = Scale(3)
    for _ in range(20):
        scale.tare_sample(empty)
    assert scale.net(empty - 0.3) == pytest.approx(-0.1)


def test_controllers_and_calibration():
    coeff = calibrate()["coefficient_g_s"]
    assert coeff == pytest.approx(12, abs=0.15)
    timer = Timer(80 / coeff)
    assert not timer.decide(Observation(90, 80, 80 / coeff - 0.05, ())).stop
    assert timer.decide(Observation(0, 80, 80 / coeff, ())).stop
    assert Fixed().decide(Observation(80, 80, 0, ())).stop
    assert not Fixed().decide(Observation(79.99, 80, 0, ())).stop
    adaptive = Adaptive()
    adaptive.completed(82, 80)
    assert adaptive.cutoff == 79
    adaptive.completed(180, 80)
    assert adaptive.cutoff == 72 and adaptive.clamp_hits == 1


@pytest.mark.parametrize("injection,reason", [
    ("no_flow", "NO_FLOW"), ("sensor_timeout", "SENSOR_TIMEOUT"), ("settle_timeout", "SETTLE_TIMEOUT"),
])
def test_fault_leaves_adaptation_and_records_distinct_fault(injection, reason):
    adaptive = Adaptive()
    fill = Fill(PlantConfig(noise_g=0), 13, 80, 1, adaptive)
    fill.inject(injection, 20)
    while fill.result is None:
        fill.advance()
    assert fill.result["fault_code"] == reason
    assert fill.result["reference_net_g"] is None
    assert adaptive.cutoff is None
    assert not fill.pump_on


def test_observation_is_causal_and_model_is_bounded():
    rows = tuple((i / 20, 2 * i / 20) for i in range(11))
    obs = Observation(1, 80, 0.5, rows)
    assert set(vars(obs)) == {"measured_net_g", "target_g", "elapsed_fill_s", "history"}
    assert features(obs)[1] == pytest.approx(2)

    class Predictor:
        def __init__(self, output):
            self.output = output

        def predict(self, matrix):
            assert matrix == [features(obs)]
            return [self.output]

    assert Learned(None).decide(obs).fallback == "missing_model"
    assert Learned(Predictor(1)).decide(Observation(0, 80, 0, ())).fallback
    assert Learned(Predictor(float("nan"))).decide(obs).fallback == "inference_failure"
    assert Learned(Predictor(10)).decide(obs).clipped
    assert Learned(Predictor(10)).decide(obs).prediction_g == 8
