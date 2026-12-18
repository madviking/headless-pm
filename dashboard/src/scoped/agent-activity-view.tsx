'use client';

import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type { ScopedAgentActivity, ScopedAttemptActivity, ScopedSessionActivity } from './client';
import { runTraceHref, taskDetailHref } from './task-links';

const stateLabels = {
  claimed: 'Running',
  reserved: 'Waiting for claim',
  expired: 'Ownership expired',
  interrupted: 'Interrupted',
  submitted: 'Submitted',
  approved: 'Approved',
  rejected: 'Rejected',
  blocked: 'Blocked',
  finished: 'Finished',
  unknown: 'Unknown state',
};

function attemptState(attempt: ScopedAttemptActivity): keyof typeof stateLabels {
  if (attempt.state !== 'finished') return attempt.state;
  if (attempt.execution_state === 'lost_child' || attempt.execution_state === 'lost_launch') return 'interrupted';
  if (attempt.verdict) return attempt.verdict;
  const state = attempt.execution_state;
  return state === 'submitted' || state === 'blocked' ? state : 'finished';
}

function timestamp(date: string | null) {
  return date ? <time dateTime={date}>{new Date(date).toLocaleString()}</time> : 'Unknown';
}

function duration(start: string | null, end: string | null) {
  if (!start || !end) return 'Unknown';
  const seconds = Math.floor((Date.parse(end) - Date.parse(start)) / 1000);
  if (!Number.isFinite(seconds) || seconds < 0) return 'Unknown';
  const minutes = Math.floor(seconds / 60);
  if (minutes >= 60) return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
  return minutes ? `${minutes}m ${seconds % 60}s` : `${seconds}s`;
}

function Value({ label, children }: { label: string; children: ReactNode }) {
  return <div className="min-w-0">
    <dt className="text-sm text-muted-foreground">{label}</dt>
    <dd className="break-words text-sm">{children}</dd>
  </div>;
}

function Inventory({ session, observed }: { session: ScopedSessionActivity; observed: string }) {
  return <li className="min-w-0 rounded-lg border p-4">
    <h3 className="break-words font-medium">Orchestrator #{session.orchestrator_id} · {session.session_id}</h3>
    <dl className="mt-3 grid gap-3 sm:grid-cols-3">
      <Value label="Capacity">{session.available_slots} of {session.advertised_slots} slots available</Value>
      <Value label="Inventory age">{duration(session.refreshed_at, observed)}</Value>
      <Value label="Expires">{timestamp(session.expires_at)}</Value>
    </dl>
    <details className="mt-3 text-sm">
      <summary className="cursor-pointer break-words rounded-sm font-medium">Advertised models · {session.provider}</summary>
      {session.models.length ? <ul className="mt-2 list-disc space-y-1 break-words pl-5">
        {session.models.map((model) => <li key={model.model_id}>
          {model.model_id} · {model.capability} · {model.reasoning_efforts.join(', ') || 'Effort unknown'}
          {model.efforts_truncated && ' · More efforts omitted'}
        </li>)}
      </ul> : <p className="mt-2">No models advertised.</p>}
      {session.models_truncated && <p className="mt-2">Additional models omitted from this snapshot.</p>}
    </details>
  </li>;
}

function handoff(attempt: ScopedAttemptActivity) {
  switch (attemptState(attempt)) {
    case 'claimed': return attempt.responsibility === 'qa'
      ? 'Waiting for the reviewer’s verdict.'
      : 'Waiting for worker progress or a submission.';
    case 'reserved': return 'Waiting for the intended worker to claim the assignment.';
    case 'expired': return attempt.claimed_at
      ? 'The worker’s claim expired. Recovery is required.'
      : 'The reservation expired before a worker claimed it. Recovery is required.';
    case 'interrupted': return attempt.execution_state === 'lost_launch'
      ? 'The launch was lost before the worker claimed the assignment.'
      : 'The claimed worker was lost and the assignment was released.';
    case 'unknown': return 'The assignment’s progress or ownership could not be verified.';
    case 'submitted': return 'Waiting for an independent review to be recorded.';
    case 'approved': return 'Independent review approved the submission.';
    case 'rejected': return 'Independent review rejected the submission. A correction is required.';
    case 'blocked': return 'The worker reported a blocker. A PM decision is required.';
    default: return 'No further handoff is confirmed in this snapshot.';
  }
}

function progressLabel(kind: string) {
  const labels: Record<string, string> = {
    started_report: 'Started report', finished_report: 'Finished report',
    claimed: 'Claim recorded', reserved: 'Reservation recorded',
    lost_child: 'Worker loss recorded', lost_launch: 'Launch loss recorded',
    progress: 'Progress recorded', renew: 'Lease renewed', checkpoint: 'Checkpoint recorded',
    submitted: 'Submission recorded', approved: 'Approval recorded', rejected: 'Rejection recorded',
    blocked: 'Blocker recorded',
  };
  return labels[kind] ?? kind.replaceAll('_', ' ');
}

function AttemptSummary({ attempt, observed }: { attempt: ScopedAttemptActivity; observed: string }) {
  const end = attempt.finished_at ?? (attempt.state === 'expired' ? attempt.expires_at
    : attempt.state === 'claimed' || attempt.state === 'reserved' ? observed : null);
  return <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
    <Value label="Assignment">{attempt.assignment_id}</Value>
    <Value label="Elapsed at snapshot">{duration(attempt.claimed_at ?? attempt.reserved_at, end)}</Value>
    <Value label="Last confirmed progress">
      {attempt.last_progress_kind && <>{progressLabel(attempt.last_progress_kind)} · </>}
      {timestamp(attempt.last_progress_at)}
    </Value>
  </dl>;
}

function AttemptDetails({ attempt, replacement, observed, source, canReadTask, summaryShown, select }: {
  attempt: ScopedAttemptActivity;
  replacement?: ScopedAttemptActivity;
  observed: string;
  source: URLSearchParams;
  canReadTask: boolean;
  summaryShown: boolean;
  select: (attempt: ScopedAttemptActivity) => void;
}) {
  const review = attempt.independent_review_id;
  const submission = attempt.submission_id;
  return <div className="space-y-4 border-t px-4 py-4">
    {!summaryShown && <AttemptSummary attempt={attempt} observed={observed} />}
    <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
      <Value label={attempt.state === 'reserved' ? 'Intended worker' : 'Recorded worker'}>
        {attempt.actor_id === null ? 'Unknown' : `Identity #${attempt.actor_id}`}
      </Value>
      <Value label="Orchestrator">
        #{attempt.orchestrator_id} · {attempt.session_id ?? 'Session unknown'} · {attempt.session_state === 'expired'
          ? 'Inventory expired' : attempt.session_state === 'live' ? 'Inventory live' : 'Inventory unknown'}
      </Value>
      <Value label={attempt.state === 'expired' ? 'Expired at' : 'Ownership deadline'}>{timestamp(attempt.expires_at)}</Value>
    </dl>
    <dl className="grid gap-3 rounded-md bg-muted/50 p-3 sm:grid-cols-3">
      <Value label="Requested">Capability {attempt.requested_capability ?? 'Unknown'} · Effort {attempt.requested_effort ?? 'Unknown'}</Value>
      <Value label="Selected">
        Provider {attempt.selected_provider ?? 'Unknown'} · Model {attempt.selected_model ?? 'Unknown'} · Effort {attempt.selected_effort ?? 'Unknown'}
      </Value>
      <Value label="Observed">
        {attempt.observations.length ? attempt.observations.map((observation) => <span className="block" key={observation.phase}>
          {observation.phase} · Provider {observation.observed_provider ?? 'Unknown'} · Model {observation.observed_model ?? 'Unknown'}
          {' · '}Effort {observation.observed_effort ?? 'Unknown'}
        </span>) : 'No model or effort observation recorded.'}
      </Value>
    </dl>
    <div className="space-y-2 text-sm">
      {!summaryShown && <><h4 className="font-medium">Next handoff</h4><p>{handoff(attempt)}</p></>}
      {replacement && <p>
        <button type="button" className="rounded-sm font-medium underline" onClick={() => select(replacement)}>
          View replacement attempt {replacement.attempt}
        </button>
      </p>}
      {attemptState(attempt) === 'interrupted' && !replacement && <p>No replacement is visible in this snapshot.</p>}
      {review && <p>Independent review #{review} · {attempt.verdict}</p>}
      {canReadTask ? <div className="flex flex-wrap gap-x-5 gap-y-2">
        {submission && <a className="font-medium underline" href={taskDetailHref(attempt.task_id, {
          execution: review ?? attempt.execution_id, submission, source,
        })}>{review ? 'View independent review and proof' : 'View submission and proof'} · #{submission}</a>}
        {(!submission || attempt.responsibility === 'qa') && <a className="font-medium underline"
          href={taskDetailHref(attempt.task_id, { execution: attempt.execution_id, source })}>
          {attempt.execution_id ? `View execution #${attempt.execution_id}` : `View task #${attempt.task_id}`}
        </a>}
      </div> : <p className="text-muted-foreground">Task detail and proof require the PM grant.</p>}
    </div>
  </div>;
}

type Selection = { run: string; role: string; model: string; state: string; history: boolean; assignment: string };

function readSelection(query: URLSearchParams): Selection {
  return {
    run: query.get('run') ?? '', role: query.get('role') ?? '', model: query.get('model') ?? '',
    state: query.get('state') ?? '', history: query.get('list') === 'history',
    assignment: query.get('assignment') ?? '',
  };
}

function attemptsMatch(attempt: ScopedAttemptActivity, { run, role, model, state }: Selection) {
  const contains = (value: string | null, search: string) => value?.toLowerCase().includes(search.trim().toLowerCase());
  return (!run.trim() || contains(attempt.run_id, run))
    && (!role || attempt.responsibility === role)
    && (!state || attemptState(attempt) === state)
    && (!model.trim() || contains(attempt.selected_model, model)
      || attempt.observations.some(({ observed_model }) => contains(observed_model, model)));
}

const selectClass = 'h-9 w-full min-w-0 rounded-md border bg-background px-2 text-sm';
const stateClass: Partial<Record<keyof typeof stateLabels, string>> = {
  claimed: 'border-emerald-500/60 bg-emerald-500/10',
  approved: 'border-emerald-500/60 bg-emerald-500/10',
  expired: 'border-amber-500/60 bg-amber-500/10',
  interrupted: 'border-amber-500/60 bg-amber-500/10',
  rejected: 'border-rose-500/60 bg-rose-500/10',
};

export function AgentActivityView({ activity, query, canonical, canReadTask, busy, refresh }: {
  activity: ScopedAgentActivity;
  query: URLSearchParams;
  canonical: boolean;
  canReadTask: boolean;
  busy: boolean;
  refresh: () => void;
}) {
  const [selection, setSelection] = useState(() => readSelection(query));
  const selectedControl = useRef<HTMLButtonElement | null>(null);
  const { counts, holds, recent_attempts: history, observed_at: observed } = activity;
  const retained = selection.assignment ? [...history, ...holds].find(
    (attempt) => attempt.assignment_id === selection.assignment,
  ) : undefined;
  const showingHistory = retained ? history.includes(retained) : selection.history;
  const pool = showingHistory ? history : [
    ...holds.filter(({ state }) => state === 'claimed'),
    ...holds.filter(({ state }) => state === 'reserved'),
    ...holds.filter(({ state }) => state !== 'claimed' && state !== 'reserved'),
  ];
  const filtered = pool.filter((attempt) => attemptsMatch(attempt, selection));
  // A followed handoff and a returned proof keep their selected row even when the run filter excludes it.
  const selected = pool.find((attempt) => attempt.assignment_id === selection.assignment);
  const outsideFilters = selected && !filtered.includes(selected);
  const rows = outsideFilters ? [selected, ...filtered] : filtered;
  const source = new URLSearchParams({ view: 'agents' });
  if (canonical) source.set('entry', 'agents');
  if (showingHistory) source.set('list', 'history');
  for (const key of ['run', 'role', 'model', 'state', 'assignment'] as const) {
    if (selection[key]) source.set(key, selection[key]);
  }

  function update(change: Partial<Selection>) {
    const next = { ...selection, history: showingHistory, ...change };
    const nextQuery = new URLSearchParams(canonical ? {} : { view: 'agents' });
    if (next.history) nextQuery.set('list', 'history');
    for (const key of ['run', 'role', 'model', 'state', 'assignment'] as const) {
      if (next[key]) nextQuery.set(key, next[key]);
    }
    const search = nextQuery.toString();
    window.history.replaceState(window.history.state, '', `${location.pathname}${search ? `?${search}` : ''}`);
    setSelection(next);
  }

  function select(attempt: ScopedAttemptActivity) {
    update({ history: history.includes(attempt), assignment: attempt.assignment_id });
  }

  useEffect(() => {
    if (selection.assignment) selectedControl.current?.focus();
  }, [selection.assignment, showingHistory]);

  const idle = counts.active_claims + counts.reservations === 0;
  const outstanding = counts.expired_holds + counts.unknown_holds;
  const summary = !idle ? 'Work in progress' : outstanding ? 'Work needs attention' : 'Idle';
  const listTotal = showingHistory ? counts.finished_attempts + counts.unknown_attempts
    : counts.active_claims + counts.reservations + outstanding;

  return <div className="space-y-6">
    <section aria-labelledby="run-status" className="rounded-xl border p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id="run-status" className="text-xl font-semibold">{summary}</h2>
          <p className="mt-1 text-sm text-muted-foreground">Snapshot · {timestamp(observed)}</p>
        </div>
        <Button type="button" variant="outline" onClick={refresh} disabled={busy}>Refresh activity</Button>
      </div>
      <dl className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-4" aria-label="Activity counts">
        <Value label="Running workers">{counts.active_claims}</Value>
        <Value label="Waiting for claim">{counts.reservations}</Value>
        <Value label="Expired ownership">{counts.expired_holds}</Value>
        <Value label="Unknown ownership">{counts.unknown_holds}</Value>
      </dl>
      {idle && <p className="mt-3 text-sm">No active claims or reservations in this snapshot.</p>}
      {canReadTask && <a className="mt-3 inline-block text-sm underline" href={canonical ? '/agents?list=registrations' : '/scoped?view=agents&list=registrations'}>
        Historical registrations
      </a>}
    </section>

    <section aria-labelledby="orchestrators" className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="orchestrators" className="text-lg font-semibold">Orchestrator inventory</h2>
        <p className="text-sm text-muted-foreground">{counts.live_sessions} live · {counts.expired_sessions} expired</p>
      </div>
      {activity.capacity_state === 'unknown'
        ? <p className="rounded-lg border p-4 text-sm">Capacity is unknown because no current inventory is available.</p>
        : <ul className={`grid gap-3 ${activity.sessions.length > 1 ? 'lg:grid-cols-2' : ''}`}>
          {activity.sessions.map((session) => <Inventory
            key={`${session.orchestrator_id}/${session.session_id}`} session={session} observed={observed}
          />)}
        </ul>}
      {counts.live_sessions > activity.sessions.length && <p className="text-sm text-muted-foreground">
        Showing {activity.sessions.length} of {counts.live_sessions} live sessions.
      </p>}
    </section>

    <section aria-labelledby="assignments" className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id="assignments" className="text-lg font-semibold">Worker assignments</h2>
        <div className="flex flex-wrap gap-2" aria-label="Assignment views" role="group">
          <Button type="button" variant={showingHistory ? 'outline' : 'default'} aria-pressed={!showingHistory}
            onClick={() => update({ history: false, assignment: '' })}>Current work</Button>
          <Button type="button" variant={showingHistory ? 'default' : 'outline'} aria-pressed={showingHistory}
            onClick={() => update({ history: true, assignment: '' })}>Attempt history</Button>
        </div>
      </div>
      <div className="grid gap-3 rounded-lg border p-4 sm:grid-cols-2 lg:grid-cols-4" role="group" aria-label="Filter assignments">
        <div className="space-y-1">
          <Label htmlFor="agent-run">Run</Label>
          <Input id="agent-run" type="search" maxLength={128} value={selection.run}
            onChange={(event) => update({ run: event.target.value })} />
        </div>
        <div className="space-y-1">
          <Label htmlFor="agent-role">Role</Label>
          <select className={selectClass} id="agent-role" value={selection.role} onChange={(event) => update({ role: event.target.value })}>
            <option value="">All roles</option>
            <option value="developer">Developer</option>
            <option value="qa">QA</option>
          </select>
        </div>
        <div className="space-y-1">
          <Label htmlFor="agent-model">Model</Label>
          <Input id="agent-model" type="search" maxLength={255} value={selection.model}
            onChange={(event) => update({ model: event.target.value })} />
        </div>
        <div className="space-y-1">
          <Label htmlFor="agent-state">State</Label>
          <select className={selectClass} id="agent-state" value={selection.state} onChange={(event) => update({ state: event.target.value })}>
            <option value="">All states</option>
            {Object.entries(stateLabels).map(([state, label]) => <option key={state} value={state}>{label}</option>)}
          </select>
        </div>
      </div>
      <p className="text-sm text-muted-foreground" aria-live="polite">
        {filtered.length} matching · {pool.length} of {listTotal} assignments in this snapshot
      </p>
      {outsideFilters && <p className="text-sm text-muted-foreground">The selected assignment is outside the current filters.</p>}
      {selection.assignment && !selected && <p role="status">The selected assignment is unavailable in this snapshot.</p>}
      {!rows.length && <p className="rounded-lg border p-4 text-sm">
        {pool.length ? 'No assignments match these filters.' : showingHistory ? 'No historical attempts are available.' : 'No current assignments.'}
      </p>}
      <ul className="space-y-2">
        {rows.map((attempt) => {
          const open = selected === attempt;
          const state = attemptState(attempt);
          const number = attempt.attempt;
          const replacement = state === 'interrupted' && number !== null
            ? [...holds, ...history].find((candidate) => candidate.task_id === attempt.task_id
              && candidate.responsibility === attempt.responsibility && candidate.attempt === number + 1)
            : undefined;
          const id = `attempt-${attempt.assignment_id}`;
          return <li key={attempt.assignment_id} className="rounded-lg border">
            <h3>
              <button type="button" id={`${id}-toggle`} aria-expanded={open} aria-controls={open ? id : undefined}
                ref={open ? selectedControl : undefined} onClick={() => update({ assignment: open ? '' : attempt.assignment_id })}
                className="flex w-full flex-wrap items-start justify-between gap-x-3 gap-y-2 rounded-lg p-4 text-left hover:bg-muted/50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2">
                <span className="min-w-0">
                  <span className="block break-words font-medium">{attempt.run_id}</span>
                  <span className="block text-sm text-muted-foreground">
                    {attempt.responsibility === 'qa' ? 'QA' : attempt.responsibility === 'developer' ? 'Developer' : 'Role unknown'}
                    {attempt.stage === 'rework' && ' · Correction'} · Task #{attempt.task_id}
                    {' · '}Attempt {attempt.attempt ?? 'unknown'}
                  </span>
                </span>
                <span className={`rounded-md border px-2 py-0.5 text-sm ${stateClass[state] ?? ''}`}>{stateLabels[state]}</span>
              </button>
            </h3>
            {!showingHistory && <div className="space-y-3 px-4 pb-4">
              <AttemptSummary attempt={attempt} observed={observed} />
              <p className="text-sm"><span className="font-medium">Next handoff</span> · {handoff(attempt)}</p>
            </div>}
            {open && <div id={id} role="region" aria-labelledby={`${id}-toggle`}>
              <AttemptDetails attempt={attempt} replacement={replacement} observed={observed} source={source}
                canReadTask={canReadTask} summaryShown={!showingHistory} select={select} />
            </div>}
            {canReadTask && <div className="px-4 pb-3 text-sm">
              <a className="font-medium underline underline-offset-2"
                href={runTraceHref('agents', source, canonical, attempt.run_id)}>Trace run<span className="sr-only">
                  {' '}{attempt.run_id} · Task #{attempt.task_id}
                </span></a>
            </div>}
          </li>;
        })}
      </ul>
    </section>
  </div>;
}
