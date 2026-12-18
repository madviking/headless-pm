import assert from 'node:assert/strict';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { chromium, expect } from '@playwright/test';

const input = [];
for await (const part of process.stdin) input.push(part);
const { modern, legacy, evidence, inertMarker } = JSON.parse(Buffer.concat(input));
const secrets = [...Object.values(modern.keys), ...Object.values(legacy.keys)];
const cases = [];
const legacyReadiness = [];
const consoleMessages = [];
const browser = await chromium.launch({ executablePath: process.env.DASHBOARD_CHROMIUM_PATH });
const context = await browser.newContext();
const page = await context.newPage();

function redacted(method, url, status, body) {
  cases.push({ method, url: new URL(url).pathname, status, body });
}

function ensureNoSecret(value) {
  for (const secret of secrets) assert.ok(!String(value).includes(secret), 'Fixture secret escaped its credential boundary');
}

function watch(tab) {
  tab.on('console', (message) => consoleMessages.push(message.text()));
  tab.on('pageerror', (error) => consoleMessages.push(error.message));
}

async function checkLegacyBeforeHydration(tab, condition) {
  const field = tab.getByLabel('Legacy v1 API key');
  const connect = tab.getByRole('button', { name: 'Connect' });
  await expect(field).toBeDisabled();
  await expect(connect).toBeDisabled();
  assert.equal(await field.getAttribute('name'), null);

  const requests = [];
  const recordRequest = (request) => requests.push({
    isNavigation: request.isNavigationRequest(),
    markerInTarget: request.url().includes(inertMarker),
  });
  tab.on('request', recordRequest);
  try {
    // Give the disabled field an inert value without enabling the controls.
    await field.evaluate((input, marker) => { input.value = marker; }, inertMarker);
    await connect.click({ force: true });
    await field.press('Enter');
    await expect(tab).toHaveURL(legacy.dashboard + '/');
    assert.ok(!requests.some(({ isNavigation, markerInTarget }) => isNavigation || markerInTarget));
    legacyReadiness.push({ condition, fieldDisabled: true, connectDisabled: true,
      credentialFieldNamed: false, navigations: 0, markerInRequestTarget: false, addressPath: '/' });
  } finally {
    tab.off('request', recordRequest);
  }
}

async function signIn(role, status) {
  const credential = page.getByLabel('Scoped v2 credential');
  await credential.fill(modern.keys[role]);
  const response = page.waitForResponse(
    (item) => item.url().endsWith('/api/scoped/session') && item.request().method() === 'POST',
  );
  await page.getByRole('button', { name: 'Sign in' }).click();
  const result = await response;
  assert.equal(result.status(), status);
  const body = status === 200 ? await result.text() : null;
  ensureNoSecret(body);
  ensureNoSecret(await result.headerValue('Set-Cookie'));
  if (!body) {
    redacted('POST', result.url(), status);
    return;
  }
  const { draft_key, ...identity } = JSON.parse(body);
  if (role === 'pm') {
    assert.match(draft_key, /^[A-Za-z0-9+/]{43}=$/);
    secrets.push(draft_key);
  } else {
    assert.equal(draft_key, undefined);
  }
  redacted('POST', result.url(), status, identity);
}

const planPath = `/api/scoped/tasks/${modern.task}/plan`;
const activityPath = '/api/scoped/agent-activity';
async function readPlan(status) {
  await page.getByLabel('Task ID').fill(String(modern.task));
  const pending = page.waitForResponse((response) => response.url().endsWith(planPath));
  await page.getByRole('button', { name: 'Read task plan' }).click();
  const response = await pending;
  assert.equal(response.status(), status);
  assert.match(await response.headerValue('Cache-Control'), /no-store/);
  const body = status === 200 ? await response.text() : null;
  ensureNoSecret(body);
  redacted('GET', response.url(), status, body ? JSON.parse(body) : undefined);
}

async function readActivity(status, suffix = '', base = modern.dashboard) {
  const response = await page.request.get(base + activityPath + suffix);
  assert.equal(response.status(), status);
  assert.match(response.headers()['cache-control'], /no-store/);
  const body = await response.text();
  ensureNoSecret(body);
  redacted('GET', response.url(), status, body ? JSON.parse(body) : undefined);
  return body ? JSON.parse(body) : undefined;
}

async function inspectClientBundles(folder) {
  const files = await readdir(folder, { recursive: true, withFileTypes: true });
  const scripts = files.filter((entry) => entry.isFile() && /\.(?:js|map)$/.test(entry.name));
  assert.ok(scripts.length > 0, 'No client assets were produced');
  for (const file of scripts) {
    const source = await readFile(join(file.parentPath ?? file.path, file.name), 'utf8');
    ensureNoSecret(source);
    assert.ok(!source.includes('NEXT_PUBLIC_API_KEY'), 'Deprecated public key configuration in a browser asset');
  }
  return scripts.length;
}

try {
  watch(page);
  const tasksPage = await page.goto(modern.dashboard + '/tasks');
  assert.equal(tasksPage.status(), 200);
  await expect(page).toHaveURL(modern.dashboard + '/tasks');
  await expect(page.getByRole('heading', { name: 'Tasks', exact: true })).toBeVisible();
  await expect(page.getByLabel('Scoped v2 credential')).toBeVisible();
  await page.goto(modern.dashboard + '/scoped');
  const missing = await page.request.get(modern.dashboard + planPath);
  assert.equal(missing.status(), 401);
  redacted('GET', missing.url(), 401);
  await readActivity(401);
  const forged = await page.request.post(modern.dashboard + '/api/scoped/session', {
    headers: { Origin: 'https://example.invalid' }, data: { credential: modern.keys.pm },
  });
  assert.equal(forged.status(), 403);
  redacted('POST', forged.url(), 403);
  await signIn('revoked', 401);
  await signIn('combined', 403);
  await signIn('pm', 200);
  const cookies = await context.cookies(modern.dashboard);
  assert.equal(cookies.length, 1);
  assert.equal(cookies[0].httpOnly, true);
  assert.equal(cookies[0].sameSite, 'Strict');
  ensureNoSecret(cookies[0].value);
  await readPlan(200);
  const activity = await readActivity(200, '?limit=1');
  assert.equal(activity.counts.live_sessions, 1);
  assert.equal(activity.counts.active_claims, 0);
  assert.equal(activity.counts.finished_attempts, 4);
  assert.equal(activity.sessions.length, 1);
  assert.equal(activity.recent_attempts.length, 1);
  assert.equal(activity.recent_attempts[0].task_id, modern.task);
  assert.equal(activity.recent_attempts[0].execution_state, 'approved');
  assert.notEqual(activity.recent_attempts[0].submission_id, null);
  assert.notEqual(activity.recent_attempts[0].review_id, null);
  assert.ok(!JSON.stringify(activity).includes('Verify the isolated fixture output.'));
  assert.ok(!JSON.stringify(activity).includes('Fixture verdict approved'));
  await readActivity(400, '?limit=101');
  await expect(page.getByRole('heading', { name: `Task ${modern.task} plan` })).toBeVisible();
  await page.screenshot({ path: join(evidence, 'authorized.png') });

  const otherTab = await context.newPage();
  watch(otherTab);
  await otherTab.goto(modern.dashboard + '/scoped');
  await otherTab.getByLabel('Task ID').fill(String(modern.task));
  await otherTab.getByRole('button', { name: 'Read task plan' }).click();
  await expect(otherTab.getByText('Verify the isolated fixture output.')).toBeVisible();

  await page.getByRole('button', { name: 'Sign out' }).click();
  await expect(otherTab.getByText('Verify the isolated fixture output.')).toHaveCount(0);
  await readActivity(401);
  await signIn('developer', 200);
  await expect(otherTab.getByText('Fixture developer')).toBeVisible();
  await readPlan(403);
  await readActivity(403);
  await expect(page.getByRole('main').getByRole('alert')).toHaveText('Your identity lacks permission for this action.');
  await expect(page.getByText('Verify the isolated fixture output.')).toHaveCount(0);
  await page.screenshot({ path: join(evidence, 'denied.png') });

  const oldCookie = cookies[0];
  const replay = await page.request.get(modern.dashboard + planPath, {
    headers: { Cookie: `${oldCookie.name}=${oldCookie.value}` },
  });
  assert.equal(replay.status(), 401);
  redacted('GET', replay.url(), 401);
  const write = await page.request.put(modern.dashboard + planPath, { data: { priority: 1 } });
  assert.equal(write.status(), 405);
  redacted('PUT', write.url(), 405);

  const noScript = await browser.newPage({ javaScriptEnabled: false });
  await noScript.goto(legacy.dashboard);
  await checkLegacyBeforeHydration(noScript, 'JavaScript disabled');
  await noScript.close();

  const v1 = await browser.newPage();
  watch(v1);
  const v1Only = await v1.request.get(legacy.api + '/api/v2/identity');
  assert.equal(v1Only.status(), 404);
  const disabled = await v1.request.get(legacy.dashboard + '/api/scoped/session');
  assert.equal(disabled.status(), 404);
  redacted('GET', disabled.url(), 404);
  await readActivity(404, '', legacy.dashboard);
  let releaseScripts;
  const scriptsReady = new Promise((resolve) => { releaseScripts = resolve; });
  let delayedScripts = 0;
  await v1.route(/\/_next\/static\/.*\.js(?:\?|$)/, async (route) => {
    delayedScripts += 1;
    await scriptsReady;
    await route.continue();
  });
  try {
    await v1.goto(legacy.dashboard, { waitUntil: 'commit' });
    await checkLegacyBeforeHydration(v1, 'JavaScript delayed');
    await expect.poll(() => delayedScripts).toBeGreaterThan(0);
  } finally {
    releaseScripts();
  }
  await expect(v1.getByRole('button', { name: 'Connect' })).toBeEnabled();
  await v1.getByLabel('Legacy v1 API key').fill(legacy.keys.legacy);
  const v1Tasks = v1.waitForResponse((response) => response.url() === legacy.api + '/api/v1/tasks');
  await v1.getByRole('button', { name: 'Connect' }).click();
  const v1Result = await v1Tasks;
  assert.equal(v1Result.status(), 200);
  redacted('GET', v1Result.url(), 200, { tasks: (await v1Result.json()).map(({ title }) => title) });
  const tasksLink = v1.getByRole('link', { name: 'Tasks', exact: true });
  await expect(tasksLink).toBeVisible();
  await tasksLink.click();
  await expect(v1).toHaveURL(legacy.dashboard + '/tasks');
  await expect(v1.getByText('Legacy fixture task', { exact: true })).toBeVisible();
  await v1.screenshot({ path: join(evidence, 'legacy.png') });

  for (const tab of [page, otherTab, v1]) {
    ensureNoSecret(await tab.content());
    ensureNoSecret(await tab.evaluate(() => JSON.stringify([localStorage, sessionStorage, document.cookie])));
  }
  ensureNoSecret(consoleMessages.join('\n'));
  const scanned = await Promise.all([modern, legacy].map((project) => inspectClientBundles(project.assets)));
  const report = JSON.stringify({ cases, legacyReadiness, clientFilesScanned: scanned.reduce((a, b) => a + b, 0) }, null, 2);
  ensureNoSecret(report);
  await writeFile(join(evidence, 'redacted-cases.json'), report + '\n');
  console.log(`Verified ${cases.length} boundary cases and scanned ${scanned.join(' + ')} browser assets`);
} finally {
  await browser.close();
}
