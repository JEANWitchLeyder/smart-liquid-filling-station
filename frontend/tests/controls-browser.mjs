import assert from 'node:assert/strict';
import {writeFile} from 'node:fs/promises';
import {chromium} from 'playwright-core';

const base = process.env.FILLING_BASE_URL || 'http://127.0.0.1:18080';
const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.FILLING_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  args: ['--disable-background-networking', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
});
const page = await browser.newPage({viewport: {width: 1440, height: 900}});
const errors = [];
const checks = [];
const action = (name) => page.getByRole('button', {name, exact: true});
const go = (name) => page.getByRole('link', {name, exact: true}).click();
const click = (name) => action(name).click();
const api = async (path) => (await (await page.request.get(base + '/api' + path)).json()).data;
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
page.on('pageerror', (e) => errors.push(e.message));
page.on('console', (e) => {
  if (e.type() === 'error') errors.push(e.text());
});
page.setDefaultTimeout(15000);
async function start(scenario = 'nominal', mode = 'fixed', size = 1) {
  await go('Production');
  await page.getByLabel('Batch size').fill(String(size));
  await page.getByLabel('Scenario').selectOption(scenario);
  await page.getByRole('combobox', {name: 'Controller', exact: true}).selectOption(mode);
  const started = page.waitForResponse((r) => r.url().endsWith('/api/jobs') && r.request().method() === 'POST');
  await click('Start batch');
  const job = (await (await started).json()).data.job_id;
  await page.getByText('Start batch · confirmed by worker').waitFor();
  return job;
}
async function finish(id, status) {
  const until = Date.now() + 35000;
  while (Date.now() < until) {
    const job = await api('/jobs/' + id);
    if (job.status === status) return (await api('/fills?job_id=' + id)).items;
    await wait(250);
  }
  throw Error('Job ' + id + ' failed to reach ' + status);
}
try {
  await page.goto(base);
  await page.locator('.connection').filter({hasText: 'Connected'}).waitFor();
  assert.equal((await api('/station')).active_job_id, null);
  await page.locator('.chart circle').first().waitFor();
  await click('Station information');
  await click('Close');
  await click('Tune charts');
  const band = page.getByLabel('Show tolerance band');
  await band.uncheck();
  await click('Close');
  assert.equal(await page.locator('.chart rect').count(), 0);
  await click('Tune charts');
  await band.check();
  await click('Close');
  await page.locator('.chart svg').hover();
  await page.locator('.tooltip').waitFor();
  await click('Reset camera');
  await click('Expand machine');
  await click('Exit fullscreen');
  await click('Details');
  await click('Close');
  await page.locator('.cell').first().click();
  await page.getByText('Synthetic reference balance', {exact: true}).waitFor();
  await click('Close details');
  await click('Target (g)');
  await go('Overview');
  await go('Open experiments');
  await page.locator('.best').first().waitFor();
  await page.getByText('Block-level variation').click();
  for (const a of await page.locator('.link-row a').all()) {
    const res = await page.request.get(base + (await a.getAttribute('href')));
    assert(res.ok() && (await res.text()).includes('simulation'));
  }
  checks.push(
    'dialogs',
    'chart settings and tooltip',
    'fullscreen',
    'quality links',
    'history sort',
    'experiment exports',
  );
  await go('3D Simulation');
  await page.locator('canvas').waitFor();
  await click('Hide 3D');
  await click('Show 3D');
  await click('Conventional');
  await click('Presentation mode');
  await page.locator('.expanded canvas').waitFor();
  await click('Exit presentation');
  await click('Both stations');
  checks.push('comparison cameras and presentation');
  const aborted = await start();
  await click('Abort run');
  await finish(aborted, 'aborted');
  const fault = await start('fault_demo');
  await page.locator('.process').getByText('On', {exact: true}).waitFor();
  await page.locator('.fault-demo summary').click();
  await page.getByLabel('Fault type').selectOption('sensor_timeout');
  await click('Inject fault');
  await finish(fault, 'fault');
  await click('Reset fault');
  await action('Start batch').waitFor();
  await page.waitForFunction(() => !document.querySelector('.wide').disabled);
  checks.push('abort', 'sensor timeout', 'fault reset');
  const stopped = await start('nominal', 'ml', 2);
  await go('Overview');
  await page.waitForFunction(() => parseFloat(document.querySelector('.mass')?.innerText) > 12);
  await click('Pause');
  await action('Resume').waitFor();
  await wait(800);
  assert((await api('/station')).payload.paused);
  const before = (await api('/station/trace')).at(-1);
  await wait(850);
  const next = (await api('/station/trace')).at(-1);
  assert.equal(before.sim_time_s, next.sim_time_s);
  assert.equal(parseFloat(await page.locator('.mass').innerText()), Number(Number(next.mass).toFixed(2)));
  await page.getByLabel('Playback speed').selectOption('2');
  await page.waitForFunction(() => !document.querySelector('.page-intro select').disabled);
  assert.equal((await api('/station')).payload.speed, 2);
  await page.reload();
  await action('Resume').waitFor();
  await page.waitForFunction(() => parseFloat(document.querySelector('.mass')?.innerText) > 12);
  await click('Resume');
  await go('Production');
  await click('Stop after current');
  const rows = await finish(stopped, 'stopped');
  assert.equal(rows.length, 1);
  const trace = await api('/fills/' + rows[0].id + '/trace');
  assert.equal(trace.trace.length, trace.detail.visual_trace.length);
  assert(trace.detail.visual_trace.some(([mass, flow], i) => flow > 1 && mass !== trace.trace[i][1]));
  assert(Number.isFinite(trace.detail.prediction_g) && !rows[0].model_fallback);
  checks.push(
    'live pause and speed',
    'scale vs telemetry',
    'paused reload',
    'resume',
    'stop after current',
    'ML inference',
    'visual samples',
  );
  await go('Overview');
  await click('Play');
  await page.waitForFunction(() => parseFloat(document.querySelector('.mass')?.innerText) > 4);
  await click('Pause');
  const reading = await page.locator('.mass').innerText();
  await wait(500);
  assert.equal(await page.locator('.mass').innerText(), reading);
  await go('AI Model');
  await page.locator('a[href="#history/' + rows[0].id + '"]').waitFor();
  checks.push('recorded playback', 'model residual link');
  assert.deepEqual(errors, []);
  const evidence = {origin: 'simulation', aborted, fault, stopped, prediction: trace.detail.prediction_g, checks};
  await writeFile(
    new URL('../../artifacts/dark-controls.json', import.meta.url),
    JSON.stringify(evidence, null, 2) + '\n',
  );
  console.log(evidence);
} catch (e) {
  console.error(e.message, (await page.locator('body').innerText()).slice(0, 1100), errors);
  throw e;
} finally {
  await browser.close();
}
