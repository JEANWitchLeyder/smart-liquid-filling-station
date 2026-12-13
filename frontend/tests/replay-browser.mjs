import {chromium} from 'playwright-core';
import assert from 'node:assert/strict';
const url = process.argv[2] || 'http://127.0.0.1:29080/';
const browser = await chromium.launch({
  executablePath: process.env.FILLING_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  args: ['--use-angle=swiftshader','--enable-unsafe-swiftshader'],
});
try {
  const page = await browser.newPage({viewport:{width:1440,height:960}});
  const errors = [];
  page.on('pageerror', e=>errors.push(e.message));
  page.on('response', r=>{if (r.status() >= 400 || r.url().includes('/api/')) errors.push(r.url());});
  await page.goto(url);
  await page.waitForFunction(()=>document.querySelector('canvas')?.getContext('webgl2') && document.querySelector('canvas').width>250);
  await page.waitForTimeout(850);
  if (process.env.REPLAY_PREVIEW) await page.screenshot({path:process.env.REPLAY_PREVIEW,fullPage:true});
  const button = name=>page.getByRole('button',{name,exact:true});
  await button('Reset').click();
  await button('Play').click();
  await page.waitForFunction(()=>Number(document.querySelector('input[type=range]').value) > 2);
  await button('Pause').click();
  const slider = page.getByRole('slider');
  await slider.fill('6.5');
  await button('Machine learning').click();
  await button('Both stations').click();
  await page.getByLabel('Compare with ML').selectOption('timer');
  await page.getByLabel('Scenario').selectOption('delayed_noisy');
  await page.getByText('Delays and noise exceed', {exact:false}).waitFor();
  await page.getByLabel('Matched trial').selectOption('20');
  await page.getByText('Trial 20',{exact:true}).waitFor();
  assert.equal(await page.locator('table').last().locator('tbody tr').count(),4);
  await page.setViewportSize({width:390,height:844});
  await page.waitForTimeout(450);
  if (process.env.REPLAY_PREVIEW) await page.screenshot({path:process.env.REPLAY_PREVIEW+'.mobile.png',fullPage:true});
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  assert.deepEqual(errors,[]);
  console.log('Verified replay, WebGL, scrub, camera, scenario, trial, baseline, mobile layout and no API calls',url);
} finally { await browser.close(); }
