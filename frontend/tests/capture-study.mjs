import {chromium} from 'playwright-core';
import {mkdir} from 'node:fs/promises';
import assert from 'node:assert/strict';
const base = process.env.FILLING_BASE_URL || 'http://127.0.0.1:18080';
const output = new URL('../../docs/images/', import.meta.url);
await mkdir(output,{recursive:true});
const browser = await chromium.launch({
  executablePath: process.env.FILLING_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  args: ['--use-angle=swiftshader','--enable-unsafe-swiftshader'],
});
try {
  const page = await browser.newPage({viewport:{width:1440,height:963},deviceScaleFactor:1.5});
  const errors = [];
  page.on('pageerror', e=>errors.push(e.message));
  const button = name=>page.getByRole('button',{name,exact:true});
  const route = name=>page.locator('nav a[href="#'+name+'"]').click();
  async function save(name) {
    await page.evaluate(()=>document.fonts.ready);
    await page.waitForTimeout(500);
    await page.screenshot({path:new URL(name+'.png',output).pathname,fullPage:true});
    console.log(name);
  }
  await page.goto(base+'/#live');
  await page.getByText('Updates via live stream').waitFor();
  await page.getByLabel('Batch size').fill('1');
  await page.locator('#controller').selectOption('ml');
  await button('Start batch').click();
  await page.getByText('Start batch · confirmed by worker').waitFor();
  await page.waitForFunction(()=>Number(document.querySelector('.summary:nth-child(2) strong')?.textContent.split(' / ')[0])>42);
  await save('production');
  await page.waitForFunction(()=>[...document.querySelectorAll('button')].some(b=>b.textContent==='Start batch'&&!b.disabled));
  await route('overview');
  await button('Play').waitFor();
  await button('Tune charts').click();
  const slider=page.getByRole('slider');
  await slider.fill(String(Math.round(Number(await slider.getAttribute('max'))*.65)));
  await button('Close').click();
  await page.waitForFunction(()=>!!document.querySelector('canvas')?.getContext('webgl2'));
  await save('overview');
  for (const [name,sel] of [['experiments','.best'],['history','.sort'],['models','.feature-list']]) {
    await route(name);
    await page.locator(sel).first().waitFor();
    await save(name);
  }
  await route('simulation');
  await page.getByText('Comparison worker online',{exact:true}).waitFor();
  await page.getByLabel('Paired trials').fill('1');
  await button('Run paired comparison').click();
  await page.getByText('Comparison started',{exact:true}).waitFor();
  await page.waitForFunction(()=>parseFloat(document.querySelector('[data-testid="conventional-mass"]')?.textContent)>45);
  await button('Pause both').click();
  await page.getByText('Both stations paused',{exact:true}).waitFor();
  await button('Presentation mode').click();
  await page.waitForFunction(()=>document.querySelector('.expanded canvas')?.height>450);
  await save('comparison');
  await button('Exit presentation').click();
  await button('Conventional').click();
  await save('station');
  await button('Resume both').click();
  assert.deepEqual(errors,[]);
} finally { await browser.close(); }
