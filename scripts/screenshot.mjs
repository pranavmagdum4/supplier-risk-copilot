#!/usr/bin/env node
// Capture dashboard screenshots into docs/screenshots/.
//   (a) main page at 1440x900, (b) main page full-page, (c) SUP-001 detail drawer open.
// Needs the API and dashboard running (scripts/dev.sh). Usage: node scripts/screenshot.mjs [baseUrl]
import { mkdirSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
// Playwright is a dev dependency of the dashboard, so resolve it from there.
const require = createRequire(join(root, 'dashboard', 'package.json'));
const { chromium } = require('playwright');

const base = process.argv[2] ?? 'http://localhost:4200';
const out = join(root, 'docs', 'screenshots');
mkdirSync(out, { recursive: true });

async function ready(page) {
  await page.goto(base, { waitUntil: 'networkidle' });
  await page.waitForSelector('tr.data-row', { timeout: 15000 });
  await page.evaluate(() => document.fonts.ready);
}

const browser = await chromium.launch();
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1 });
  page.on('pageerror', (e) => console.error('page error:', e.message));
  await ready(page).catch((e) => {
    throw new Error(`Dashboard not reachable at ${base}. Start it with scripts/dev.sh. (${e.message})`);
  });

  await page.screenshot({ path: join(out, 'main-1440x900.png') });
  console.log('saved docs/screenshots/main-1440x900.png');

  // The page scrolls inside the drawer container, not the document, so grow the viewport to the
  // content's full height for a true full-page capture, then restore it.
  const fullHeight = await page.evaluate(() => document.querySelector('main.content').scrollHeight + 56);
  await page.setViewportSize({ width: 1440, height: Math.max(900, fullHeight) });
  await page.screenshot({ path: join(out, 'main-full.png'), fullPage: true });
  await page.setViewportSize({ width: 1440, height: 900 });
  console.log(`saved docs/screenshots/main-full.png (${fullHeight}px tall)`);

  await page.locator('tr.data-row', { hasText: 'SUP-001' }).click();
  await page.waitForSelector('app-supplier-detail .driver-card', { timeout: 15000 });
  await page.waitForTimeout(600); // let the drawer finish sliding in
  await page.screenshot({ path: join(out, 'drawer-sup-001.png') });
  console.log('saved docs/screenshots/drawer-sup-001.png');

  // Layout checks that are easy to miss by eye.
  const rows = await page.locator('tr.data-row').evaluateAll((els) =>
    els.map((el) => ({ h: el.getBoundingClientRect().height, bottom: el.getBoundingClientRect().bottom })),
  );
  console.log(`ranking rows: ${rows.length}, max height ${Math.max(...rows.map((r) => r.h)).toFixed(0)}px, ` +
    `last row bottom ${rows.at(-1).bottom.toFixed(0)}px (viewport 900px)`);
} finally {
  await browser.close();
}
