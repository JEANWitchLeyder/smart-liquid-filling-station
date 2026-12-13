import assert from 'node:assert/strict';
import {mkdir, unlink, writeFile} from 'node:fs/promises';
import {chromium} from 'playwright-core';

const base = process.env.FILLING_BASE_URL || 'http://127.0.0.1:18080';
const browser = await chromium.launch({
  executablePath: process.env.FILLING_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  headless: true, args: ['--disable-background-networking'],
});
const target = new URL('../../artifacts/screenshots/dark/', import.meta.url);
await mkdir(target, {recursive: true});
const save = async (page, filename) => {
  await page.screenshot({path: new URL(filename, target).pathname, fullPage: true});
};
async function underlying(page, path) {
  const response = await page.request.get(base + '/api' + path);
  assert.equal(response.ok(), true);
  return (await response.json()).data;
}
async function noOverflow(page) {
  assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
}
try {
  const desktop = await browser.newPage({viewport: {width: 1440, height: 900}});
  const unexpected = [];
  desktop.on('pageerror', err => unexpected.push(err.message));
  await desktop.goto(base + '/#live');
  await desktop.getByRole('status').filter({hasText: 'Connected'}).waitFor();
  await desktop.getByText('Updates via live stream').waitFor();
  await noOverflow(desktop);
  if (process.argv.includes('--outage')) {
    await desktop.getByLabel('Batch size').fill('1');
    const response = desktop.waitForResponse(res => res.url().endsWith('/api/jobs') && res.request().method() === 'POST');
    await desktop.getByRole('button', {name: 'Start batch'}).click();
    const job = (await (await response).json()).data.job_id;
    await desktop.locator('.process').getByText('On', {exact: true}).waitFor();
    const flag = new URL('../../.local/test-stop-broker', import.meta.url);
    const started = performance.now();
    await writeFile(flag, '');
    try {
      await desktop.locator('.connection').filter({hasText: /Stale|Offline/}).waitFor({timeout: 4500});
      assert(await desktop.getByRole('button', {name: 'Abort run'}).isDisabled());
      assert(await desktop.getByRole('button', {name: 'Start batch'}).isDisabled());
      await desktop.getByText(/Remote abort cannot be guaranteed/).waitFor();
      console.log('Chrome detected broker outage after ' + ((performance.now() - started) / 1000).toFixed(2) + ' s.');
      await save(desktop, 'broker-outage-desktop.png');
    } finally {
      await unlink(flag).catch(() => {});
    }
    await desktop.locator('.connection').filter({hasText: 'Connected'}).waitFor({timeout: 12000});
    const deadline = Date.now() + 25000;
    while ((await underlying(desktop, '/jobs/' + job)).status !== 'completed') {
      assert(Date.now() < deadline, 'Simulated batch did not complete after reconnect');
      await new Promise(resolve => setTimeout(resolve, 450));
    }
    assert.equal((await underlying(desktop, '/fills?job_id=' + job)).items.length, 1);
  } else if (process.argv.includes('--compare')) {
    await desktop.getByRole('link', {name: 'Experiments', exact: true}).click();
    await desktop.getByRole('heading', {name: 'Error distribution'}).waitFor();
    assert.equal(await desktop.getByRole('region', {name: 'Controller metrics'}).locator('tbody tr').count(), 4);
    await desktop.getByLabel('Scenario').selectOption('delayed_noisy');
    await desktop.getByText('Stress condition outside').waitFor();
    await desktop.getByLabel('Scenario').selectOption('all');
    await save(desktop, 'experiment-desktop.png');
    await desktop.getByRole('link', {name: 'AI Model', exact: true}).click();
    await desktop.getByText('Held-out predictor MAE').waitFor();
    await save(desktop, 'model-desktop.png');
    console.log('Chrome displayed imported metrics, scenario filtering and trained model metadata.');
  } else {
    const response = desktop.waitForResponse(res => res.url().endsWith('/api/jobs') && res.request().method() === 'POST');
    await desktop.getByRole('button', {name: 'Start batch'}).click();
    const job = (await (await response).json()).data.job_id;
    await desktop.getByText('Start batch · confirmed by worker').waitFor();
    await desktop.waitForFunction(() => {
      const value = document.querySelector('.summary:nth-child(2) strong')?.textContent;
      return Number(value?.split(' / ')[0]) > 20;
    });
    assert(await desktop.getByRole('button', {name: 'Start batch'}).isDisabled());
    const controls = await desktop.getByRole('button', {name: 'Abort run'}).boundingBox();
    assert(controls.y + controls.height < 900);
    await save(desktop, 'live-desktop.png');
    const mobile = await browser.newPage({viewport: {width: 390, height: 844}});
    mobile.on('pageerror', err => unexpected.push(err.message));
    await mobile.goto(base + '/?transport=poll#live');
    await mobile.getByText('Updates via polling').waitFor();
    await mobile.getByRole('status').filter({hasText: 'Connected'}).waitFor();
    await mobile.waitForFunction(() => /\d+\.\d+ \/ /.test(document.querySelector('.summary:nth-child(2) strong')?.textContent));
    await noOverflow(mobile);
    await save(mobile, 'live-mobile.png');
    const menu = mobile.getByRole('link', {name: 'History', exact:true});
    await menu.focus();
    await mobile.keyboard.press('Enter');
    await mobile.getByRole('heading', {name: /Fill history/}).waitFor();
    await noOverflow(mobile);
    await mobile.close();
    const deadline = Date.now() + 90000;
    while ((await underlying(desktop, '/jobs/' + job)).status !== 'completed') {
      assert(Date.now() < deadline, 'Five-fill batch timed out');
      await new Promise(resolve => setTimeout(resolve, 500));
    }
    const {items} = await underlying(desktop, '/fills?job_id=' + job);
    assert.equal(items.length, 5);
    assert.equal(new Set(items.map(row => row.id)).size, 5);
    await desktop.getByRole('link', {name: 'View fill history'}).click();
    await desktop.getByLabel('Job ID', {exact: true}).fill(job);
    await desktop.getByRole('button', {name: 'Apply filters'}).click();
    const selected = items[0].id;
    await desktop.getByRole('button', {name: 'Open fill ' + selected}).click();
    await desktop.getByText('Synthetic reference balance', {exact: true}).waitFor();
    await desktop.getByText('Evaluator details', {exact: true}).click();
    await desktop.getByText(/Simulator ground truth · \d/).waitFor();
    const download = await desktop.request.get(base + '/api/fills/export?job_id=' + job);
    assert.equal((await download.text()).trim().split('\n').length, 6);
    await save(desktop, 'history-desktop.png');
    console.log(JSON.stringify({job, origin: 'simulation', reference_g: items.slice().reverse().map(row => row.reference_net_g),
      checks: 'browser batch, SSE, polling, mobile keyboard, history filters, evaluator trace and CSV'}));
  }
  assert.deepEqual(unexpected, []);
} finally {
  await browser.close();
}
