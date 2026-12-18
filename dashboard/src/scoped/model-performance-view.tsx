'use client';

import { useState, type ReactNode } from 'react';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import type {
  ModelPerformanceAttempt, ModelPerformanceContribution, ModelPerformanceGroup, ScopedModelPerformance,
} from './model-performance';
import { decimalMicrounits, elapsed } from './performance-format';
import { dashboardViewHref, runTraceHref, taskDetailHref } from './task-links';

const fields = {
  model: 'Model', effort: 'Reasoning effort', role: 'Role', complexity: 'Complexity', date: 'Date (UTC)', run: 'Run',
} as const;
type Filter = keyof typeof fields;
type Filters = Record<Filter, string>;
const filterNames = Object.keys(fields) as Filter[];

const roleNames = { developer: 'Developer', qa: 'QA', pm: 'PM', orchestrator: 'Orchestrator' };
const number = new Intl.NumberFormat('en-US');

function readFilters(query: URLSearchParams): Filters {
  return {
    model: query.get('model') ?? '', effort: query.get('effort') ?? '', role: query.get('role') ?? '',
    complexity: query.get('complexity') ?? '', date: query.get('date') ?? '', run: query.get('run') ?? '',
  };
}

function groupValue(group: ModelPerformanceGroup, field: Filter) {
  switch (field) {
    case 'date': return group.date_utc;
    case 'run': return group.run_id;
    default: return group[field];
  }
}

function matches(group: ModelPerformanceGroup, filters: Filters) {
  return filterNames.every((field) => !filters[field] || filters[field] === groupValue(group, field));
}

function buckets<T>(rows: T[], keyOf: (row: T) => string) {
  const groups = new Map<string, T[]>();
  for (const row of rows) {
    const key = keyOf(row);
    const group = groups.get(key);
    if (group) group.push(row);
    else groups.set(key, [row]);
  }
  return groups;
}

function sum<T>(rows: T[], valueOf: (row: T) => number) {
  return rows.reduce((total, row) => total + valueOf(row), 0);
}

function Metric({ label, children }: { label: string; children: ReactNode }) {
  return <div className="min-w-0">
    <dt className="text-xs font-medium text-muted-foreground">{label}</dt>
    <dd className="break-words text-sm tabular-nums">{children}</dd>
  </div>;
}

function Coverage({ measured, final, count }: { measured: number; final: number; count: number }) {
  return <span className="block text-xs text-muted-foreground">
    {measured}/{count} measured{final !== measured && ` · ${final}/${count} final`}
  </span>;
}

function Measurement({ groups, field, label, count }: {
  groups: ModelPerformanceGroup[];
  field: 'duration_microseconds' | 'input_tokens' | 'output_tokens';
  label: string;
  count: number;
}) {
  const samples = groups.map((group) => group[field]);
  const measured = sum(samples, (sample) => sample.measured_count);
  const total = samples.reduce((value, sample) => value + BigInt(sample.total ?? '0'), BigInt(0));
  return <Metric label={label}>
    {measured ? (field === 'duration_microseconds' ? elapsed(total) : number.format(total)) : 'Unknown'}
    <Coverage measured={measured} final={sum(samples, (sample) => sample.finalized_count)} count={count} />
  </Metric>;
}

function Comparison({ groups, corrections }: { groups: ModelPerformanceGroup[]; corrections: number[] }) {
  const { model, provider, effort, role } = groups[0];
  const count = sum(groups, (group) => group.execution_ids.length);
  const verdicts = sum(groups, (group) => group.first_verdict_count);
  const rejections = sum(groups, (group) => group.first_rejections);
  const rework = sum(groups, (group) => group.rework_count);
  const pending = sum(groups, (group) => group.pending_review_count);
  const spend = buckets(groups.flatMap((group) => group.model_spend), (entry) => entry.currency);
  const measuredCost = sum(groups, (group) => group.cost_measured_count);
  return <article className="min-w-0 rounded-xl border">
    <header className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1 px-4 py-3">
      <div className="min-w-0">
        <h3 className="break-words font-semibold">{model ?? 'Unknown model'}</h3>
        <p className="break-words text-xs text-muted-foreground">
          {provider ?? 'Unknown provider'} · {effort ? `${effort} effort` : 'Unknown effort'} · {role ? roleNames[role] : 'Unknown role'}
        </p>
      </div>
      <span className="text-sm tabular-nums text-muted-foreground">{count} {count === 1 ? 'execution' : 'executions'}</span>
    </header>
    <dl className="grid gap-3 border-y bg-muted/40 px-4 py-3 min-[365px]:grid-cols-2 sm:grid-cols-3">
      <Metric label="First approvals">
        {verdicts ? `${sum(groups, (group) => group.first_approvals)}/${verdicts}` : 'No first verdicts'}
        {verdicts > 0 && <span className="block text-xs text-muted-foreground">{rejections} rejected</span>}
      </Metric>
      <Metric label="Corrections submitted">
        {rework}
        {[...buckets(corrections, String)].map(([actor, rows]) => <span key={actor} className="block text-xs text-muted-foreground">
          Contributor #{actor} · {rows.length}
        </span>)}
      </Metric>
      <Metric label="Awaiting review">{pending}</Metric>
    </dl>
    <dl className="grid gap-3 p-4 min-[365px]:grid-cols-2">
      <Measurement groups={groups} field="duration_microseconds" label="Elapsed time" count={count} />
      <Metric label="Measured cost">
        {spend.size ? [...spend].map(([currency, entries]) => <span className="block" key={currency}>
          {currency} {decimalMicrounits(entries.reduce((total, entry) => total + BigInt(entry.amount_microunits), BigInt(0)))}
        </span>) : 'Unknown'}
        <Coverage measured={measuredCost} final={sum(groups, (group) => group.cost_finalized_count)} count={count} />
      </Metric>
      <Measurement groups={groups} field="input_tokens" label="Input tokens" count={count} />
      <Measurement groups={groups} field="output_tokens" label="Output tokens" count={count} />
    </dl>
  </article>;
}

function Reviews({ contributions }: { contributions: ModelPerformanceContribution[] }) {
  const rated = contributions.flatMap(({ review }) => review?.developer_rating == null ? [] : [{
    reviewer: review.reviewer_id, rating: review.developer_rating,
  }]);
  const verdictCount = contributions.filter(({ review }) => review !== null).length;
  return <section aria-labelledby="analytics-ratings" className="grid gap-4 sm:grid-cols-2">
    <div className="rounded-xl border p-4">
      <h2 id="analytics-ratings" className="font-semibold">Independent QA ratings</h2>
      <p className="mt-1 text-sm text-muted-foreground">{rated.length} of {verdictCount} verdicts scored · 1–5 scale</p>
      {!rated.length ? <p className="mt-3 text-sm">No ratings in this selection.</p>
        : <dl className="mt-3 space-y-3">
          {[...buckets(rated, ({ reviewer }) => String(reviewer))].map(([reviewer, rows]) =>
            <Metric key={reviewer} label={`Reviewer #${reviewer}`}>
              {(sum(rows, ({ rating }) => rating) / rows.length).toFixed(2)}/5 · {rows.length} rated
            </Metric>)}
        </dl>}
    </div>
    <div className="rounded-xl border p-4">
      <h2 className="font-semibold">Human satisfaction</h2>
      <p className="mt-1 text-sm text-muted-foreground">Unavailable · No explicit human feedback recorded.</p>
    </div>
  </section>;
}

function ContributionRow({ contribution, attempt, source, selected, canonical }: {
  contribution: ModelPerformanceContribution;
  attempt: ModelPerformanceAttempt;
  source: URLSearchParams;
  selected: boolean;
  canonical: boolean;
}) {
  const { submission_id: id, task_id: task, first_submission: first, review, revision } = contribution;
  const settings = selected ? attempt.selected : attempt.observed;
  const verdict = review?.verdict === 'approved' ? 'Approved' : review?.verdict === 'rejected' ? 'Rejected' : 'Awaiting review';
  const verdictStyle = review?.verdict === 'approved' ? 'border-emerald-500/60 bg-emerald-500/10'
    : review?.verdict === 'rejected' ? 'border-rose-500/60 bg-rose-500/10' : 'bg-muted';
  return <li id={`analytics-submission-${id}`} className="min-w-0 space-y-2 rounded-lg border p-4 text-sm">
    <div className="flex flex-wrap items-baseline justify-between gap-2">
      <a className="break-words font-semibold underline underline-offset-2"
        href={taskDetailHref(task, { execution: id, submission: id, source })}>
        Task #{task} · Submission #{id}
      </a>
      <span className={`rounded-md border px-2 py-0.5 text-xs font-medium ${verdictStyle}`}>{verdict}</span>
    </div>
    <p className="break-words">
      {first ? 'First submission' : 'Correction'} · Contributor #{attempt.actor_id} · {attempt.complexity ?? 'Unknown complexity'}
      {revision && <> · Revision {revision}</>}
    </p>
    <div className="space-y-1 break-words text-xs text-muted-foreground">
      <p>{settings.model ?? 'Unknown model'} · {settings.effort ? `${settings.effort} effort` : 'Unknown effort'} · Run {attempt.run_id}</p>
      <p>{review ? <>Reviewer #{review.reviewer_id} · {review.developer_rating == null ? 'Unscored' : `QA ${review.developer_rating}/5`}</>
        : 'No QA score yet'}</p>
    </div>
    {!source.has('run') && <a className="underline underline-offset-2"
      href={runTraceHref('analytics', source, canonical, attempt.run_id)}>Trace run<span className="sr-only">
        {' '}{attempt.run_id} · Submission #{id}
      </span></a>}
  </li>;
}

export function ModelPerformanceView({ performance, query, canonical }: {
  performance: ScopedModelPerformance;
  query: URLSearchParams;
  canonical: boolean;
}) {
  const [filters, setFilters] = useState(() => readFilters(query));
  const [selected, setSelected] = useState(query.get('settings') === 'selected');
  const { observed_groups, selected_groups, attempts, contributions } = performance;
  const attemptById = new Map(attempts.map((attempt) => [attempt.execution_id, attempt]));
  const selectedIds = new Set(attempts.filter(({ observation_phase, selected }) =>
    observation_phase === null && Object.values(selected).some((value) => value !== null),
  ).map(({ execution_id }) => execution_id));
  const pool = selected ? selected_groups.filter(({ execution_ids }) => execution_ids.some((id) => selectedIds.has(id)))
    : observed_groups;
  const groups = pool.filter((group) => matches(group, filters));
  const ids = new Set(groups.flatMap(({ execution_ids }) => selected
    ? execution_ids.filter((id) => selectedIds.has(id)) : execution_ids));
  const rows = contributions.filter(({ submission_id }) => ids.has(submission_id));
  const corrections = new Set(rows.filter(({ first_submission }) => !first_submission).map(({ submission_id }) => submission_id));
  const comparisons = buckets(groups, ({ provider, model, effort, role }) => JSON.stringify([provider, model, effort, role]));
  const orderedComparisons = [...comparisons].sort(([, [a]], [, [b]]) =>
    Number(a.model === null) - Number(b.model === null) || (a.model ?? '').localeCompare(b.model ?? ''));
  const source = params(filters, selected, new URLSearchParams({ view: 'analytics' }));
  if (canonical) source.set('entry', 'analytics');

  const projectAnalytics = new URLSearchParams({ view: 'analytics' });
  const verification = new URLSearchParams({ view: 'analytics', scope: 'verified' });
  if (canonical) verification.set('entry', 'analytics');
  if (query.get('scope') === 'verified') return <section className="space-y-4" aria-labelledby="verified-tasks">
    <h2 className="text-xl font-semibold" id="verified-tasks">Verified tasks</h2>
    <p>{performance.verified_task_costs.length} tasks with an independently approved latest submission.</p>
    <a className="inline-block text-sm underline" href={dashboardViewHref('analytics', projectAnalytics, canonical)}>View model performance</a>
    {performance.verified_task_costs.length ? <ul className="divide-y rounded-lg border">
      {performance.verified_task_costs.map((task) => <li className="p-3" key={task.task_id}>
        <a className="underline underline-offset-2" href={taskDetailHref(task.task_id, {
          execution: task.approval_execution_id, submission: task.approved_submission_id, source: verification,
        })}>Task #{task.task_id} · Approved submission #{task.approved_submission_id}</a>
      </li>)}
    </ul> : <p>No independently verified tasks.</p>}
  </section>;

  function params(next: Filters, nextSelected: boolean, value: URLSearchParams) {
    for (const field of filterNames) {
      if (next[field]) value.set(field, next[field]);
    }
    if (nextSelected) value.set('settings', 'selected');
    return value;
  }

  function update(next: Filters, nextSelected = selected) {
    const value = params(next, nextSelected, new URLSearchParams(canonical ? {} : { view: 'analytics' })).toString();
    window.history.replaceState(window.history.state, '', `${location.pathname}${value ? `?${value}` : ''}`);
    setFilters(next);
    setSelected(nextSelected);
  }

  return <div className="space-y-7">
    <section aria-labelledby="model-comparison" className="space-y-4">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="model-comparison" className="text-xl font-semibold">Model performance</h2>
          <p className="mt-1 text-sm text-muted-foreground">
            First-pass outcomes show first approvals over first verdicts. Follow a submission to its review and proof.
          </p>
          <a className="mt-2 inline-block text-sm underline" href={dashboardViewHref('analytics', verification, canonical)}>
            Verified tasks · {performance.verified_task_costs.length}
          </a>
        </div>
        <div role="group" aria-label="Model settings source" className="flex flex-wrap gap-2">
          <Button size="sm" type="button" aria-pressed={!selected} variant={selected ? 'outline' : 'default'}
            onClick={() => selected && update({ ...filters, model: '', effort: '' }, false)}>Observed results</Button>
          <Button size="sm" type="button" aria-pressed={selected} variant={selected ? 'default' : 'outline'}
            onClick={() => !selected && update({ ...filters, model: '', effort: '' }, true)}>Selected only</Button>
        </div>
      </header>
      <div role="group" aria-label="Filter model performance"
        className="grid grid-cols-2 gap-3 rounded-xl border p-4 sm:grid-cols-3 lg:grid-cols-6">
        {filterNames.map((field) => {
          const values = [...new Set(pool.flatMap((group) => groupValue(group, field) ?? []))].sort();
          if (filters[field] && !values.includes(filters[field])) values.push(filters[field]);
          return <div key={field} className="min-w-0 space-y-1">
            <Label htmlFor={`analytics-${field}`}>{fields[field]}</Label>
            <select id={`analytics-${field}`} value={filters[field]} title={filters[field] || undefined}
              onChange={(event) => update({ ...filters, [field]: event.target.value })}
              className="h-9 w-full min-w-0 truncate rounded-md border bg-background px-2 text-sm">
              <option value="">All</option>
              {values.map((value) => <option key={value} value={value}>
                {field === 'role' ? roleNames[value as keyof typeof roleNames] ?? value : value}
              </option>)}
            </select>
          </div>;
        })}
      </div>
      {filters.run && attempts.some(({ run_id }) => run_id === filters.run) &&
        <a className="inline-block text-sm font-medium underline underline-offset-2"
          href={runTraceHref('analytics', source, canonical, filters.run)}>Trace run {filters.run}</a>}
      <p aria-live="polite" className="text-sm text-muted-foreground">
        {ids.size} {ids.size === 1 ? 'execution' : 'executions'} · {rows.length} {rows.length === 1 ? 'submission' : 'submissions'}
        {selected ? ' with selected settings and no recorded observation'
          : ' · Samples can be small. Missing observations and measurements are shown as unknown.'}
      </p>
      {ids.size === 0 && <p className="rounded-xl border p-4 text-sm">No executions match these filters.</p>}
      {selected ? <ul className="grid gap-2 sm:grid-cols-2">
        {attempts.filter(({ execution_id }) => ids.has(execution_id)).map((attempt) => (
          <li key={attempt.execution_id} className="min-w-0 rounded-lg border p-3 text-sm">
            <p className="break-words font-medium">{attempt.selected.model ?? 'Unknown model'}</p>
            <p className="break-words text-xs text-muted-foreground">
              {attempt.selected.provider ?? 'Unknown provider'} · {attempt.selected.effort ?? 'Unknown effort'} · Run {attempt.run_id}
            </p>
            {attempt.task_id && <a className="underline" href={taskDetailHref(attempt.task_id, {
              execution: attempt.execution_id, source,
            })}>Execution #{attempt.execution_id} · Task #{attempt.task_id}</a>}
          </li>
        ))}
      </ul> : <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {orderedComparisons.map(([key, group]) => <Comparison key={key} groups={group}
          corrections={group.flatMap(({ execution_ids }) => execution_ids.flatMap((id) => {
            const attempt = attemptById.get(id);
            return corrections.has(id) && attempt ? [attempt.actor_id] : [];
          }))} />)}
      </div>}
    </section>
    <Reviews contributions={rows} />
    <section aria-labelledby="analytics-contributions" className="space-y-3">
      <h2 id="analytics-contributions" className="text-lg font-semibold">Contributions and proof</h2>
      {rows.length ? <ul className="grid gap-3 sm:grid-cols-2">
        {rows.map((contribution) => {
          const attempt = attemptById.get(contribution.submission_id);
          return attempt && <ContributionRow key={contribution.submission_id} contribution={contribution}
            attempt={attempt} source={source} selected={selected} canonical={canonical} />;
        })}
      </ul> : <p className="text-sm text-muted-foreground">No submissions match these filters.</p>}
    </section>
  </div>;
}
