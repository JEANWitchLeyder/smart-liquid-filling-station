import {test} from 'node:test';
import assert from 'node:assert/strict';
import {leaders, residual} from '../src/metrics.js';

test('ties and missing metrics, lower absolute bias and higher success rate', () => {
  const rows = [
    {mode: 'timer', bias_g: -1, rate: 0.8},
    {mode: 'fixed', bias_g: -4, rate: null},
    {mode: 'ml', bias_g: 1, rate: 0.6},
  ];
  assert.deepEqual([...leaders(rows, 'bias_g', 1)], ['timer', 'ml']);
  assert.deepEqual([...leaders(rows, 'rate', -1)], ['timer']);
  assert.equal(leaders(rows, 'missing', 1).size, 0);
});
test('residual uses the sensor at stop and settlement, including missing predictions', () => {
  const fill = {settled_sensor_g: 80, stop: 76, prediction: 3.5, reference_net_g: 83};
  assert.deepEqual(residual(fill), {actual: 4, error: -0.5});
  assert.deepEqual(residual({...fill, prediction: null}), {actual: 4, error: null});
  assert.deepEqual(residual({...fill, stop: null}), {});
});
