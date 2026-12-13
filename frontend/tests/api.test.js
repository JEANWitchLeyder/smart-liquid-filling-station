import {test} from 'node:test';
import assert from 'node:assert/strict';
import {appendPoint, connectivity, time} from '../src/api.js';

test('chart history is bounded and starts over for new fills', () => {
  let history = [];
  for (let i = 0; i <= 1000; i++) history = appendPoint(history, [i / 10, i, 'FILLING', true, 'first']);
  assert.equal(history.length, 601);
  assert.equal(history[0][0], 40);
  assert.equal(appendPoint(history, [1, 5, 'FILLING', true, 'first']), history);
  assert.equal(appendPoint(history, [0, null, 'POSITIONING', false, 'second']).length, 1);
});

test('three-second staleness and Taipei display', () => {
  const last_seen_at = '2026-12-10T11:00:00Z';
  const last = Date.parse(last_seen_at);
  assert.equal(connectivity({online: 1, last_seen_at}, last + 3000), 'Connected');
  assert.equal(connectivity({online: 1, last_seen_at}, last + 3001), 'Stale');
  assert.match(time(last_seen_at), /19:00:00/);
});
