import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { chromium, expect } from '@playwright/test';

const input = [];
for await (const chunk of process.stdin) input.push(chunk);
const { fixture, evidence, scenario } = JSON.parse(Buffer.concat(input));
const browser = await chromium.launch({ executablePath: process.env.DASHBOARD_CHROMIUM_PATH });
const page = await browser.newPage({ viewport: { width: 1180, height: 900 } });
page.setDefaultTimeout(15000);
const browserPath = '/api/scoped/agent-activity?limit=100';
const events = [];

function row(run) {
  return page.getByRole('button', { name: new RegExp(`^${run} `) });
}

async function signIn(role, target = page) {
  await target.getByLabel('Scoped v2 credential').fill(fixture.keys[role]);
  await target.getByRole('button', { name: 'Sign in' }).click();
  await expect(target.getByText(`Fixture ${role}`, { exact: true })).toBeVisible();
}

async function tabTo(locator, direction = 'Tab') {
  for (let count = 0; count <= 35; count += 1) {
    if (await locator.evaluate(element => element === document.activeElement)) return;
    await page.keyboard.press(direction);
  }
  throw new Error(`Keyboard did not reach ${locator}`);
}

async function capture(name) {
  const previous = page.viewportSize();
  for (const [label, viewport] of [
    ['desktop', { width: 1180, height: 900 }],
    ['narrow', { width: 390, height: 844 }],
  ]) {
    await page.setViewportSize(viewport);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    const position = (selected) => {
      if (selected) selected.scrollIntoView({ block: 'start' });
      else window.scrollTo(0, 0);
      return new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
    };
    const style = 'nextjs-portal { display: none; }';
    await page.evaluate(position, null);
    await page.screenshot({
      path: join(evidence, `${name}-snapshot-${label}.png`), style,
    });
    const expanded = page.locator('h3 button[aria-expanded="true"]');
    const target = await expanded.count() ? expanded : page.getByRole('heading', { name: 'Worker assignments' });
    await target.evaluate(position);
    await page.screenshot({ path: join(evidence, `${name}-${label}.png`), style });
  }
  await page.setViewportSize(previous);
}

async function checkCounts(counts) {
  const panel = page.getByRole('region', { name: /Work in progress|Work needs attention|Idle/ });
  for (const [label, key] of [
    ['Running workers', 'active_claims'], ['Waiting for claim', 'reservations'],
    ['Expired ownership', 'expired_holds'], ['Unknown ownership', 'unknown_holds'],
  ]) {
    await expect(panel.getByText(label, { exact: true }).locator('..').locator('dd')).toHaveText(String(counts[key]));
  }
  await expect(page.getByText(`${counts.live_sessions} live · ${counts.expired_sessions} expired`, { exact: true })).toBeVisible();
}

try {
  const v2 = await page.request.get(fixture.api + '/api/v2/dashboard/agent-activity?limit=100', {
    headers: { 'X-API-Key': fixture.keys.pm },
  });
  assert.equal(v2.status(), 200);
  const api = await v2.json();
  await page.goto(fixture.dashboard + '/agents');
  await expect(page.getByRole('heading', { name: 'Agents', exact: true })).toBeVisible();
  assert.equal((await page.request.get(fixture.dashboard + browserPath)).status(), 401);
  await signIn('pm');
  const same = await page.request.get(fixture.dashboard + browserPath);
  assert.equal(same.status(), 200);
  assert.match(same.headers()['cache-control'], /no-store/);
  const activity = await same.json();
  assert.deepEqual(activity.counts, api.counts);
  assert.deepEqual(activity.holds, api.holds);
  assert.deepEqual(activity.recent_attempts, api.recent_attempts);
  for (const field of ['token_digest', 'agents-private-checkpoint-marker', 'proof_ref', 'contribution', ...Object.values(fixture.keys)]) {
    assert.ok(!(await same.text()).includes(field));
  }
  await checkCounts(api.counts);
  await expect(page.getByRole('button', { name: 'Current work' })).toHaveAttribute('aria-pressed', 'true');
  await expect(row('fixture-developer-1')).toHaveCount(0);

  if (scenario === 'busy') {
    assert.equal(api.counts.active_claims, 1);
    assert.equal(api.counts.reservations, 1);
    assert.equal(api.counts.live_sessions, 1);
    await expect(page.getByText('1 of 3 slots available')).toBeVisible();
    await expect(row('running-worker')).toContainText('Running');
    await expect(row('waiting-worker')).toContainText('Waiting for claim');
    await expect(page.getByText('Progress recorded', { exact: false })).toBeVisible();
    await row('running-worker').click();
    await expect(page.getByText('Capability standard · Effort high')).toBeVisible();
    await expect(page.getByText('Provider synthetic · Model fixture-model · Effort high')).toBeVisible();
    await expect(page.getByText('started · Provider fixture-runtime · Model runtime-model · Effort medium')).toBeVisible();
    await capture('busy');
    await page.getByLabel('Model', { exact: true }).fill('runtime-model');
    await expect(row('running-worker')).toBeVisible();
    await expect(row('waiting-worker')).toHaveCount(0);
    await page.getByLabel('Model', { exact: true }).fill('missing-model');
    await expect(page.getByText('The selected assignment is outside the current filters.')).toBeVisible();
    await row('running-worker').click();
    await expect(page.getByText('No assignments match these filters.')).toBeVisible();
    await page.getByLabel('Model', { exact: true }).clear();
    await page.getByLabel('State').selectOption('reserved');
    await expect(row('waiting-worker')).toBeVisible();
    await expect(row('running-worker')).toHaveCount(0);
    await row('waiting-worker').click();
    await expect(page.getByText('No model or effort observation recorded.')).toBeVisible();
    events.push('Busy counts reconcile to #35 with 120 old registrations, separate model settings and missing observation.');
  }

  if (scenario === 'idle') {
    await expect(page.getByText('No current assignments.')).toBeVisible();
    await expect(page.getByText('Capacity is unknown because no current inventory is available.')).toBeVisible();
    assert.equal(api.counts.active_claims + api.counts.reservations, 0);
    assert.equal(api.counts.finished_attempts, 4);
    await page.getByRole('button', { name: 'Attempt history' }).click();
    await expect(row('fixture-developer-1')).toContainText('Rejected');
    await expect(row('fixture-developer-2')).toContainText('Approved');
    await capture('idle-history');
    await page.getByLabel('Role').selectOption('qa');
    await expect(row('fixture-developer-1')).toHaveCount(0);
    await expect(row('fixture-review-1')).toBeVisible();
    events.push('Idle current view is empty while four attempts remain searchable in history.');
  }

  if (scenario === 'interrupted') {
    assert.equal(api.counts.expired_holds, 1);
    await expect(row('expired-ownership')).toContainText('Ownership expired');
    await expect(page.getByText('The worker’s claim expired. Recovery is required.')).toBeVisible();
    await capture('expired-ownership');
    await page.getByRole('button', { name: 'Attempt history' }).click();
    await page.getByLabel('Run').fill('interrupted-worker');
    await tabTo(row('interrupted-worker'));
    await page.keyboard.press('Enter');
    await expect(page.getByText('The claimed worker was lost and the assignment was released.')).toBeVisible();
    await capture('interrupted-history');
    await tabTo(page.getByRole('button', { name: 'View replacement attempt 2' }));
    await page.keyboard.press('Enter');
    await expect(row('reviewed-replacement')).toBeFocused();
    await expect(page.getByLabel('Run')).toHaveValue('interrupted-worker');
    const exact = api.recent_attempts.find(attempt => attempt.run_id === 'reviewed-replacement');
    const review = api.recent_attempts.find(attempt => attempt.run_id === 'independent-reviewer');
    assert.equal(exact.independent_review_id, review.execution_id);
    assert.equal(exact.submission_id, review.submission_id);
    assert.equal(exact.verdict, 'approved');
    await expect(page.getByText(`Independent review #${review.execution_id} · approved`)).toBeVisible();
    await capture('reviewed-replacement');
    const target = page.getByRole('link', { name: 'View independent review and proof', exact: false });
    await tabTo(target);
    await page.keyboard.press('Enter');
    const submission = page.locator(`#submission-${exact.submission_id}`);
    await expect(submission).toBeFocused();
    await expect(submission).toContainText('Fixture qa');
    await expect(submission).toContainText('approved');
    const detailUrl = new URL(page.url());
    assert.equal(detailUrl.searchParams.get('task'), String(exact.task_id));
    assert.equal(detailUrl.searchParams.get('execution'), String(review.execution_id));
    assert.equal(detailUrl.searchParams.get('submission'), String(exact.submission_id));
    const proof = submission.getByRole('link', { name: 'Open proof file' });
    await tabTo(proof);
    const popupPromise = page.waitForEvent('popup');
    await page.keyboard.press('Enter');
    const popup = await popupPromise;
    await expect(popup.locator('body')).toContainText('Independent approval of the replacement attempt.');
    assert.equal(new URL(popup.url()).pathname, `/api/scoped/tasks/${exact.task_id}/submissions/${exact.submission_id}/proof`);
    await popup.screenshot({ path: join(evidence, 'exact-proof.png') });
    await popup.close();
    await page.bringToFront();
    await tabTo(page.getByRole('link', { name: 'Back to Agents' }), 'Shift+Tab');
    await page.keyboard.press('Enter');
    await expect(row('reviewed-replacement')).toBeFocused();
    await expect(row('reviewed-replacement')).toHaveAttribute('aria-expanded', 'true');
    await expect(page.getByLabel('Run')).toHaveValue('interrupted-worker');
    await expect(page.getByRole('button', { name: 'Attempt history' })).toHaveAttribute('aria-pressed', 'true');
    assert.equal(new URL(page.url()).pathname, '/agents');
    assert.equal(new URL(page.url()).searchParams.get('assignment'), exact.assignment_id);
    await capture('return-with-selection');
    events.push('Keyboard selected the interrupted row, followed attempt 2, opened its exact approved submission and proof, and returned with focus and filters intact.');
  }

  if (scenario === 'busy') {
    await page.getByRole('button', { name: 'Sign out' }).click();
    await page.goto(fixture.dashboard + '/agents');
    await signIn('orchestrator');
    await checkCounts(api.counts);
    await row('running-worker').click();
    await expect(page.getByText('Task detail and proof require the PM grant.')).toBeVisible();

    const provider = 'openai_compatible_synthetic_local_test_provider_for_dashboard';
    const added = await page.request.put(fixture.api + '/api/v2/orchestrator/sessions/test-second-session', {
      headers: { 'X-API-Key': fixture.keys.orchestrator },
      data: {
        host: 'fixture', provider, available_concurrency: 4,
        models: [{ model_id: 'fixture-second', capability: 'standard', reasoning_efforts: ['medium'] }],
      },
    });
    assert.equal(added.status(), 200);
    const desktop = page.viewportSize();
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByRole('button', { name: 'Refresh activity' }).click();
    const inventory = page.getByRole('region', { name: 'Orchestrator inventory' });
    await expect(inventory.getByText('2 live · 0 expired', { exact: true })).toBeVisible();
    const label = inventory.getByText(`Advertised models · ${provider}`, { exact: true });
    await expect(label).toBeVisible();
    const layout = await label.evaluate(element => {
      const bounds = element.getBoundingClientRect();
      const text = document.createRange();
      text.selectNodeContents(element);
      const lines = [...text.getClientRects()];
      return {
        viewportWidth: innerWidth,
        pageWidth: document.documentElement.scrollWidth,
        lines: lines.length,
        textFits: lines.every(line => line.left >= bounds.left - 1 && line.right <= bounds.right + 1),
      };
    });
    assert.ok(layout.pageWidth <= layout.viewportWidth, JSON.stringify(layout));
    assert.ok(layout.lines > 1 && layout.textFits, JSON.stringify(layout));
    await inventory.screenshot({ path: join(evidence, 'two-sessions-narrow.png'), style: 'nextjs-portal { display: none; }' });
    await writeFile(join(evidence, 'provider-layout.json'), JSON.stringify({ provider, ...layout }, null, 2) + '\n');
    await page.setViewportSize(desktop);
    events.push('At 390px both sessions remain visible and the full provider label wraps inside its inventory card.');

    await page.getByRole('button', { name: 'Sign out' }).click();
    await signIn('developer');
    await expect(page.getByRole('main').getByRole('alert')).toHaveText('Agent activity requires a PM or orchestrator grant.');
    await expect(row('running-worker')).toHaveCount(0);
    assert.equal((await page.request.get(fixture.dashboard + browserPath)).status(), 403);
    events.push('Missing credentials return 401, developers return 403 without retained PM data, and the orchestrator can read only its permitted activity.');
  }

  await writeFile(join(evidence, 'check.json'), JSON.stringify({ scenario, events, activity }, null, 2) + '\n');
} finally {
  await browser.close();
}
