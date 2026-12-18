import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { chromium, expect } from '@playwright/test';

const input = [];
for await (const chunk of process.stdin) input.push(chunk);
const { product, baseline, case: scenario, evidence } = JSON.parse(Buffer.concat(input));
const browser = await chromium.launch({ executablePath: process.env.DASHBOARD_CHROMIUM_PATH });
const context = await browser.newContext({ viewport: { width: 1200, height: 900 } });
const page = await context.newPage();
const screenshot = (name) => page.screenshot({ path: join(evidence, `${name}.png`), fullPage: true,
  style: 'nextjs-portal { visibility: hidden }' });
const heading = (name) => page.getByRole('heading', { name, exact: true });
const links = [];

async function signIn(origin, role) {
  const response = await page.request.post(`${origin}/api/scoped/session`, {
    headers: { Origin: origin }, data: { credential: product.keys[role] },
  });
  assert.equal(response.status(), 200);
}

async function source(path) {
  const response = await page.request.get(product.dashboard + '/api/scoped/' + path);
  assert.equal(response.status(), 200);
  assert.match(response.headers()['cache-control'], /no-store/);
  return response.json();
}

const summary = (name) => page.getByRole('region', { name: 'Project counts' }).getByRole('link', { name, exact: true });
const summaryCard = (name) => summary(name).locator('xpath=ancestor::div[@data-slot="card"]');
async function overview() {
  await page.goto(`${product.dashboard}/`);
  await expect(heading('Project Overview')).toBeVisible();
  await expect(summary('Total tasks')).toBeVisible();
}

async function follow(name, pathname, validate) {
  await overview();
  const link = summary(name);
  await link.focus();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(product.dashboard + pathname);
  await validate();
  await screenshot(name.toLowerCase().replaceAll(' ', '-'));
  links.push({ name, pathname });
}

try {
  if (scenario === 'legacy') {
    await page.goto(`${product.dashboard}/health`);
    const keyField = page.getByLabel('Legacy v1 API key');
    try {
      await expect(keyField).toBeEnabled({ timeout: 5000 });
    } catch (error) {
      if (await keyField.isEnabled()) throw error;
      console.log('Cold development page did not hydrate. Reloading the direct Health page before sign-in.');
      await page.reload();
      await expect(keyField).toBeEnabled();
    }
    await keyField.fill(product.keys.legacy);
    await page.getByRole('button', { name: 'Connect' }).click();
    await expect(heading('Fixture running service')).toBeVisible();
    await screenshot('legacy-direct-health');
    await page.getByRole('link', { name: 'Overview', exact: true }).click();
    await expect(heading('Project Overview')).toBeVisible();
    await expect(page.getByRole('link', { name: 'Registered Agents' })).toBeVisible();
    await expect(page.getByText('Tasks with committed status')).toBeVisible();
    await expect(page.getByText('+12%')).toHaveCount(0);
    await screenshot('legacy-overview');
    await page.getByRole('link', { name: 'Completed', exact: true }).click();
    await expect(heading('Task Management')).toBeVisible();
    await expect(page.getByText('Recorded committed task', { exact: true })).toBeVisible();
    await expect(page.getByText('Scoped fixture task', { exact: true })).toHaveCount(0);
    await screenshot('legacy-committed');
    await page.getByRole('link', { name: 'Overview', exact: true }).click();
    await page.getByRole('link', { name: 'Registered Agents' }).click();
    await expect(heading('Agent Activity')).toBeVisible();
    await expect(page.getByText('Tasks with committed status')).toBeVisible();
    await screenshot('legacy-agents');
    await page.getByRole('link', { name: 'Overview', exact: true }).click();
    await page.getByRole('link', { name: 'Services', exact: true }).click();
    await expect(heading('Fixture running service')).toBeVisible();
    await screenshot('legacy-health');
  } else {
    await signIn(baseline, 'pm');
    await page.goto(baseline + '/');
    await expect(page).toHaveURL(baseline + '/scoped');
    await expect(page.getByText('Fixture pm', { exact: true })).toBeVisible();
    await expect(heading('Disposable dashboard project')).toBeVisible();
    await expect(page.getByRole('button', { name: 'Read task plan' })).toBeEnabled();
    await screenshot('before-overview');
    await signIn(product.dashboard, 'pm');
    await overview();
    const [board, activity, analytics, health] = await Promise.all([
      source('board-summary'), source('agent-activity'), source('model-performance'), source('health'),
    ]);
    const blocked = health.workflow.blocked + health.workflow.planned_blocked;
    const committed = board.tasks.filter((task) => task.status === 'committed').map((task) => task.id);
    const verified = analytics.verified_task_costs.map((task) => task.task_id);
    const busy = scenario === 'busy';
    const partial = scenario === 'partial';
    assert.deepEqual(committed, [product.older_task]);
    assert.deepEqual(verified, [product.task]);
    assert.equal(board.tasks.find((task) => task.id === product.task).status, 'qa_done');
    assert.equal(board.tasks.length, busy ? 5 : 2);
    assert.equal(board.registrations.length, busy ? 121 : 1);
    assert.equal(activity.counts.active_claims, busy ? 1 : 0);
    assert.equal(blocked, busy ? 1 : 0);
    assert.equal(health.workflow.state, busy ? 'active' : 'idle');
    assert.equal(health.services?.length ?? null, partial ? null : busy ? 2 : 1);
    const counts = {
      'Total tasks': board.tasks.length, 'Verified tasks': verified.length, 'Committed tasks': committed.length,
      'Blocked tasks': blocked, 'Historical registrations': board.registrations.length,
      'Running workers': activity.counts.active_claims, 'Service observations': health.services?.length ?? 'Unavailable',
    };
    for (const [name, value] of Object.entries(counts)) {
      await expect(summaryCard(name).getByText(String(value), { exact: true })).toBeVisible();
    }
    await expect(heading('Active Epics')).toBeVisible();
    await expect(heading('Recent Activity')).toBeVisible();
    if (busy) await expect(summaryCard('Service observations')).toContainText('1 stale observation');
    await screenshot('after-overview');
    await follow('Total tasks', '/tasks', async () => {
      await expect(page.getByText(`${counts['Total tasks']} of ${counts['Total tasks']} tasks`)).toBeVisible();
      await expect(page.getByRole('link', { name: /Scoped fixture task/ })).toBeVisible();
    });
    await follow('Committed tasks', '/tasks?status=committed', async () => {
      await expect(page.getByLabel('Status')).toHaveValue('committed');
      await expect(page.getByRole('link', { name: /Recorded committed task/ })).toBeVisible();
      await expect(page.getByRole('link', { name: /Scoped fixture task/ })).toHaveCount(0);
    });
    await follow('Verified tasks', '/analytics?scope=verified', async () => {
      await expect(heading('Verified tasks')).toBeVisible();
      await expect(page.getByRole('link', { name: new RegExp(`Task #${product.task} · Approved submission`) })).toBeVisible();
      await expect(page.getByRole('link', { name: new RegExp(`Task #${product.older_task} · Approved submission`) })).toHaveCount(0);
    });
    await follow('Historical registrations', '/agents?list=registrations', async () => {
      await expect(page.getByText(`${counts['Historical registrations']} legacy agent registration records`)).toBeVisible();
    });
    await follow('Running workers', '/agents?state=claimed', async () => {
      await expect(page.getByLabel('State')).toHaveValue('claimed');
      const metric = page.getByLabel('Activity counts').locator('div').filter({ hasText: 'Running workers' });
      await expect(metric.locator('dd')).toHaveText(String(counts['Running workers']));
      if (!busy) await expect(heading('Idle')).toBeVisible();
      else await expect(page.getByText('1 matching · 2 of 2 assignments in this snapshot')).toBeVisible();
    });
    await follow('Blocked tasks', '/health#health-assignments', async () => {
      await expect(heading('Stalled assignments')).toBeFocused();
      await expect(page.getByText(new RegExp(` · ${blocked} blocked`))).toBeVisible();
      if (busy) await expect(heading('Task plan blocked')).toBeVisible();
      else await expect(heading('Idle')).toBeVisible();
    });
    await follow('Service observations', '/health#health-services', async () => {
      await expect(heading('Service availability')).toBeFocused();
      if (partial) await expect(page.getByText('Service availability could not be verified.')).toBeVisible();
      else await expect(heading('Fixture running service')).toBeVisible();
      if (busy) await expect(page.getByText('Stale observation', { exact: true })).toBeVisible();
    });
    if (busy) {
      await page.route('**/api/scoped/agent-activity?limit=*', async (route) => {
        const response = await route.fetch();
        const payload = await response.json();
        await route.fulfill({ response, json: { ...payload, observed_at: '2021-01-01T00:00:00Z' } });
      });
      await overview();
      await expect(summaryCard('Running workers')).toContainText('Stale observation');
      await summary('Running workers').click();
      await expect(page.getByRole('alert').getByText('Stale observation')).toBeVisible();
      await screenshot('stale-agents');
      await page.unroute('**/api/scoped/agent-activity?limit=*');
      await page.route('**/api/scoped/health', async (route) => {
        const response = await route.fetch();
        const payload = await response.json();
        payload.workflow_data.observed_at = '2021-01-01T00:00:00Z';
        await route.fulfill({ response, json: payload });
      });
      await overview();
      await expect(summaryCard('Blocked tasks')).toContainText('Stale observation');
      await summary('Blocked tasks').click();
      await expect(page.getByText('Workflow data · Stale observation')).toBeVisible();
      await expect(page.getByText(/ · 1 blocked/)).toHaveCount(0);
      await screenshot('stale-workflow');
      await page.unroute('**/api/scoped/health');
      await page.setViewportSize({ width: 390, height: 844 });
      await overview();
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
      await screenshot('after-overview-narrow');
      await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible();
      await page.getByRole('button', { name: 'Sign out' }).click();
      await expect(page.getByLabel('Scoped v2 credential')).toBeEnabled();
      await expect(summary('Historical registrations')).toHaveCount(0);
      await signIn(product.dashboard, 'developer');
      await page.reload();
      await expect(page.getByText('Project Overview requires the PM grant.')).toBeVisible();
      const denied = await page.request.get(product.dashboard + '/api/scoped/board-summary');
      assert.equal(denied.status(), 403);
    }
    await writeFile(join(evidence, 'counts.json'), JSON.stringify({ scenario, counts, committed, verified, links,
      workerHolds: activity.counts, health: { state: health.workflow.state, released: health.workflow.released,
        blocked: health.workflow.blocked, plannedBlocked: health.workflow.planned_blocked,
        serviceSource: health.service_registry.status, services: health.services } }, null, 2));
  }
  console.log(`${scenario} overview, filtered links and source counts passed`);
} finally {
  await browser.close();
}
