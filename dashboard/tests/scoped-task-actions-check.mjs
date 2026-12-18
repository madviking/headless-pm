import assert from 'node:assert/strict';
import { readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { chromium, expect as playwrightExpect } from '@playwright/test';

const input = [];
for await (const chunk of process.stdin) input.push(chunk);
const { fixture, evidence } = JSON.parse(Buffer.concat(input));
const expect = playwrightExpect.configure({ timeout: 15_000 });
const browser = await chromium.launch({ executablePath: process.env.DASHBOARD_CHROMIUM_PATH });
const page = await browser.newPage({ viewport: { width: 900, height: 900 } });
const transcript = [];
const comparisons = [];
const session = '/api/v2/orchestrator/sessions/dashboard-fixture';
const stalled = `/api/v2/tasks/${fixture.stalled}`;
const pending = `/api/v2/tasks/${fixture.pending}`;
const scopedPending = `/api/scoped/tasks/${fixture.pending}`;

async function api(role, path, status = 200, { method = 'GET', body, token } = {}) {
  const headers = { 'X-API-Key': fixture.keys[role], 'Content-Type': 'application/json' };
  if (token) headers['X-Assignment-Token'] = token;
  const response = await fetch(fixture.api + path, { method, headers, body: JSON.stringify(body) });
  transcript.push({ role, method, path, status: response.status });
  assert.equal(response.status, status, `${role} ${method} ${path}`);
  return { body: await response.json(), token: response.headers.get('X-Assignment-Token') };
}

async function signIn(inPage, role) {
  await expect(inPage.getByRole('button', { name: 'Sign in' })).toBeEnabled();
  await inPage.getByLabel('Scoped v2 credential').fill(fixture.keys[role]);
  await inPage.getByRole('button', { name: 'Sign in' }).click();
  await expect(inPage.getByText(`Fixture ${role}`, { exact: true })).toBeVisible();
  return (await (await inPage.request.get(fixture.dashboard + '/api/scoped/session')).json()).draft_scope;
}

async function scoped(inPage, path, status, { body, origin } = {}) {
  const url = fixture.dashboard + path;
  const response = body ? await inPage.request.post(url, {
    data: body, headers: { Origin: origin ?? fixture.dashboard },
  }) : await inPage.request.get(url);
  transcript.push({ surface: 'dashboard', method: body ? 'POST' : 'GET', path, status: response.status() });
  assert.equal(response.status(), status, path);
  assert.match(response.headers()['cache-control'], /no-store/);
  return response;
}

async function taskState(taskPath) {
  const plan = (await api('pm', taskPath + '/plan')).body;
  const detail = (await api('pm', taskPath.replace('/v2/tasks/', '/v2/dashboard/tasks/') + '/detail')).body;
  return { plan, detail };
}

function unchanged(check, before, after) {
  assert.deepEqual(after, before, check);
  comparisons.push({ check, before, after });
}

async function claim(role, run) {
  const identity = (await api(role, '/api/v2/identity')).body;
  const reservation = (await api('orchestrator', `${session}/assignments`, 200, {
    method: 'POST', body: { run_id: run, worker_identity_id: identity.identity_id },
  })).body;
  assert.equal(reservation.status, 'reserved');
  const path = `/api/v2/assignments/${reservation.assignment_id}`;
  return { path, ...await api(role, `${path}/claim`, 200, { method: 'POST' }) };
}

async function noOverflow() {
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
}

try {
  await page.goto(`${fixture.dashboard}/scoped?task=${fixture.stalled}&detail=1`);
  const scope = await signIn(page, 'pm');
  const detailHeading = page.getByRole('heading', { name: `Task ${fixture.stalled} detail` });
  await expect(detailHeading).toBeVisible();
  const expiredBefore = await taskState(stalled);
  const assignment = expiredBefore.detail.ownership.assignment_id;
  const oldPath = `/api/v2/assignments/${assignment}`;
  await expect(page.getByText('Worker claim expired. Recovery is required.')).toBeVisible();
  await expect(page.getByText(/Ask an orchestrator to check assignment/)).toContainText(assignment);
  await expect(page.getByRole('button', { name: /recover|reassign|review/i })).toHaveCount(0);
  await page.screenshot({ path: join(evidence, 'expired-assignment.png') });
  await api('pm', `${session}/recovery/${assignment}`, 403, { method: 'POST', body: { state: 'lost_child' } });
  await api('pm', `${session}/assignments`, 403, {
    method: 'POST', body: { run_id: 'pm-denied', worker_identity_id: expiredBefore.detail.ownership.actor_id },
  });
  const progress = { method: 'POST', body: { request_id: 'denied', notes: 'This must never be saved.' }, token: fixture.stalled_token };
  await api('developer', `${oldPath}/actions/progress`, 409, progress);
  await api('contributor', `${oldPath}/actions/progress`, 404, progress);
  await api('pm', stalled + '/actions/block', 409, {
    method: 'POST', body: { revision: expiredBefore.plan.revision, notes: 'Expired hold still exists.' },
  });
  unchanged('Expired, foreign, PM dispatch and PM recovery calls', expiredBefore, await taskState(stalled));

  await api('orchestrator', session, 200, { method: 'PUT', body: {
    host: 'dashboard-fixture', provider: 'synthetic', available_concurrency: 1,
    models: [{ model_id: 'fixture-model', capability: 'advanced', reasoning_efforts: ['high'] }],
  } });
  const recovery = (await api('orchestrator', `${session}/recovery`)).body.find(row => row.assignment_id === assignment);
  assert.equal(recovery.state, 'lost_child');
  assert.equal(recovery.has_artifact, true);
  const checkpoint = join(fixture.proof_dir, 'checkpoint.md');
  assert.match(await readFile(checkpoint, 'utf8'), /Work saved before lease expiry/);
  assert.equal((await api('orchestrator', `${session}/recovery/${assignment}`, 200, {
    method: 'POST', body: { state: recovery.state, artifact_access: 'available' },
  })).body.outcome, 'released');
  const replacement = await claim('contributor', 'replacement');
  assert.notEqual(replacement.path, oldPath);
  assert.equal(replacement.body.checkpoint.artifact, checkpoint);
  const proofFile = join(fixture.proof_dir, 'rejected.md');
  await writeFile(proofFile, '# Replacement proof\n\nSynthetic partial result.\n');
  const completion = (await api('contributor', `${replacement.path}/complete`, 200, {
    method: 'POST', token: replacement.token,
    body: { request_id: 'complete', contribution: 'Replacement used preserved checkpoint', base: 'fixture-base',
      revision: 'partial-result', proof_ref: proofFile, test_results: ['One check passed'], gaps: ['A second case remains'] },
  })).body;
  const review = {
    request_id: 'review', submission_id: completion.execution_id, verdict: 'rejected',
    findings: 'The second case needs a correction.', proof_access: 'verified', developer_rating: 3,
  };
  const reviewBefore = await taskState(stalled);
  await api('contributor', `${replacement.path}/review`, 403, { method: 'POST', token: replacement.token, body: review });
  const contributor = (await api('contributor', '/api/v2/identity')).body;
  const self = (await api('orchestrator', `${session}/assignments`, 200, {
    method: 'POST', body: { run_id: 'self-review-denied', worker_identity_id: contributor.identity_id },
  })).body;
  assert.deepEqual(self, { status: 'idle', reason: 'no_eligible_stage' });
  unchanged('Self-review write and self-review reservation', reviewBefore, await taskState(stalled));
  const reviewer = await claim('qa', 'independent-review');
  await api('contributor', `${reviewer.path}/review`, 404, { method: 'POST', token: reviewer.token, body: review });
  await api('qa', `${reviewer.path}/review`, 200, { method: 'POST', token: reviewer.token, body: review });
  await page.reload();
  await expect(page.getByText(`Ask an orchestrator to arrange correction for submission #${completion.execution_id}.`, { exact: false })).toBeVisible();
  const proofLink = page.getByRole('link', { name: 'Open proof file' });
  const proofPath = await proofLink.getAttribute('href');
  assert.match(await (await scoped(page, proofPath, 200)).text(), /Synthetic partial result/);
  await page.screenshot({ path: join(evidence, 'rejected-with-proof.png'), fullPage: true });
  const popupPromise = page.waitForEvent('popup');
  await proofLink.click();
  const popup = await popupPromise;
  await expect(popup.locator('body')).toContainText('Synthetic partial result.');
  await popup.screenshot({ path: join(evidence, 'opened-rejected-proof.png') });
  await popup.close();

  await page.getByRole('link', { name: 'Open task plan' }).click();
  const stalledNotes = page.getByLabel('Action notes');
  const stalledPlan = page.getByRole('region', { name: `Task ${fixture.stalled} plan` });
  await stalledNotes.fill('Draft about the rejected submission');
  const rejectedPlan = (await api('pm', stalled + '/plan')).body;
  await api('pm', stalled + '/plan', 200, {
    method: 'PUT', body: { revision: rejectedPlan.revision, priority: rejectedPlan.priority + 1 },
  });
  const beforeRetry = await taskState(stalled);
  await stalledPlan.getByRole('button', { name: 'Block task', exact: true }).click();
  await expect(stalledPlan.getByRole('alert')).toContainText('The plan or operator changed');
  await stalledPlan.getByRole('button', { name: 'Refresh plan' }).click();
  await expect(stalledPlan.getByRole('status')).toHaveText('Plan refreshed.');
  await expect(stalledNotes).toHaveValue('Draft about the rejected submission');
  unchanged('Same-task retry keeps the rejected submission and proof', beforeRetry, await taskState(stalled));
  assert.match(await (await scoped(page, proofPath, 200)).text(), /Synthetic partial result/);
  await stalledPlan.getByRole('button', { name: 'Clear draft' }).click();

  const correction = await claim('developer', 'correction');
  assert.equal(correction.body.submissions[0].execution_id, completion.execution_id);
  assert.equal(correction.body.submissions[0].review.findings, review.findings);
  assert.equal(correction.body.submissions[0].proof_ref, proofFile);

  await page.goto(`${fixture.dashboard}/scoped?task=${fixture.pending}`);
  const release = page.getByRole('button', { name: 'Release for dispatch' });
  const refresh = page.getByRole('button', { name: 'Refresh plan' });
  const notes = page.getByLabel('Action notes');
  const planRegion = page.getByRole('region', { name: `Task ${fixture.pending} plan` });
  await expect(planRegion).toBeVisible();
  await expect(release).toHaveCount(0);
  const blockedByDependency = await taskState(pending);
  const firstRevision = blockedByDependency.plan.revision;
  const data = { revision: firstRevision, notes: 'Unauthorized release' };
  await api('pm', pending + '/actions/release', 409, { method: 'POST', body: data });
  await api('developer', pending + '/actions/block', 403, { method: 'POST', body: data });
  await api('revoked', pending + '/actions/block', 401, { method: 'POST', body: data });
  await scoped(page, scopedPending + '/actions/block', 403, { body: { ...data, scope }, origin: 'https://other.invalid' });
  await scoped(page, scopedPending + '/actions/block', 409, { body: { ...data, scope: 'different-session' } });
  await scoped(page, scopedPending + '/actions/reassign', 404, { body: { ...data, scope } });
  const deniedPage = await browser.newPage();
  await deniedPage.goto(fixture.dashboard + '/scoped');
  await scoped(deniedPage, scopedPending + '/actions/block', 401, { body: { ...data, scope } });
  const developerScope = await signIn(deniedPage, 'developer');
  await scoped(deniedPage, scopedPending + '/actions/block', 403, { body: { ...data, scope: developerScope } });
  await expect(deniedPage.getByRole('button', { name: 'Release for dispatch' })).toHaveCount(0);
  await deniedPage.close();
  unchanged('Dependency, foreign, revoked, cross-origin and unscoped planning writes', blockedByDependency, await taskState(pending));

  const edit = (await api('pm', pending + '/plan', 200, {
    method: 'PUT', body: { revision: firstRevision, priority: 60, prerequisites: [] },
  })).body;
  await refresh.click();
  await expect(release).toBeVisible();
  await notes.fill('Preserved operator draft');
  await page.reload();
  await expect(notes).toHaveValue('Preserved operator draft');
  const externalBlock = (await api('pm', pending + '/actions/block', 200, {
    method: 'POST', body: { revision: edit.revision, notes: 'Concurrent PM blocker' },
  })).body;
  const conflictBefore = await taskState(pending);
  await page.setViewportSize({ width: 390, height: 850 });
  await release.focus();
  await page.keyboard.press('Enter');
  await expect(planRegion.getByRole('alert')).toContainText('The plan or operator changed');
  await expect(release).toHaveCount(0);
  await expect(notes).toHaveValue('Preserved operator draft');
  await api('pm', pending + '/actions/release', 409, {
    method: 'POST', body: { revision: edit.revision, notes: 'Direct stale revision' },
  });
  unchanged('Dashboard and direct API conflict', conflictBefore, await taskState(pending));
  await noOverflow();
  await planRegion.screenshot({ path: join(evidence, 'narrow-conflict.png') });
  const planURL = '**' + scopedPending + '/plan';
  await page.route(planURL, route => route.fulfill({ status: 502 }));
  await refresh.click();
  await expect(planRegion.getByRole('alert')).toContainText('Current plan unavailable');
  await expect(notes).toHaveValue('Preserved operator draft');
  await page.unroute(planURL);
  await refresh.click();
  const unblock = page.getByRole('button', { name: 'Unblock task' });
  await expect(unblock).toBeEnabled();
  await expect(planRegion).toContainText('Concurrent PM blocker');
  await expect(release).toHaveCount(0);
  await unblock.click();
  await expect(planRegion.getByRole('status').filter({ hasText: 'Blocker cleared.' })).toBeVisible();
  await expect(notes).toHaveValue('');
  await expect(release).toBeVisible();
  const cleared = (await api('pm', pending + '/plan')).body;
  assert.equal(cleared.revision, externalBlock.revision + 1);
  assert.equal(cleared.blocker, null);
  await notes.fill('Ready for orchestrator dispatch');
  await release.click();
  await expect(planRegion).toContainText('Task released for orchestrator dispatch.');
  await expect(release).toHaveCount(0);
  const released = (await api('pm', pending + '/plan')).body;
  assert.equal(released.status, 'created');
  assert.equal(released.revision, cleared.revision + 1);
  await noOverflow();
  await planRegion.screenshot({ path: join(evidence, 'narrow-released.png') });
  assert.match(await (await scoped(page, proofPath, 200)).text(), /Synthetic partial result/);
  await notes.fill('Pause the released task for a fixture check');
  await planRegion.getByRole('button', { name: 'Block task', exact: true }).click();
  await expect(planRegion).toContainText('Blocker — Pause the released task for a fixture check');
  const held = (await api('pm', pending + '/plan')).body;
  assert.equal(held.revision, released.revision + 1);
  assert.equal(held.status, 'created');
  await notes.fill('Resume after the fixture check');
  await unblock.click();
  await expect(planRegion.getByRole('button', { name: 'Block task', exact: true })).toBeVisible();
  const finalPlan = (await api('pm', pending + '/plan')).body;
  assert.equal(finalPlan.revision, held.revision + 1);
  assert.equal(finalPlan.blocker, null);
  await notes.fill('Draft scoped to the original browser session');
  await page.getByRole('button', { name: 'Sign out' }).click();
  await signIn(page, 'pm');
  await expect(notes).toHaveValue('');
  const output = JSON.stringify({ transcript, comparisons, recovery, released, held, finalPlan, proofPath }, null, 2);
  assert.ok([...Object.values(fixture.keys), fixture.stalled_token, replacement.token, reviewer.token, correction.token, scope, developerScope]
    .every(secret => !output.includes(secret)));
  await writeFile(join(evidence, 'redacted.json'), output + '\n');
  console.log('Verified planning eligibility, scoped transitions, keyboard conflict and draft recovery, expiry and rejection referrals, proof retention, and rejected calls without mutation.');
} finally {
  await browser.close();
}
