from pathlib import Path
from uuid import uuid4

import pytest

from filling.comparison import Pair, Pacer, comparison_predictor
from filling.config import load_json
from filling.controllers import FEATURES, Observation

MODELS = Path('artifacts/models/selected')
CFG = dict(target_g=80, tolerance_g=1, mode='fixed', scenario='flow_shift', batch_size=3, seed=623, speed=1)


class Capture:
    def __init__(self, predictor):
        self.predictor = predictor
        self.rows = []

    def predict(self, rows):
        self.rows.extend(rows)
        return self.predictor.predict(rows)


def trained():
    model = load_json(MODELS / 'metadata.json')
    predictor, metadata = comparison_predictor(model['id'], model['sha256'])
    assert predictor is not None
    return predictor, metadata


def finish(pair, increment=.04):
    pacer = Pacer()
    for _ in range(30000):
        pacer.advance(pair, increment)
        if pair.status == 'completed':
            return pair
    pytest.fail('Pair did not complete')


def mechanics(pair):
    return [(row['trial'], row['station_id'], row['paired_seed'], row['cycle_duration_s'],
             row['reference_net_g'], row['error_g'], row['within_tolerance'], trace)
            for row, trace in pair.pending]


@pytest.mark.parametrize('speed', [.5, 1, 2])
def test_speed_preserves_paired_numeric_outcomes(speed):
    predictor, name = trained()
    actual = finish(Pair(str(uuid4()), {**CFG, 'speed': speed}, predictor, name))
    expected = finish(Pair(str(uuid4()), CFG, predictor, name))
    assert mechanics(actual) == mechanics(expected)
    rows = {(row['trial'], row['station_id']): row for row, _ in actual.pending}
    assert len(rows) == 6
    for trial in range(1, 4):
        conventional, ml = [rows[trial, side] for side in ('conventional', 'ml')]
        assert conventional['paired_seed'] == ml['paired_seed']
        assert conventional['trial_id'] == ml['trial_id']
        assert conventional['id'] != ml['id']
        assert conventional['cycle_duration_s'] != ml['cycle_duration_s']
        assert ml['prediction_g'] is not None and ml['model_fallback'] is None


def test_pause_holds_clock_mass_and_reset_ends_both():
    predictor, name = trained()
    pair = Pair('one', CFG, predictor, name)
    pacer = Pacer()
    for _ in range(35):
        pacer.advance(pair, .13)
    pair.action('pause', {})
    snap = pair.snapshot()
    assert snap['frames'][-1]['stations']['ml']['visualization']['true_liquid_g'] > 0
    pair.action('speed', {'speed': .5})
    for _ in range(30):
        pacer.advance(pair, .19)
    assert pair.ticks * .01 == snap['sim_time_s']
    assert pair.snapshot()['frames'] == snap['frames']
    pair.action('resume', {})
    pacer.advance(pair, .1)
    assert pair.snapshot()['sim_time_s'] > snap['sim_time_s']
    pair.action('reset', {})
    assert pair.status == 'canceled'
    assert len(pair.pending) == 2
    for row, _ in pair.pending:
        assert row['status'] == 'aborted' and row['reference_net_g'] is None
    assert not any(side['pump_on'] for side in pair.frames[-1]['stations'].values())


def test_real_inference_reads_only_station_observations_and_reports_fallback():
    predictor, name = trained()
    capture = Capture(predictor)
    pair = finish(Pair('real', {**CFG, 'batch_size': 1}, capture, name))
    assert capture.rows and all(len(row) == len(FEATURES) for row in capture.rows)
    assert set(Observation.__dataclass_fields__) == {'measured_net_g', 'target_g', 'elapsed_fill_s', 'history'}
    assert 'true_liquid_g' not in pair.fills['ml'].telemetry()
    assert 'true_liquid_g' in pair.fills['ml'].visualization()
    absent, state = comparison_predictor('ml-' + '0'*24, '0'*64)
    unavailable = finish(Pair('fallback', {**CFG, 'batch_size': 1}, absent, state))
    rows = dict((row['station_id'], row) for row, _ in unavailable.pending)
    assert unavailable.model['status'] == 'unavailable'
    assert rows['ml']['model_fallback'] == 'missing_model'
    assert rows['ml']['reference_net_g'] == rows['conventional']['reference_net_g']

    class Broken:
        def predict(self, _):
            raise ValueError('inference failed')
    broken = finish(Pair('broken', {**CFG, 'batch_size': 1}, Broken(), name))
    failed = next(row for row, _ in broken.pending if row['station_id'] == 'ml')
    assert failed['runtime_fallbacks'] == ['inference_failure']
    assert failed['model_fallback'] == 'inference_failure'


@pytest.mark.parametrize('mode,scenario', [('timer', 'nominal'), ('adaptive', 'delayed_noisy')])
def test_other_conventional_modes_use_the_shared_scenarios(mode, scenario):
    predictor, model = trained()
    pair = finish(Pair(mode, {**CFG, 'mode': mode, 'scenario': scenario, 'batch_size': 2}, predictor, model))
    conventional = [row for row, _ in pair.pending if row['station_id'] == 'conventional']
    assert len(conventional) == 2 and all(row['controller'] == mode for row in conventional)
    assert all(row['status'] == 'completed' for row in conventional)
    if mode == 'adaptive':
        assert conventional[0]['cutoff_g'] != conventional[1]['cutoff_g']
    else:
        assert conventional[0]['fill_duration_s'] == conventional[1]['fill_duration_s']


@pytest.mark.parametrize("scenario", ["pump_delay", "sensor_noise"])
def test_isolated_disturbances_use_identical_conditions(scenario):
    predictor, model = trained()
    pair = Pair(str(uuid4()), {**CFG, "scenario": scenario, "batch_size": 1}, predictor, model)
    cfg = pair.fills["ml"].cfg
    assert cfg == pair.fills["conventional"].cfg
    assert cfg.actuator_delay_s == (.18 if scenario == "pump_delay" else .08)
    assert cfg.noise_g == (.30 if scenario == "sensor_noise" else .15)
    finish(pair)
    for row, _ in pair.pending:
        frame = pair.snapshot()["frames"][-1]["stations"][row["station_id"]]
        assert frame["fill_duration_s"] == row["fill_duration_s"]
