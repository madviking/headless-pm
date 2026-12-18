import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { chromium, expect } from '@playwright/test';

const input = [];
for await (const chunk of process.stdin) input.push(chunk);
const { scoped, legacy, evidence, database, proof } = JSON.parse(Buffer.concat(input));
const browser = await chromium.launch({ executablePath: process.env.DASHBOARD_CHROMIUM_PATH });
const context = await browser.newContext();
const page = await context.newPage();
const observations = [];
const healthRoute = '**/api/scoped/health';
const healthPath = '/api/scoped/health';
const assignmentRoute = '/api/v2/assignments';
const inventoryRoute = '/api/v2/orchestrator/sessions/dashboard-fixture';
const screenshotStyle = 'nextjs-portal { visibility: hidden }';
const mainAlert = (currentPage) => currentPage.getByRole('main').getByRole('alert');

async function fixtureRequest(role, path, { method = 'GET', body, token, status = 200 } = {}) {
  const headers = { 'X-API-Key': scoped.keys[role], 'Content-Type': 'application/json' };
  if (token) headers['X-Assignment-Token'] = token;
  const response = await fetch(scoped.api + path, { method, headers, body: JSON.stringify(body) });
  assert.equal(response.status, status, `${role} ${method} ${path}`);
  return { body: await response.json(), token: response.headers.get('x-assignment-token') };
}

async function signIn(inPage, role) {
  await inPage.getByLabel('Scoped v2 credential').fill(scoped.keys[role]);
  await inPage.getByRole('button', { name: 'Sign in' }).click();
  await expect(inPage.getByText(`Fixture ${role}`, { exact: true })).toBeVisible();
}

async function health(label, status = 200) {
  const response = await page.request.get(scoped.dashboard + healthPath);
  assert.equal(response.status(), status);
  assert.match(response.headers()['cache-control'], /no-store/);
  const text = await response.text();
  const body = text ? JSON.parse(text) : null;
  assert.ok(Object.values(scoped.keys).every((key) => !text.includes(key)));
  observations.push({ label, status, body });
  return body;
}

async function capture(label) {
  for (const [view, width, height] of [['desktop', 1440, 1000], ['narrow', 390, 844]]) {
    await page.setViewportSize({ width, height });
    const dimensions = await page.evaluate(() => {
      window.scrollTo(0, 0);
      return { width: innerWidth, contentWidth: document.documentElement.scrollWidth };
    });
    assert.equal(dimensions.contentWidth, dimensions.width, `${label} ${view} overflows`);
    const hideIndicator = await page.addStyleTag({ content: screenshotStyle });
    await page.screenshot({ path: join(evidence, `${label}-${view}.png`), fullPage: true });
    await hideIndicator.evaluate((style) => style.remove());
    observations.push({ label, view, dimensions });
  }
}

async function refresh() {
  const response = page.waitForResponse((response) =>
    new URL(response.url()).pathname === healthPath && response.request().method() === 'GET');
  await page.getByRole('button', { name: 'Refresh health' }).click();
  return response;
}

async function tabTo(target) {
  for (let step = 0; step < 30; step += 1) {
    if (await target.evaluate((element) => document.activeElement === element)) return;
    await page.keyboard.press('Tab');
  }
  await expect(target).toBeFocused();
}

try {
  await page.goto(scoped.dashboard + '/health');
  await expect(page).toHaveURL(scoped.dashboard + '/health');
  await health('anonymous', 401);
  await expect(page.getByText(/System Health requires a scoped PM sign-in/)).toBeVisible();
  let releaseFirstRead;
  const firstRead = new Promise((resolve) => { releaseFirstRead = resolve; });
  await page.route(healthRoute, async (route) => {
    await firstRead;
    await route.continue();
  });
  await signIn(page, 'pm');
  await expect(page.getByRole('status').filter({ hasText: 'Loading health diagnostics' })).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Checking workflow readiness' })).toBeVisible();
  releaseFirstRead();
  observations.push({ label: 'loading', workflow: 'unconfirmed' });

  const expired = await health('expired ownership');
  const held = expired.workflow.assignments.find(({ task_id }) => task_id === scoped.stalled);
  assert.equal(held.state, 'lost_child');
  const taskLink = page.getByRole('link', { name: `Open task #${scoped.stalled} assignment` });
  await expect(taskLink).toBeVisible();
  await page.unroute(healthRoute);
  await expect(page.getByRole('heading', { name: 'Work is blocked' })).toBeVisible();
  await expect(page.getByText('A worker lease expired.')).toBeVisible();
  await capture('expired-ownership');

  await tabTo(taskLink);
  const target = await taskLink.getAttribute('href');
  assert.equal(new URL(target, scoped.dashboard).searchParams.get('execution'), String(held.execution_id));
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: `Task ${scoped.stalled} detail` })).toBeVisible();
  await expect(page.getByText('Worker claim expired. Recovery is required.')).toBeVisible();
  await expect(page.locator(`#execution-${held.execution_id}`)).toBeFocused();
  await capture('keyboard-assignment');
  const back = page.getByRole('link', { name: 'Back to Health' });
  await expect(back).toHaveAttribute('href', '/health');
  await back.click();
  await expect(taskLink).toBeVisible();

  const deniedPage = await browser.newPage({ viewport: { width: 390, height: 844 } });
  await deniedPage.goto(scoped.dashboard + '/health');
  await signIn(deniedPage, 'developer');
  await expect(mainAlert(deniedPage)).toContainText('Access denied');
  assert.equal((await deniedPage.request.get(scoped.dashboard + healthPath)).status(), 403);
  await deniedPage.screenshot({ path: join(evidence, 'permission-denied.png'), fullPage: true, style: screenshotStyle });
  await deniedPage.goto(scoped.dashboard + target);
  await expect(mainAlert(deniedPage)).toContainText('lacks permission');
  assert.equal((await deniedPage.request.get(scoped.dashboard + `/api/scoped/tasks/${scoped.stalled}/detail`)).status(), 403);
  await expect(deniedPage.getByText('Worker claim expired. Recovery is required.')).toHaveCount(0);
  observations.push({ label: 'developer authorization', health: 403, taskDetail: 403 });
  await deniedPage.close();

  const priorTime = await page.locator('time').first().getAttribute('datetime');
  const retainedTime = page.getByText(/Last confirmed read/).locator('time');
  await page.route(healthRoute, (route) => route.fulfill({ status: 502, json: {} }));
  assert.equal((await refresh()).status(), 502);
  await expect(mainAlert(page)).toHaveText(/Refresh failed/);
  await expect(page.getByText(/Last confirmed read/)).toBeVisible();
  await expect(retainedTime).toHaveAttribute('datetime', priorTime);
  await expect(page.getByRole('heading', { name: 'Workflow readiness unconfirmed' })).toBeVisible();
  await expect(taskLink).toBeVisible();
  await capture('failed-refresh');
  observations.push({ label: 'simulated API outage', status: 502, lastConfirmed: priorTime });
  await page.unroute(healthRoute);

  await page.route(healthRoute, (route) => route.fulfill({
    json: { ...expired, observed_at: '2000-01-01T00:00:00Z' },
  }));
  assert.equal((await refresh()).status(), 200);
  await expect(mainAlert(page)).toContainText('response is stale');
  await expect(retainedTime).toHaveAttribute('datetime', priorTime);
  await capture('stale-response');
  observations.push({ label: 'simulated stale response', status: 200, lastConfirmed: priorTime });
  await page.unroute(healthRoute);

  await fixtureRequest('orchestrator', inventoryRoute, {
    method: 'PUT',
    body: {
      host: 'dashboard-fixture', provider: 'synthetic', available_concurrency: 1,
      models: [{ model_id: 'fixture-model', capability: 'advanced', reasoning_efforts: ['high'] }],
    },
  });
  const recovery = `${inventoryRoute}/recovery/${held.assignment_id}`;
  const recoveryInput = { method: 'POST', body: { state: 'lost_child' } };
  await fixtureRequest('pm', recovery, { ...recoveryInput, status: 403 });
  const recovered = await fixtureRequest('orchestrator', recovery, recoveryInput);
  assert.equal(recovered.body.outcome, 'released');
  observations.push({ label: 'authorized assignment recovery', pm: 403, orchestrator: 200, body: recovered.body });
  assert.equal((await refresh()).status(), 200);
  await expect(page.getByRole('heading', { name: 'Work can proceed' })).toBeVisible();
  await expect(page.getByText(/Cleared since the last check · Expired ownership/)).toBeVisible();
  await expect(taskLink).toHaveCount(0);
  assert.equal((await health('recovered')).workflow.issues.length, 0);
  await capture('recovered');

  const developer = await fixtureRequest('developer', '/api/v2/identity');
  const reserved = await fixtureRequest('orchestrator', inventoryRoute + '/assignments', {
    method: 'POST',
    body: { run_id: 'health-replacement', worker_identity_id: developer.body.identity_id },
  });
  const replacement = `${assignmentRoute}/${reserved.body.assignment_id}`;
  const claimed = await fixtureRequest('developer', replacement + '/claim', { method: 'POST' });
  const db = new DatabaseSync(database);
  try {
    const lease = db.prepare('select * from v2_assignment_lease where dispatch_id = ?').get(reserved.body.assignment_id);
    assert.ok(lease);
    db.prepare('delete from v2_assignment_lease where dispatch_id = ?').run(reserved.body.assignment_id);
    await refresh();
    await expect(page.getByRole('heading', { name: 'Missing worker lease' })).toBeVisible();
    await expect(page.getByText('Worker expiry unknown')).toBeVisible();
    await expect(page.getByRole('heading', { name: 'Expired ownership' })).toHaveCount(0);
    const missingLease = await health('missing lease');
    assert.equal(missingLease.workflow.assignments[0].expires_at, null);
    await capture('missing-lease');
    db.prepare('insert into v2_assignment_lease values (?, ?, ?)').run(lease.dispatch_id, lease.token_digest, lease.expires_at);

    const submission = await fixtureRequest('developer', replacement + '/complete', {
      method: 'POST', token: claimed.token,
      body: {
        request_id: 'health-proof', contribution: 'Replacement fixture output', base: 'fixture-base',
        revision: 'health-replacement', proof_ref: proof, test_results: ['Disposable browser test'], gaps: [],
      },
    });
    const reviewers = db.prepare(`select id from v2_identity where name in ('Fixture qa', 'Fixture combined')`).all();
    assert.equal(reviewers.length, 2);
    for (const { id } of reviewers) {
      db.prepare(`update v2_credential set revoked_at = datetime('now') where identity_id = ?`).run(id);
    }
    await refresh();
    await expect(page.getByRole('heading', { name: 'Independent reviewer unavailable' })).toBeVisible();
    await expect(page.getByText(/Confirm contributor history and provision an independent QA identity/)).toBeVisible();
    assert.equal((await health('reviewer blocked')).workflow.issues[0].code, 'no_independent_reviewer');
    await capture('blocked-reviewer');

    for (const { id } of reviewers) {
      db.prepare('update v2_credential set revoked_at = null where identity_id = ?').run(id);
    }
    const qa = await fixtureRequest('qa', '/api/v2/identity');
    const review = await fixtureRequest('orchestrator', inventoryRoute + '/assignments', {
      method: 'POST',
      body: { run_id: 'health-review', worker_identity_id: qa.body.identity_id },
    });
    const reviewPath = `${assignmentRoute}/${review.body.assignment_id}`;
    const reviewClaim = await fixtureRequest('qa', reviewPath + '/claim', { method: 'POST' });
    await fixtureRequest('qa', reviewPath + '/review', {
      method: 'POST', token: reviewClaim.token,
      body: {
        request_id: 'health-review', submission_id: submission.body.execution_id, verdict: 'approved',
        findings: 'Replacement fixture verified', proof_access: 'verified', developer_rating: 4,
      },
    });
  } finally {
    db.close();
  }
  await refresh();
  await expect(page.getByRole('heading', { name: 'Idle', exact: true })).toBeVisible();
  await expect(page.getByText('No work is released.')).toBeVisible();
  await expect(page.getByText('No stalled assignments in this snapshot.')).toBeVisible();
  const idle = await health('idle');
  assert.equal(idle.workflow.released, 0);
  await capture('idle');

  const partial = { ...idle, workflow: null, workflow_data: {
    ...idle.workflow_data, status: 'unavailable', reason: 'Workflow data could not be read.',
    responsible_role: 'operator', next_step: 'Restore access to the project workflow data, then refresh.',
  }};
  await page.route(healthRoute, (route) => route.fulfill({ json: partial }));
  await refresh();
  await expect(page.getByRole('heading', { name: 'Workflow readiness unconfirmed' })).toBeVisible();
  await expect(page.getByText('Workflow data · Unavailable')).toBeVisible();
  await expect(page.getByText('Scoped API · Available')).toBeVisible();
  await expect(page.getByText('Stalled assignments could not be verified.')).toBeVisible();
  await capture('partial-failure');
  observations.push({ label: 'simulated partial failure', status: 200, body: partial });
  await page.unroute(healthRoute);

  const serviceSample = { ...idle, services: [
    { name: 'Stopped fixture service', status: 'down', source: 'ping', observed_at: idle.observed_at },
    { name: 'Stale fixture service', status: 'up', source: 'heartbeat', observed_at: expired.workflow.issues[0].sessions[0].refreshed_at },
    { name: 'Registry-only fixture service', status: 'up', source: 'registry', observed_at: idle.observed_at },
    { name: 'Responsive fixture service', status: 'up', source: 'ping', observed_at: idle.observed_at },
  ]};
  await page.route(healthRoute, (route) => route.fulfill({ json: serviceSample }));
  await refresh();
  const services = page.getByRole('list', { name: 'Registered service observations' });
  for (const [service, status] of [
    ['Stopped', 'Reported down'], ['Stale', 'Stale observation'], ['Registry-only', 'Availability unconfirmed'], ['Responsive', 'Reported up'],
  ]) {
    await expect(services.getByRole('listitem').filter({ hasText: service })).toContainText(status);
  }
  await capture('service-observations');
  observations.push({ label: 'simulated recorded service observations', status: 200, body: serviceSample.services });
  await page.unroute(healthRoute);

  await page.route(healthRoute, (route) => route.fulfill({ status: 401, json: {} }));
  await refresh();
  await expect(mainAlert(page)).toContainText('Sign-in required');
  await expect(page.getByText(/Last confirmed read/)).toHaveCount(0);
  await expect(page.getByRole('heading', { name: 'Stalled assignments' })).toHaveCount(0);
  await page.unroute(healthRoute);
  observations.push({ label: 'simulated expired session', status: 401, previousDataVisible: false });

  await refresh();
  await expect(page.getByRole('heading', { name: 'Idle', exact: true })).toBeVisible();
  const otherTab = await context.newPage();
  await otherTab.goto(scoped.dashboard + '/health');
  await otherTab.getByRole('button', { name: 'Sign out' }).click();
  await signIn(otherTab, 'developer');
  await expect(mainAlert(page)).toContainText('Access denied');
  await expect(page.getByRole('heading', { name: 'Stalled assignments' })).toHaveCount(0);
  await expect(page.getByText(/Last confirmed read/)).toHaveCount(0);
  await otherTab.close();
  observations.push({ label: 'cross-tab role change', status: 403, previousDataVisible: false });

  const v1 = await browser.newPage({ viewport: { width: 390, height: 844 } });
  await v1.goto(legacy.dashboard + '/health');
  await v1.getByLabel('Legacy v1 API key').fill(legacy.keys.legacy);
  await v1.getByRole('button', { name: 'Connect' }).click();
  await expect(v1.getByRole('heading', { name: 'System Health' })).toBeVisible();
  await expect(v1.getByText('No service observations are recorded.')).toBeVisible();
  await expect(v1.getByText(/Workflow readiness is unconfirmed in this v1 installation/)).toBeVisible();
  await v1.screenshot({ path: join(evidence, 'legacy-health.png'), fullPage: true, style: screenshotStyle });
  observations.push({ label: 'legacy health', serviceRead: 'available', workflow: 'unconfirmed' });
  await v1.close();
} finally {
  await writeFile(join(evidence, 'observations.json'), JSON.stringify(observations, null, 2) + '\n');
  await browser.close();
}
