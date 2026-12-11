// Open every HUD view, screenshot each and fail on any console or page error.
//
//   node scripts/hud_tour.cjs http://127.0.0.1:7411 /tmp/hud-tour
//
// Uses the pre-installed Playwright (require('playwright') works from any folder in the
// cloud; on the Air run it from a folder where playwright is installed, or skip it).
// Views are found from the HUD itself, not listed here: the HISTORY chip, every item of the
// WORK / VIEW / SYSTEM menus that opens a panel, and every tab inside each panel. A new
// panel or tab is therefore toured without editing this file.
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

// Menu items that change something instead of opening a panel.
const NOT_VIEWS = new Set(['TIDY', 'CLEAR VIEW', 'MAXIMISE', 'RESTORE', 'SOUND', 'ENABLE SOUND', 'CAMERA']);

(async () => {
  const [url, out] = process.argv.slice(2);
  if (!url || !out) {
    console.error('usage: node hud_tour.cjs <url> <out dir>');
    process.exit(2);
  }
  fs.mkdirSync(out, { recursive: true });
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1600, height: 900 }, deviceScaleFactor: 1 });
  const errors = [];
  let where = 'load';
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`${where}: ${m.text()}`); });
  page.on('pageerror', (e) => errors.push(`${where}: ${e}`));
  const shots = [];
  const shot = async (name) => {
    await page.waitForTimeout(600);
    const file = path.join(out, `${String(shots.length + 1).padStart(2, '0')}-${name}.png`);
    await page.screenshot({ path: file });
    shots.push(file);
  };
  const closeMenus = async () => { await page.keyboard.press('Escape'); await page.mouse.click(800, 860); };

  await page.goto(url, { waitUntil: 'networkidle' });
  await page.waitForTimeout(2500);
  await shot('home');

  // Panels behind a chip or a menu item. Opening one closes the last.
  const tabsOf = async (name) => {
    const tabs = page.locator('[role="tab"]');
    const n = await tabs.count();
    for (let i = 0; i < n; i++) {
      const label = ((await tabs.nth(i).innerText()) || `tab${i}`).trim();
      where = `${name} > ${label}`;
      await tabs.nth(i).click();
      await shot(`${name}-${label}`.toLowerCase().replace(/[^a-z0-9]+/g, '-'));
    }
    return n;
  };

  where = 'HISTORY';
  await page.getByRole('button', { name: /^HISTORY/ }).first().click();
  await shot('history');
  await page.getByRole('button', { name: /^HISTORY/ }).first().click();

  const views = [];
  for (const group of ['WORK', 'VIEW', 'SYSTEM']) {
    const chip = page.locator('button[aria-haspopup="menu"]', { hasText: group });
    await chip.click();
    const items = page.locator('[role="menuitem"]');
    const labels = [];
    for (let i = 0; i < (await items.count()); i++) {
      const raw = (await items.nth(i).innerText()).split('\n')[0].trim();
      if (!NOT_VIEWS.has(raw)) labels.push(raw);
    }
    await closeMenus();
    for (const label of labels) {
      where = `${group} > ${label}`;
      await chip.click();
      await page.locator('[role="menuitem"]', { hasText: label }).first().click();
      const name = `${group}-${label}`.toLowerCase().replace(/[^a-z0-9]+/g, '-');
      await shot(name);
      const tabs = await tabsOf(name);
      views.push(`${group} > ${label}${tabs ? ` (${tabs} tabs)` : ''}`);
      // Close it again the way a person would: the same menu item toggles it.
      await chip.click();
      await page.locator('[role="menuitem"]', { hasText: label }).first().click();
      await closeMenus();
    }
  }

  await browser.close();
  console.log(JSON.stringify({ views: ['HISTORY', ...views], screenshots: shots.length, out, errors }, null, 1));
  process.exit(errors.length ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
