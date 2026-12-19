// Checks the cloud edition (scripts/build-cloud.sh) end to end in Chrome, without any local service.
// Serve frontend/dist-cloud over HTTP, then: node tests/cloud-browser.mjs http://127.0.0.1:18555/
import {chromium} from 'playwright-core';
import {existsSync} from 'node:fs';

const base = process.argv[2] || 'http://127.0.0.1:18555/';
const chrome = ['/usr/bin/google-chrome', '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome']
  .find(existsSync);
const browser = await chromium.launch({executablePath: chrome, args: ['--no-sandbox']});
const context = await browser.newContext({viewport: {width: 1440, height: 900}, acceptDownloads: true});
const page = await context.newPage();
const errors = [];
page.on('pageerror', (e) => errors.push(e.message));
const shots = process.env.SHOTS;
const shot = (name) => shots && page.screenshot({path: `${shots}/${name}.png`});
function check(ok, message) {
  if (!ok) throw new Error(message);
  console.log('ok ·', message);
}

await page.goto(base + '#live');
await page.getByText('Connected · Simulated').waitFor({timeout: 60000});
check(true, 'in-browser station reports Connected');

// A two-fill ML batch with the flow drop: the same API, acknowledgment and records as the local lab.
await page.selectOption('#controller', 'ml');
await page.fill('#batch_size', '2');
await page.selectOption('#scenario_id', 'flow_shift');
await page.getByRole('button', {name: 'Start batch'}).click();
await page.getByText(/Start batch · confirmed by worker/).waitFor({timeout: 20000});
check(true, 'start batch confirmed by the worker');
await page.selectOption('select[aria-label="Production speed"]', '2');
await page.getByText('0 / 2').waitFor({state: 'detached', timeout: 30000});
await shot('production');
await page.getByRole('button', {name: 'Start batch'}).and(page.locator(':enabled')).waitFor({timeout: 60000});
check(true, 'batch finished and the station is idle again');

await page.goto(base + '#history');
await page.getByRole('heading', {name: 'Recorded fills'}).waitFor();
const rows = await page.locator('table tbody tr').count();
check(rows >= 22, `history lists seeded and new fills (${rows} rows)`);
const [csv] = await Promise.all([page.waitForEvent('download'), page.getByText('Export filtered CSV').click()]);
check(csv.suggestedFilename() === 'simulated-fill-history.csv', 'history CSV export downloads');
await shot('history');

await page.goto(base + '#experiments');
await page.getByRole('link', {name: 'Raw CSV'}).waitFor({timeout: 20000});
const [raw] = await Promise.all([page.waitForEvent('download'), page.getByRole('link', {name: 'Raw CSV'}).click()]);
check(raw.suggestedFilename() === 'simulated-attempts.csv', 'frozen study raw CSV downloads');
await shot('experiments');

await page.goto(base + '#models');
await page.locator('dd', {hasText: 'Linear regression'}).first().waitFor({timeout: 20000});
check(true, 'model registry lists the selected linear model');
await shot('models');

await page.goto(base + '#simulation');
await page.getByRole('button', {name: /Run/}).first().waitFor({timeout: 30000});
await page.getByRole('button', {name: /Run/}).first().click();
await page.getByText(/Running|Trial 1/).first().waitFor({timeout: 30000});
check(true, 'paired comparison runs');
await page.waitForTimeout(3000);
await shot('simulation');

// AI lab: the report renders, and a partial clog in a fault demonstration raises the live anomaly alert.
await page.goto(base + '#ai');
await page.getByRole('heading', {name: '1 · Model leaderboard'}).waitFor({timeout: 30000});
const boardRows = await page.locator('table[class="ai-table"]').first().locator('tbody tr').count();
check(boardRows === 10, `AI lab leaderboard lists ten models (${boardRows})`);
await page.getByRole('heading', {name: '6 · Reinforcement learning agent'}).waitFor();
await shot('ai-lab');
await page.goto(base + '#live');
await page.getByText('Connected · Simulated').waitFor({timeout: 60000});
await page.selectOption('#controller', 'fixed');
await page.fill('#batch_size', '1');
await page.selectOption('#scenario_id', 'fault_demo');
await page.getByRole('button', {name: 'Start batch'}).and(page.locator(':enabled')).click();
await page.getByText(/Start batch · confirmed by worker/).waitFor({timeout: 20000});
await page.getByText('AI anomaly monitor · normal').waitFor({timeout: 30000});
await page.waitForTimeout(800);
await page.locator('summary', {hasText: 'Fault demonstration'}).click();
await page.locator('select', {has: page.locator('option[value="partial_clog"]')}).selectOption('partial_clog');
await page.getByRole('button', {name: 'Inject fault'}).click();
await page.getByText('⚠ AI anomaly alert').waitFor({timeout: 20000});
check(true, 'partial clog raises the live AI anomaly alert');
await shot('anomaly-alert');
await page.getByRole('button', {name: 'Start batch'}).and(page.locator(':enabled')).waitFor({timeout: 90000});

await page.goto(base + '#overview');
await page.waitForTimeout(3000);
await shot('overview');

await page.setViewportSize({width: 390, height: 844});
await page.goto(base + '#live');
await page.getByText('Connected · Simulated').waitFor({timeout: 60000});
await shot('production-mobile');

check(errors.length === 0, 'no page errors' + (errors.length ? ': ' + errors.join('; ') : ''));
await browser.close();
