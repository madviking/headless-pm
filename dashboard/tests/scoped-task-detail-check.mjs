import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { chromium, expect } from '@playwright/test';

const input = [];
for await (const chunk of process.stdin) input.push(chunk);
const { fixture, evidence } = JSON.parse(Buffer.concat(input));
const browser = await chromium.launch({ executablePath: process.env.DASHBOARD_CHROMIUM_PATH });
const page = await browser.newPage({ viewport: { width: 900, height: 980 } });
const transcript = [];

async function signIn(role) {
  await page.getByLabel('Scoped v2 credential').fill(fixture.keys[role]);
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByText(`Fixture ${role}`, { exact: true })).toBeVisible();
}

async function read(path, status) {
  const response = await page.request.get(fixture.dashboard + path);
  assert.equal(response.status(), status);
  assert.match(response.headers()['cache-control'], /no-store/);
  transcript.push({ path, status });
  return response;
}

try {
  const detailApi = `/api/scoped/tasks/${fixture.task}/detail`;
  await page.goto(fixture.dashboard + '/scoped');
  await read(detailApi, 401);
  await signIn('pm');
  await page.getByLabel('Task ID').fill(String(fixture.task));
  await page.getByRole('button', { name: 'View task history' }).click();
  await expect(page.getByRole('heading', { name: `Task ${fixture.task} detail` })).toBeVisible();
  const detail = await (await read(detailApi, 200)).json();
  const [first, replacement] = detail.submissions;
  assert.equal(first.review.verdict, 'rejected');
  assert.equal(replacement.review.verdict, 'approved');
  assert.equal(detail.proofs[first.execution_id].state, 'inaccessible');
  assert.equal(detail.proofs[replacement.execution_id].state, 'file');
  assert.ok(detail.submissions.every(submission => submission.proof_ref === null));
  assert.equal(detail.ownership, null);

  const filters = 'view=analytics&model=fixture-model&role=developer&stage=rework';
  const query = new URLSearchParams({
    task: String(fixture.task), detail: '1', execution: String(replacement.execution_id),
    submission: String(replacement.execution_id), from: filters,
  });
  const deepLink = '/scoped?' + query;
  await page.goto(fixture.dashboard + deepLink);
  const old = page.locator(`#submission-${first.execution_id}`);
  const current = page.locator(`#submission-${replacement.execution_id}`);
  await expect(old).toContainText('rejected');
  await expect(old).toContainText('Proof is inaccessible');
  await expect(current).toContainText('Fixture qa');
  await expect(current).toContainText('approved');
  await expect(current).toBeFocused();
  await expect(page.getByRole('link', { name: 'Back to Analytics' })).toHaveAttribute('href', '/scoped?' + filters);
  const execution = page.locator(`#execution-${replacement.execution_id}`);
  await expect(execution).toContainText('RequestedCapability standard · Effort high');
  await expect(execution).toContainText('SelectedProvider synthetic · Model fixture-model · Effort high');
  await expect(execution).toContainText('Observedstarted · Provider fixture-runtime · Model runtime-model · Effort medium');
  await page.getByRole('region', { name: `Task ${fixture.task} detail` }).screenshot({ path: join(evidence, 'reviewed-history.png') });

  const proofPath = `/api/scoped/tasks/${fixture.task}/submissions/${replacement.execution_id}/proof`;
  const popupPromise = page.waitForEvent('popup');
  await current.getByRole('link', { name: 'Open proof file' }).click();
  const popup = await popupPromise;
  await expect(popup.locator('body')).toContainText('Independent verdict approved.');
  await popup.screenshot({ path: join(evidence, 'opened-proof.png') });
  await popup.close();
  await read(proofPath, 200);
  await read(`/api/scoped/tasks/${fixture.task}/submissions/${first.execution_id}/proof`, 404);
  await read(`/api/scoped/tasks/${fixture.older_task}/submissions/${replacement.execution_id}/proof`, 404);

  await page.getByRole('link', { name: 'Back to Analytics' }).click();
  await expect(page).toHaveURL(fixture.dashboard + '/scoped?' + filters);
  await page.goBack();
  await expect(current).toContainText('approved');

  await page.setViewportSize({ width: 390, height: 850 });
  await page.goto(fixture.dashboard + `/scoped?task=${fixture.stalled}&detail=1`);
  await expect(page.getByText('Worker claim expired. Recovery is required.')).toBeVisible();
  await expect(page.getByText('Stale inventory')).toBeVisible();
  await expect(page.getByText('Fixture developer', { exact: false }).first()).toBeVisible();
  const stalled = await (await read(`/api/scoped/tasks/${fixture.stalled}/detail`, 200)).json();
  assert.equal(stalled.ownership.state, 'expired');
  assert.equal(stalled.ownership.inventory, 'stale');
  assert.notEqual(stalled.ownership.expires_at, null);
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  await page.screenshot({ path: join(evidence, 'stalled-handoff.png'), fullPage: true });

  await page.getByRole('button', { name: 'Sign out' }).click();
  await read(proofPath, 401);
  await page.goto(fixture.dashboard + deepLink);
  await signIn('developer');
  await expect(page.getByRole('main').getByRole('alert')).toHaveText('Your identity lacks permission for this action.');
  await expect(current).toHaveCount(0);
  await read(detailApi, 403);
  await read(proofPath, 403);
  await page.screenshot({ path: join(evidence, 'denied-reader.png'), fullPage: true });

  const evidenceJson = JSON.stringify({ transcript, detail, stalled }, null, 2);
  assert.ok(Object.values(fixture.keys).every(key => !evidenceJson.includes(key)));
  await writeFile(join(evidence, 'redacted.json'), evidenceJson + '\n');
  console.log('Verified task detail, exact links and return filters, proof opening, denied access and expired claim');
} finally {
  await browser.close();
}
