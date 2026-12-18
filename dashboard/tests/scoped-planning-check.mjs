import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { chromium, expect } from '@playwright/test';

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const { fixture, evidence, models, proofs } = JSON.parse(Buffer.concat(chunks));
const browser = await chromium.launch({ executablePath: process.env.DASHBOARD_CHROMIUM_PATH });
const page = await browser.newPage({ viewport: { width: 900, height: 980 } });
const apiPlan = `/api/v2/tasks/${fixture.task}/plan`;
const scopedPlan = `/api/scoped/tasks/${fixture.task}/plan`;
const transcript = [];

async function signIn(role) {
  await page.getByLabel('Scoped v2 credential').fill(fixture.keys[role]);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Project settings' })).toBeVisible();
}

async function viewTask(id) {
  await page.getByLabel('Task ID').fill(String(id));
  const response = page.waitForResponse(item => item.url().endsWith(`/tasks/${id}/plan`));
  await page.getByRole('button', { name: 'Read task plan' }).click();
  const result = await response;
  assert.match(await result.headerValue('Cache-Control'), /no-store/);
  return result;
}

async function api(method, path, role, expected, data) {
  const response = await page.request.fetch(fixture.api + path, {
    method, headers: { 'X-API-Key': fixture.keys[role] }, data,
  });
  assert.equal(response.status(), expected);
  transcript.push({ method, path, role, status: expected });
  return response.json();
}

try {
  await page.goto(fixture.dashboard + '/scoped');
  await signIn('pm');
  const settings = page.getByRole('region', { name: 'Project settings' });
  await expect(settings).toContainText('Granted responsibilityPM');
  await expect(settings).toContainText(`Model capability matching${models ? 'On' : 'Off'}`);
  await expect(settings).toContainText(`Proof required at release${proofs ? 'On' : 'Off'}`);
  await settings.screenshot({ path: join(evidence, 'project.png') });

  const storedPlan = await api('GET', apiPlan, 'pm', 200);
  const historyPath = `/api/v2/tasks/${fixture.task}/submissions`;
  const history = await api('GET', historyPath, 'pm', 200);
  assert.equal(history.length, 2);
  assert.deepEqual(history.map(entry => entry.review.verdict).sort(), ['approved', 'rejected']);

  const response = await viewTask(fixture.task);
  assert.equal(response.status(), 200);
  const data = await response.json();
  assert.deepEqual(data.model_requirements, storedPlan.model_requirements);
  assert.equal(data.proof_request, storedPlan.proof_request);
  assert.equal(data.revision, storedPlan.revision);
  const task = page.getByRole('region', { name: `Task ${fixture.task} plan` });
  await expect(task).toContainText('Scoped fixture task');
  await expect(task).toContainText('Developer · Version 1');
  await expect(task).toContainText('Fixture instructions for developer');
  await expect(task).toContainText('QA · Version 2');
  await expect(task).toContainText('Fixture revised instructions for qa');
  await expect(task).toContainText('Minimum capability standard · Reasoning effort high');
  await expect(task).toContainText('Minimum capability advanced · Reasoning effort high');
  await expect(task).toContainText(models ? 'Matching applies the saved requirements.' : 'Matching is off.');
  await expect(task).toContainText(proofs ? 'Required for release.' : 'Optional for release.');
  await expect(task).toContainText('Verify the isolated fixture output.');
  await expect(page.getByText(/skill/i)).toHaveCount(0);
  await task.screenshot({ path: join(evidence, 'task.png') });

  await page.reload();
  await expect(settings).toBeVisible();
  await expect(task).toContainText('Verify the isolated fixture output.');
  assert.equal(await page.getByLabel('Task ID').inputValue(), String(fixture.task));
  await page.screenshot({ path: join(evidence, 'refresh.png'), fullPage: true });

  const old = await viewTask(fixture.older_task);
  assert.equal(old.status(), 200);
  const oldPlan = await old.json();
  assert.equal(oldPlan.priority, null);
  assert.equal(oldPlan.revision, null);
  assert.equal(oldPlan.model_requirements, null);
  assert.equal(oldPlan.proof_request, null);
  assert.deepEqual(oldPlan.instructions, []);
  const older = page.getByRole('region', { name: `Task ${fixture.older_task} plan` });
  await expect(older).toContainText('No v2 plan has been saved for this task.');
  await expect(older).toContainText('No proof request recorded.');
  await expect(older).toContainText('No instruction versions recorded');
  await older.screenshot({ path: join(evidence, 'older-task.png') });

  await page.getByRole('button', { name: 'Sign out' }).click();
  await signIn('developer');
  await expect(settings).toContainText('Granted responsibilityDeveloper');
  const denied = await viewTask(fixture.task);
  assert.equal(denied.status(), 403);
  transcript.push({ method: 'GET', path: scopedPlan, role: 'developer', status: 403 });
  const edit = { revision: storedPlan.revision, priority: 1 };
  const dashboardEdit = await page.request.put(fixture.dashboard + scopedPlan, { data: edit });
  assert.equal(dashboardEdit.status(), 405);
  transcript.push({ method: 'PUT', path: scopedPlan, role: 'developer', status: 405 });
  assert.deepEqual(await api('PUT', apiPlan, 'developer', 403, edit), { detail: 'PM responsibility required' });
  await expect(page.getByRole('main').getByRole('alert')).toHaveText('Your identity lacks permission for this action.');
  await expect(page.getByText('Viewing task plans and making planning changes require the PM grant.')).toBeVisible();
  await expect(task).toHaveCount(0);
  await page.screenshot({ path: join(evidence, 'denied-edit.png'), fullPage: true });

  assert.deepEqual(await api('GET', apiPlan, 'pm', 200), storedPlan);
  assert.deepEqual(await api('GET', historyPath, 'pm', 200), history);
  const output = JSON.stringify({ models, proofs, storedPlan, historyCount: history.length, transcript }, null, 2);
  for (const key of Object.values(fixture.keys)) {
    assert.ok(!output.includes(key));
    assert.ok(!(await page.content()).includes(key));
  }
  await writeFile(join(evidence, 'redacted.json'), output + '\n');
  console.log(`Verified model matching ${models}, proofs ${proofs}, refresh, prior history and denied edits`);
} finally {
  await browser.close();
}
