import assert from 'node:assert/strict';
import {test} from 'node:test';
import {appendFrames, flowSample, GEOMETRY, liquidHeight, UNIT_CM} from '../src/comparison/data.js';

test('cylindrical bottle uses the same geometry conversion for mass and target', () => {
  const area = Math.PI * GEOMETRY.inner_radius_cm ** 2;
  assert.equal(liquidHeight(area * 3), 3 * UNIT_CM);
  assert.equal(liquidHeight(-1), 0);
  assert.equal(liquidHeight(1000), 13 * UNIT_CM);
  const sample = flowSample({stage: 'POSITIONING', stage_elapsed_s: .25,
    visualization: {true_liquid_g: area * 3, simulated_flow_g_s: 0}});
  assert.equal(sample.level, 3 * UNIT_CM);
  assert.equal(sample.position, -.825);
});

test('telemetry merges duplicate frames and bounds history by trial', () => {
  const frames = Array.from({length: 680}, (_, tick) => ({tick, trial: 1, trial_id: 'old'}));
  const prior = appendFrames([], frames);
  assert.equal(prior.length, 601);
  assert.equal(appendFrames(prior, frames.slice(-3)).length, 601);
  const next = appendFrames(prior, [{tick: 700, trial: 2, trial_id: 'new'}]);
  assert.equal(next.length, 1);
  assert.equal(appendFrames(next, frames), next);
});
