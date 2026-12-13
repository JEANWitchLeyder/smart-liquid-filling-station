import assert from 'node:assert/strict';
import {mkdir, mkdtemp, writeFile, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {chromium} from 'playwright-core';

const output = new URL('../../artifacts/screenshots/dark/', import.meta.url);
await mkdir(output, {recursive: true});
const base = process.env.FILLING_BASE_URL || 'http://127.0.0.1:18080';
const sizes = [
  [1440, 963],
  [1920, 1080],
  [1440, 900],
  [1366, 768],
  [1280, 800],
  [390, 844],
];
const results = [];
for (const zoom of [1, 1.1, 1.3]) {
  // Chromium stores its native per-site zoom in logarithmic units.
  const profile = await mkdtemp(join(tmpdir(), 'fill-lab-qa-'));
  await mkdir(join(profile, 'Default'));
  const level = Math.log(zoom) / Math.log(1.2);
  await writeFile(
    join(profile, 'Default', 'Preferences'),
    JSON.stringify({
      partition: {
        default_zoom_level: {x: level},
        per_host_zoom_levels: {x: {[new URL(base).hostname]: {zoom_level: level}}},
      },
    }),
  );
  const browser = await chromium.launchPersistentContext(profile, {
    executablePath: process.env.FILLING_CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    headless: true,
    deviceScaleFactor: 1,
    args: ['--disable-background-networking', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
  });
  try {
    const page = browser.pages()[0];
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    page.on('console', (e) => {
      if (e.type() === 'error') errors.push(e.text());
    });
    await page.goto(base);
    await page.locator('.unit').first().waitFor();
    await page.locator('canvas').waitFor();
    await page.getByRole('button', {name: 'Play'}).waitFor();
    await page.getByRole('button', {name: 'Tune charts'}).click();
    const slider = page.getByRole('slider');
    await slider.fill(String(Math.round(Number(await slider.getAttribute('max')) * 0.56)));
    await page.getByRole('button', {name: 'Close', exact: true}).click();
    const ratio = await page.evaluate(() => window.devicePixelRatio);
    console.log({zoom, ratio});
    assert(Math.abs(zoom - ratio) < 0.01);
    for (const [route, selector] of Object.entries({
      overview: '.unit',
      live: '.controls',
      simulation: '.comparison-canvas canvas',
      experiments: '.best',
      history: '.sort',
      models: '.feature-list',
    })) {
      await page.locator('nav a[href="#' + route + '"]').click();
      await page.locator(selector).first().waitFor();
      for (const [width, height] of sizes) {
        await page.setViewportSize({width, height});
        await page.evaluate(() =>
          document.fonts.ready.then(
            () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r(true)))),
          ),
        );
        const details = await page.evaluate(() => ({
          inner: innerWidth,
          overflow: document.documentElement.scrollWidth - innerWidth,
          bottom: Math.round(document.querySelector('.dashboard')?.getBoundingClientRect().bottom || 0),
          available: innerHeight,
        }));
        const row = {route, width, height, zoom, ...details};
        results.push(row);
        if (details.overflow > 1 || (details.bottom > details.available && details.inner >= 961))
          console.log(
            row,
            await page.evaluate(() =>
              Array.from(document.querySelectorAll('main *'))
                .filter((el) => el.getBoundingClientRect().right > innerWidth && !el.closest('table'))
                .map((el) => [el.tagName, el.className])
                .slice(0, 6),
            ),
          );
        if (zoom === 1 && ((width === 1440 && height === 963) || width === 390 || route === 'overview')) {
          await page.screenshot({
            path: new URL(route + '-' + width + 'x' + height + '.png', output).pathname,
            fullPage: true,
          });
        }
      }
    }
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
    await rm(profile, {recursive: true, force: true});
  }
}
await writeFile(new URL('../../artifacts/dark-layout.json', import.meta.url), JSON.stringify(results, null, 2) + '\n');
assert(results.every((r) => r.overflow <= 1));
assert(results.every((r) => r.inner < 961 || r.bottom <= r.available));
console.log(results.length + ' viewport checks passed');
