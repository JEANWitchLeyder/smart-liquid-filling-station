import assert from 'node:assert/strict';
import {mkdir, writeFile} from 'node:fs/promises';
import {chromium} from 'playwright-core';

const base = process.env.FILLING_BASE_URL || 'http://127.0.0.1:18080';
const output = new URL('../../artifacts/screenshots/dark/', import.meta.url);
await mkdir(output, {recursive: true});
const chrome = process.env.FILLING_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const browser = await chromium.launch({executablePath: chrome, headless: true,
  args: ['--disable-background-networking', '--use-angle=swiftshader', '--enable-unsafe-swiftshader']});
const screenshot = (page, file) => page.screenshot({path: new URL(file, output).pathname, fullPage: true});
const tick = ms => new Promise(resolve => setTimeout(resolve, ms));

async function get(page, route) {
  const response = await page.request.get(base + '/api' + route);
  assert(response.ok(), await response.text());
  return (await response.json()).data;
}

async function start(page) {
  const response = page.waitForResponse(res => res.url() === base + '/api/comparisons' && res.request().method() === 'POST');
  await page.getByRole('button', {name: 'Run paired comparison'}).click();
  const answer = await response;
  assert.equal(answer.status(), 202, await answer.text());
  const data = (await answer.json()).data;
  await page.getByText('Comparison started', {exact: true}).waitFor();
  assert.equal((await get(page, '/comparisons/commands/' + data.command_id)).status, 'completed');
  return data.id;
}

async function status(page, id, expected, timeout = 35000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) {
    const row = await get(page, '/comparisons/' + id);
    if (row.status === expected) return row;
    await tick(200);
  }
  assert.fail('Timed out waiting for ' + expected);
}

const errors = [];
try {
  const page = await browser.newPage({viewport: {width: 1440, height: 900}});
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(base + '/');
  await page.getByRole('heading', {name: 'LAB 01 // Production Control', exact: true}).waitFor();
  await page.getByRole('link', {name: '3D Simulation', exact: true}).click();
  await page.getByText('Comparison worker online', {exact: true}).waitFor();
  await page.locator('.comparison-canvas canvas').waitFor();
  await page.waitForFunction(() => {
    const canvas = document.querySelector('.comparison-canvas canvas');
    return canvas?.width >= 600 && canvas.height > 200 && !!canvas.getContext('webgl2');
  });
  await page.getByRole('button', {name: 'Machine learning', exact: true}).click();
  assert.equal(await page.getByRole('button', {name: 'Machine learning', exact: true}).getAttribute('aria-pressed'), 'true');
  await page.getByRole('button', {name: 'Both stations', exact: true}).click();
  await page.getByLabel('Paired trials').fill('2');
  await page.getByLabel('Speed', {exact: true}).selectOption('2');
  const id = await start(page);
  const route = '/comparisons/' + id;
  const started = await get(page, route);
  assert.equal(started.config.speed, 2);
  assert.equal(started.snapshot.speed, 2);
  await page.waitForFunction(() => {
    const text = document.querySelector('[data-testid="conventional-mass"]')?.textContent;
    return Number(text?.split(' ')[0]) > 20;
  });
  await page.getByRole('button', {name: 'Pause both'}).click();
  await page.getByText('Both stations paused', {exact: true}).waitFor();
  const paused = await status(page, id, 'paused');
  const snapshot = paused.snapshot;
  const pausedLatest = snapshot.frames.at(-1).stations;
  await page.waitForFunction(expected => document.querySelector('[data-testid="conventional-mass"]').textContent.startsWith(expected),
    pausedLatest.conventional.measured_net_g.toFixed(2));
  await screenshot(page, 'comparison-3d-desktop.png');
  await page.getByRole('button',{name:'Presentation mode'}).click();
  await page.waitForFunction(()=>document.querySelector('.expanded canvas')?.height>450);
  await page.screenshot({path:new URL('presentation.png',output).pathname});
  await page.getByRole('button',{name:'Exit presentation'}).click();
  await tick(850);
  const repeat = await get(page, route);
  assert.equal(repeat.snapshot.sim_time_s, snapshot.sim_time_s);
  assert.deepEqual(repeat.snapshot.frames, snapshot.frames);
  assert.notEqual(pausedLatest.conventional.visualization.true_liquid_g, pausedLatest.conventional.measured_net_g);
  await page.getByLabel('Speed', {exact: true}).selectOption('0.5');
  await page.getByText('Playback speed updated', {exact: true}).waitFor();
  assert.equal((await get(page, route)).snapshot.speed, .5);
  assert.equal((await get(page, route)).snapshot.sim_time_s, snapshot.sim_time_s);
  await page.getByLabel('Speed', {exact: true}).selectOption('2');
  await page.waitForFunction(async url => (await (await fetch(url)).json()).data.snapshot.speed === 2, '/api' + route);

  const detailUrl = base + '/api' + route;
  await page.route(detailUrl, route => route.abort('failed'));
  await page.getByText(/comparison worker connection is unavailable/i).waitFor();
  assert(await page.getByRole('button', {name: 'Resume both'}).isDisabled());
  await page.unroute(detailUrl);
  await page.getByRole('button', {name: 'Resume both'}).waitFor();
  await page.waitForFunction(() => [...document.querySelectorAll('button')].some(b => b.textContent === 'Resume both' && !b.disabled));
  await page.getByRole('button', {name: 'Resume both'}).click();
  await page.getByText('Both stations resumed', {exact: true}).waitFor();

  const complete = await status(page, id, 'completed');
  assert.equal(complete.bottles.length, 4);
  for (const trial of [1, 2]) {
    const rows = complete.bottles.filter(row => row.trial === trial);
    assert.equal(rows[0].paired_seed, rows[1].paired_seed);
    assert.equal(rows[0].trial_id, rows[1].trial_id);
    assert.notEqual(rows[0].cycle_duration_s, rows[1].cycle_duration_s);
  }
  for (const side of ['conventional', 'ml']) {
    const rows = complete.bottles.filter(row => row.station_id === side);
    assert.equal(complete.summary[side].completed, 2);
    assert.equal(complete.summary[side].within, rows.filter(row => Math.abs(row.reference_net_g - 80) <= 1).length);
    assert.equal(complete.summary[side].mae_g, rows.reduce((sum, row) => sum + Math.abs(row.reference_net_g - 80), 0) / 2);
    assert(rows.every(row => row.origin === 'simulation' && !Object.hasOwn(row, 'true_net_g')));
  }
  assert(complete.bottles.filter(row => row.controller === 'ml').every(row => row.model_id && row.prediction_g !== null && !row.model_fallback));
  const csv = await page.request.get(base + '/api' + route + '/export');
  assert(csv.ok());
  const csvText = await csv.text();
  assert.equal(csvText.trim().split('\n').length, 5);
  assert(csvText.includes('SIMULATION — synthetic data'));
  await page.getByRole('button', {name: 'Open Machine learning trial 2 bottle'}).click();
  await page.getByText('Evaluator details', {exact: true}).click();
  await page.getByText(/Simulator ground truth at completion · \d/).waitFor();
  await page.getByRole('button', {name: 'Close bottle detail'}).click();

  const mobile = await browser.newPage({viewport: {width: 390, height: 844}});
  await mobile.goto(base + '/#simulation/' + id);
  await mobile.getByRole('heading', {name: 'Filling stations', exact: true}).waitFor();
  await mobile.getByText('Completed', {exact: true}).waitFor();
  assert(await mobile.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await screenshot(mobile, 'comparison-3d-mobile.png');
  await mobile.close();

  const fallback = await browser.newPage({viewport: {width: 390, height: 844}});
  await fallback.addInitScript(() => Object.defineProperty(window, 'WebGL2RenderingContext', {value: undefined}));
  await fallback.goto(base + '/#simulation/' + id);
  await fallback.getByText('3D rendering is unavailable.', {exact: false}).waitFor();
  await fallback.getByRole('heading', {name: 'Paired scale traces'}).waitFor();
  assert.equal(await fallback.locator('.comparison-canvas canvas').count(), 0);
  await fallback.close();

  const cancelId = await start(page);
  await page.getByRole('button', {name: 'Reset comparison'}).click();
  await page.getByText('Comparison reset. Previous bottle records remain available.', {exact: true}).waitFor();
  const canceled = await status(page, cancelId, 'canceled');
  assert.equal(canceled.worker.active_id, null);
  assert.equal(canceled.bottles.length, 2);
  assert(canceled.snapshot.frames.at(-1).stations.ml.pump_on === false);
  assert.equal((await get(page, route)).bottles.length, 4);
  assert.deepEqual(errors, []);
  const evidence = {origin: 'simulation', comparison_id: id, canceled_id: cancelId, summary: complete.summary,
    reference_readings: complete.bottles.map(row => [row.trial, row.controller, row.reference_net_g, row.prediction_g]),
    checks: ['WebGL', 'camera presets', 'pause', 'speed', 'stale-data controls', 'resume', 'pair IDs', 'CSV',
      'metrics', 'reset persistence', 'mobile layout', 'WebGL fallback']};
  await writeFile(new URL('../../artifacts/dark-comparison-check.json', import.meta.url), JSON.stringify(evidence, null, 2) + '\n');
  console.log(JSON.stringify(evidence));
} finally {
  await browser.close();
}
