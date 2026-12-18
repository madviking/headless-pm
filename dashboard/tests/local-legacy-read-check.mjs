import assert from 'node:assert/strict';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { chromium, expect } from '@playwright/test';

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const { auto, manual, scoped, evidence } = JSON.parse(Buffer.concat(chunks));
const route = '/api/legacy/read';
const sameOrigin = { 'Sec-Fetch-Site': 'same-origin', 'X-Headless-PM-Local-Read': '1' };
const cases = [];
const secrets = [...Object.values(auto.keys), ...Object.values(manual.keys), ...Object.values(scoped.keys)];
const browser = await chromium.launch({ executablePath: process.env.DASHBOARD_CHROMIUM_PATH });

function noSecret(value) {
  for (const key of secrets) assert.ok(!String(value).includes(key), 'Credential escaped its boundary');
}

function readPath(resource, extra = {}) {
  return route + '?' + new URLSearchParams({ resource, ...extra });
}

try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const requests = [];
  const browserMessages = [];
  const responses = [];
  page.on('request', (request) => requests.push(request));
  page.on('response', (response) => {
    if (new URL(response.url()).pathname !== route) return;
    const body = response.ok() ? response.text().catch(() => null) : Promise.resolve(null);
    responses.push({ response, body });
  });
  page.on('console', (message) => browserMessages.push(message.text()));
  page.on('pageerror', (error) => browserMessages.push(error.message));

  for (const visit of ['open', 'reload']) {
    const response = visit === 'open' ? await page.goto(auto.dashboard + '/tasks') : await page.reload();
    assert.equal(response.status(), 200);
    noSecret(await response.text());
    try {
      await expect(page.getByRole('heading', { name: 'Task Management' })).toBeVisible({ timeout: 15_000 });
    } catch (error) {
      const debug = [await page.locator('body').innerText(), ...browserMessages].join('\n');
      noSecret(debug);
      await writeFile(join(evidence, 'browser-readiness.txt'), debug);
      throw error;
    }
    await expect(page.getByText('Legacy fixture task', { exact: true })).toBeVisible();
    await expect(page).toHaveURL(auto.dashboard + '/tasks');
    await expect(page.getByLabel('Legacy v1 API key')).toBeHidden();
    await page.screenshot({ path: join(evidence, `tasks-${visit}.png`) });
    cases.push({ check: `Tasks ${visit} without entering a key`, passed: true });
  }

  await page.getByRole('link', { name: 'Agents' }).click();
  await expect(page.getByRole('heading', { name: 'Agent Activity' })).toBeVisible();
  await expect(page.getByText('fixture-pm', { exact: true }).first()).toBeVisible();
  await page.screenshot({ path: join(evidence, 'agents.png') });
  cases.push({ check: 'Agents loaded fixture agent', passed: true });

  await page.getByRole('link', { name: 'Communications' }).click();
  await expect(page.getByRole('heading', { name: 'Communications' })).toBeVisible();
  await expect(page.getByText('Legacy fixture document', { exact: true })).toBeVisible();
  await page.screenshot({ path: join(evidence, 'communications.png') });
  cases.push({ check: 'Communications loaded fixture document', passed: true });
  noSecret(await page.content());
  noSecret(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage, document.cookie])));
  assert.equal((await page.context().cookies(auto.dashboard)).length, 0);

  await page.getByRole('tab', { name: 'Create Document' }).click();
  const author = page.locator('select').filter({ has: page.getByRole('option', { name: 'Select author...' }) });
  await expect(author.locator('option')).toHaveCount(2);
  await author.selectOption({ index: 1 });
  await page.getByPlaceholder('Document title...').fill('Read-only fixture write attempt');
  await page.getByPlaceholder(/Write your message here/).fill('This attempt must stay in the browser');
  await page.getByRole('button', { name: 'Create Document' }).click();
  await expect(page.getByRole('button', { name: 'Create Document' })).toBeEnabled();
  assert.ok(!requests.some((request) => request.method() !== 'GET' && request.url().startsWith(auto.api)));
  cases.push({ check: 'UI mutation issued no API write in automatic mode', passed: true });

  for (const request of requests) {
    noSecret(JSON.stringify([request.url(), await request.allHeaders(), request.postData()]));
    assert.notEqual(new URL(request.url()).origin, auto.api, 'Automatic mode used a direct API request');
  }
  let responseBodiesChecked = 0;
  for (const { response, body } of responses) {
    const headers = await response.allHeaders();
    noSecret(JSON.stringify(headers));
    if (response.ok()) {
      assert.match(headers['cache-control'], /no-store/);
      const payload = await body;
      if (payload !== null) {
        noSecret(payload);
        responseBodiesChecked += 1;
      }
    }
  }
  assert.ok(responseBodiesChecked >= 5, 'Too few automatic read bodies were captured');
  assert.ok(responses.some(({ response }) => response.ok() && response.url() === auto.dashboard + readPath('/tasks')));
  noSecret(browserMessages.join('\n'));

  async function check(name, path, status, headers = sameOrigin, method = 'GET', origin = auto.dashboard) {
    const response = await page.request.fetch(origin + path, { method, headers, maxRedirects: 0 });
    assert.equal(response.status(), status, name);
    noSecret(JSON.stringify(response.headers()));
    noSecret(await response.text());
    assert.equal(response.headers()['access-control-allow-origin'], undefined);
    if (status !== 200) assert.equal(response.headers().location, undefined);
    cases.push({ check: name, status });
  }

  const allowed = readPath('/tasks');
  await check('Same-origin tasks read', allowed, 200);
  await check('Unexpected dashboard Host', allowed, 403, { ...sameOrigin, Host: 'untrusted.invalid' });
  await check('Cross-origin Origin header', allowed, 403, { ...sameOrigin, Origin: manual.dashboard });
  await check('Cross-origin fetch metadata', allowed, 403, { ...sameOrigin, 'Sec-Fetch-Site': 'same-site' });
  await check('Top-level navigation lacks required request headers', allowed, 403, {});
  await check('Missing AJAX header', allowed, 403, { 'Sec-Fetch-Site': 'same-origin' });
  await check('v1 assignment discovery denied', readPath('/tasks/next'), 404);
  await check('v1 state transition path denied', readPath('/tasks/1/status'), 404);
  await check('Path traversal denied', readPath('/tasks/../context'), 404);
  await check('Encoded resource denied', readPath('/%74asks'), 404);
  await check('Arbitrary upstream URL denied', readPath(manual.api + '/api/v1/tasks'), 404);
  await check('Unexpected query key denied', readPath('/tasks', { target: '/agents' }), 400);
  await check('Duplicate resource denied', allowed + '&resource=%2Fagents', 400);
  await check('Duplicate filter denied', readPath('/mentions', { unread_only: 'true' }) + '&unread_only=false', 400);
  await check('Invalid filter value denied', readPath('/mentions', { unread_only: 'anything' }), 400);
  for (const method of ['POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS']) {
    await check(`Automatic ${method} denied`, allowed, 405, sameOrigin, method);
  }
  await check('Upstream redirect refused', readPath('/documents/99999'), 502);
  await check('Manual mode leaves automatic reads disabled', allowed, 404, sameOrigin, 'GET', manual.dashboard);
  await check('v2 mode remains scoped even with v1 auto-read settings', allowed, 404, sameOrigin, 'GET', scoped.dashboard);

  await page.getByText('Local read access. Enter a key to edit.', { exact: true }).click();
  await page.getByLabel('Legacy v1 API key').fill(auto.keys.manual);
  const explicit = page.waitForResponse((response) => response.url() === auto.api + '/api/v1/tasks');
  await page.getByRole('button', { name: 'Connect' }).click();
  const connected = await explicit;
  assert.equal(connected.status(), 200);
  assert.ok((await connected.request().headerValue('X-API-Key')) === auto.keys.manual);
  await expect(page.getByText('Local read access. Enter a key to edit.')).toHaveCount(0);
  cases.push({ check: 'Explicit separate v1 key authenticated through the existing client', passed: true });

  const manualPage = await browser.newPage();
  await manualPage.goto(manual.dashboard + '/tasks');
  await expect(manualPage.getByLabel('Legacy v1 API key')).toBeVisible();
  await expect(manualPage.getByText('Legacy fixture task', { exact: true })).toHaveCount(0);
  await manualPage.screenshot({ path: join(evidence, 'manual-sign-in.png') });
  await manualPage.getByLabel('Legacy v1 API key').fill(manual.keys.legacy);
  await manualPage.getByRole('button', { name: 'Connect' }).click();
  await expect(manualPage.getByText('Legacy fixture task', { exact: true })).toBeVisible();
  await manualPage.reload();
  await expect(manualPage.getByLabel('Legacy v1 API key')).toBeVisible();
  cases.push({ check: 'Unconfigured v1 still requires a key on reload', passed: true });

  const scopedPage = await browser.newPage();
  const scopedTasks = await scopedPage.goto(scoped.dashboard + '/tasks');
  assert.equal(scopedTasks.status(), 200);
  await expect(scopedPage).toHaveURL(scoped.dashboard + '/tasks');
  await expect(scopedPage.getByRole('heading', { name: 'Tasks', exact: true })).toBeVisible();
  await expect(scopedPage.getByLabel('Scoped v2 credential')).toBeVisible();
  await scopedPage.screenshot({ path: join(evidence, 'scoped-sign-in.png') });
  await scopedPage.getByLabel('Scoped v2 credential').fill(scoped.keys.pm);
  await scopedPage.getByRole('button', { name: 'Sign in' }).click();
  await expect(scopedPage.getByRole('button', { name: 'Sign out', exact: true })).toBeVisible();
  await scopedPage.goto(scoped.dashboard + '/scoped');
  await scopedPage.getByLabel('Task ID').fill(String(scoped.task));
  await scopedPage.getByRole('button', { name: 'Read task plan' }).click();
  await expect(scopedPage.getByText('Verify the isolated fixture output.')).toBeVisible();
  cases.push({ check: 'v2 operator can still sign in and read a scoped plan', passed: true });

  const assets = (await readdir(auto.assets, { recursive: true, withFileTypes: true }))
    .filter((entry) => entry.isFile() && /\.(?:js|map)$/.test(entry.name));
  assert.ok(assets.length > 0);
  for (const file of assets) noSecret(await readFile(join(file.parentPath ?? file.path, file.name), 'utf8'));
  const report = JSON.stringify({ cases, browserRequestsChecked: requests.filter((r) =>
    new URL(r.url()).origin === auto.dashboard).length, automaticReadResponseBodiesChecked: responseBodiesChecked,
    clientFilesScanned: assets.length }, null, 2);
  noSecret(report);
  await writeFile(join(evidence, 'redacted-cases.json'), report + '\n');
  console.log(`Verified ${cases.length} loopback cases and scanned ${assets.length} browser assets`);
} finally {
  await browser.close();
}
