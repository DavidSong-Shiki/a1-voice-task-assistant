/**
 * Check admin entry visibility and return navigation with admin-entry-server.mjs.
 * Playwright covers capability changes, failed probes, themes, keyboard use, and viewport sizes.
 * Late or failed permission probes must never preserve a stale allowed entry.
 */
// Admin entry + return navigation checks against the isolated fixture server.
// Covers capability true/false/missing/revoked/probe-failure, themes, 390px and desktop.
import {chromium} from '/Users/shiki/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {mkdir} from 'node:fs/promises';
import {dirname, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import assert from 'node:assert/strict';

const here = dirname(fileURLToPath(import.meta.url));
const evidence = resolve(here, '../../../outputs/handoff/admin-parallel-20261109/front_end/evidence');
await mkdir(evidence, {recursive: true});

/** Start the selected fixture server and resolve only after its readiness output. */
function start(mode, port) {
  const child = spawn(process.execPath, [resolve(here, 'admin-entry-server.mjs')], {
    env: {...process.env, CAPABILITY_MODE: mode, PORT: String(port)},
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  return new Promise(/** Wire fixture readiness, timeout, and process-exit events into the startup promise. */(ok, fail) => {
    const timer = setTimeout(/** Reject fixture startup on a timeout or premature process exit. */() => fail(new Error('fixture start timeout: ' + mode)), 10000);
    child.stdout.on('data', /** Resolve fixture startup after the server announces readiness. */(chunk) => {
      if (String(chunk).includes('listening')) { clearTimeout(timer); ok(child); }
    });
    child.stderr.on('data', /** Forward fixture process diagnostics to the check output. */(chunk) => process.stderr.write(chunk));
    child.on('exit', /** Reject fixture startup on a timeout or premature process exit. */(code) => fail(new Error(`fixture ${mode} exited ${code}`)));
  });
}

const browser = await chromium.launch({channel: 'chrome', headless: true});
const errors = [];
const results = {};

/** Create a themed browser context and page with console and page error collection. */
async function openPage(port, {theme = 'light', viewport = {width: 390, height: 844}} = {}) {
  const context = await browser.newContext({viewport, locale: 'zh-CN'});
  await context.addInitScript(/** Set the requested theme before the workbench initializes. */(value) => {
    localStorage.setItem('a1-leader-theme-preference', value);
    localStorage.setItem('a1-admin-theme', value);
  }, theme);
  const page = await context.newPage();
  page.on('pageerror', /** Collect page errors so the check fails on unexpected browser exceptions. */(error) => errors.push(`${theme}:${error.message}`));
  page.on('console', /** Collect themed console errors for the final unexpected-error assertion. */(message) => { if (message.type() === 'error') errors.push(`${theme}:console:${message.text()}`); });
  return {context, page};
}

/** Open the fixture More page and wait for its initial capability probe. */
async function morePage(page, port) {
  await page.goto(`http://127.0.0.1:${port}/leader/#page=more`, {waitUntil: 'domcontentloaded'});
  await page.locator('.more-page').waitFor({timeout: 20000});
  await page.waitForTimeout(400);
}

const noOverflow = /** Assert that the page stays within the viewport with one pixel of rounding tolerance. */async (page) => assert.ok(
  await page.evaluate(/** Return whether document width fits the viewport within the asserted tolerance. */() => document.documentElement.scrollWidth <= innerWidth + 1),
  'horizontal overflow',
);

// --- 1. capability true: entry visible, themed, 390 + desktop, keyboard + navigation loop ---
{
  const port = 5311;
  const server = await start('allow', port);
  for (const [theme, viewport, name] of [
    ['light', {width: 390, height: 844}, 'allow-390-light'],
    ['dark', {width: 390, height: 844}, 'allow-390-dark'],
    ['light', {width: 1280, height: 900}, 'allow-1280-light'],
  ]) {
    const {context, page} = await openPage(port, {theme, viewport});
    await morePage(page, port);
    assert.equal(await page.locator('a.more-admin-link').count(), 1, 'exactly one admin entry');
    const entry = page.locator('a.more-admin-link');
    await entry.waitFor({state: 'visible'});
    assert.match(await entry.innerText(), /管理面板/);
    assert.equal(await entry.getAttribute('href'), '/admin/');
    const box = await entry.boundingBox();
    assert.ok(box && box.height >= 44, `touch height ${box?.height}`);
    assert.equal(await page.evaluate(/** Read the active root theme for the current scenario. */() => document.documentElement.dataset.theme), theme);
    await noOverflow(page);
    await page.screenshot({path: `${evidence}/admin-entry-${name}.png`, fullPage: true});
    results[name] = {theme, viewport, entryHeight: box.height, href: '/admin/'};
    await context.close();
  }

  // keyboard activation + admin page + return link loop
  const {context, page} = await openPage(port, {theme: 'light', viewport: {width: 390, height: 844}});
  await morePage(page, port);
  const entry = page.locator('a.more-admin-link');
  await entry.focus();
  assert.equal(await page.evaluate(/** Return the active element state used to verify keyboard focus. */() => document.activeElement?.className), 'more-admin-link');
  await page.keyboard.press('Enter');
  await page.waitForURL('**/admin/', {timeout: 20000});
  await page.locator('.workbench-return').waitFor({state: 'visible', timeout: 20000});
  assert.equal(await page.locator('.workbench-return').getAttribute('href'), '/leader/#page=more');
  assert.match(await page.locator('.workbench-return').getAttribute('aria-label'), /返回工作台/);
  await noOverflow(page);
  await page.screenshot({path: `${evidence}/admin-page-390-light.png`, fullPage: true});

  await page.locator('.workbench-return').click();
  await page.waitForURL('**/leader/#page=more', {timeout: 20000});
  await page.locator('.more-page').waitFor({timeout: 20000});
  await page.locator('a.more-admin-link').waitFor({state: 'visible'});
  results.roundTrip = {admin: '/admin/', back: '/leader/#page=more', ok: true};
  await context.close();

  // admin page dark + desktop evidence
  for (const [theme, viewport, name] of [
    ['dark', {width: 390, height: 844}, 'admin-page-390-dark'],
    ['light', {width: 1280, height: 900}, 'admin-page-1280-light'],
  ]) {
    const {context, page} = await openPage(port, {theme, viewport});
    await page.goto(`http://127.0.0.1:${port}/admin/`, {waitUntil: 'domcontentloaded'});
    await page.locator('.workbench-return').waitFor({state: 'visible', timeout: 20000});
    assert.equal(await page.evaluate(/** Read the active root theme for the current scenario. */() => document.documentElement.dataset.theme), theme);
    await noOverflow(page);
    await page.screenshot({path: `${evidence}/${name}.png`, fullPage: true});
    await context.close();
  }
  server.kill();
}

// --- 2. capability false / missing / revoked / probe failure ---
for (const [mode, port] of [['deny', 5312], ['missing', 5313], ['revoke', 5314], ['probe-fail', 5315], ['probe-401', 5316]]) {
  const server = await start(mode, port);
  const {context, page} = await openPage(port);
  if (mode === 'probe-401') {
    // The expired session unmounts the workspace before paint; wait for the login gate.
    await page.goto(`http://127.0.0.1:${port}/leader/#page=more`, {waitUntil: 'domcontentloaded'});
    await page.locator('.formal-login').waitFor({state: 'visible', timeout: 20000});
  } else {
    await morePage(page, port);
  }
  if (mode === 'revoke' || mode === 'probe-fail') {
    // starts allowed from the first session, must clear after the fresh probe
    await page.locator('a.more-admin-link').waitFor({state: 'detached', timeout: 10000});
  }
  assert.equal(await page.locator('a.more-admin-link').count(), 0, `${mode}: entry must be hidden`);
  if (mode !== 'probe-401') assert.equal(await page.locator('.more-group').count() >= 1, true, `${mode}: more groups still render`);
  await page.screenshot({path: `${evidence}/admin-entry-${mode}-390-light.png`, fullPage: true});
  results[mode] = {entry: 'hidden'};
  await context.close();
  server.kill();
}

// --- 3. probe timeout must not keep a stale entry visible ---
{
  const port = 5317;
  const server = await start('probe-hang', port);
  const {context, page} = await openPage(port);
  await morePage(page, port);
  await page.waitForTimeout(300);
  assert.equal(await page.locator('a.more-admin-link').count(), 0, 'hidden while revalidating');
  // Wait beyond the client probe timeout to prove a stale permission cannot reappear.
  await page.waitForTimeout(16200);
  assert.equal(await page.locator('a.more-admin-link').count(), 0, 'timeout must clear stale true');
  const state = await (await fetch(`http://127.0.0.1:${port}/__state`)).json();
  assert.equal(state.sessionCalls, 2, 'revalidation was actually requested');
  await page.screenshot({path: `${evidence}/admin-entry-timeout-390-light.png`, fullPage: true});
  results.timeout = {entry: 'hidden', sessionCalls: state.sessionCalls, waitedMs: 16500};
  await context.close();
  server.kill();
}

// --- 4. leaving the page cancels the probe; a late result must not win ---
{
  const port = 5318;
  const server = await start('probe-race', port);
  const {context, page} = await openPage(port);
  await morePage(page, port);
  await page.waitForTimeout(300);
  assert.equal(await page.locator('a.more-admin-link').count(), 0, 'hidden while revalidating');
  await page.locator('.mobile-tabs a[href$="#page=tasks"]').click();
  await page.waitForTimeout(1800); // the stale probe resolves here
  await page.locator('.mobile-tabs a[href$="#page=more"]').click();
  await page.locator('.more-page').waitFor();
  await page.waitForTimeout(2200);
  assert.equal(await page.locator('a.more-admin-link').count(), 0, 'late allowed result must not override the newer denied state');
  await page.screenshot({path: `${evidence}/admin-entry-race-390-light.png`, fullPage: true});
  results.race = {entry: 'hidden', staleResponseIgnored: true};
  await context.close();
  server.kill();
}

// --- 5. session/identity change: a new session must not inherit the old true ---
{
  const port = 5319;
  const server = await start('allow', port);
  const {context, page} = await openPage(port);
  await morePage(page, port);
  await page.locator('a.more-admin-link').waitFor({state: 'visible'});
  await fetch(`http://127.0.0.1:${port}/__mode?value=deny`);
  await page.reload({waitUntil: 'domcontentloaded'});
  await page.locator('.more-page').waitFor({timeout: 20000});
  await page.waitForTimeout(500);
  assert.equal(await page.locator('a.more-admin-link').count(), 0, 'new session must re-derive capability');
  await page.screenshot({path: `${evidence}/admin-entry-relogin-390-light.png`, fullPage: true});
  results.relogin = {entry: 'hidden'};
  await context.close();
  server.kill();
}

await browser.close();
// probe-failure (503) and expired-session (401) scenarios intentionally log one network error.
const unexpected = errors.filter(/** Exclude the expected 401 and 503 network errors from unexpected browser failures. */(item) => !/status of (?:401|503)/.test(item));
assert.deepEqual(unexpected, [], 'console/page errors');
console.log(JSON.stringify({ok: true, results}, null, 2));
