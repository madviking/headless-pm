'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { scopedDashboard, ScopedRequestError } from './client';
import type { ScopedDashboardHealth, ScopedHealthIssue, ScopedHealthSource } from './health';
import { taskDetailHref } from './task-links';

import { blockedTaskCount, fresh, serviceObservationStatus, sourceAvailability, STALE_OBSERVATION } from './freshness';

const readiness = {
  idle: ['Idle', 'No work is released.'],
  ready: ['Work can proceed', 'At least one released assignment can be dispatched.'],
  active: ['Work in progress', 'Current work is held by a worker or reserved for launch.'],
  blocked: ['Work is blocked', 'A blocking issue needs attention before released work can proceed.'],
  waiting: ['Work is waiting', 'Released work is waiting for capacity or recovery.'],
} as const;

const issueTitles: Record<string, string> = {
  expired_ownership: 'Expired ownership',
  missing_worker_lease: 'Missing worker lease',
  no_independent_reviewer: 'Independent reviewer unavailable',
  no_developer: 'Developer unavailable',
  plan_blocked: 'Task plan blocked',
  legacy_lock: 'Legacy lock still held',
  missing_stage_context: 'Missing stage context',
  unverified_prerequisite: 'Prerequisite verification missing',
  stale_inventory: 'Orchestrator inventory expired',
  missing_inventory: 'Orchestrator inventory missing',
  no_launchable_models: 'Launchable models missing',
  incompatible_model: 'No compatible model',
  session_reconciliation_required: 'Session recovery required',
  no_advertised_capacity: 'No advertised capacity',
};

const issueTitle = (issue: ScopedHealthIssue) => issueTitles[issue.code] ?? 'Workflow issue';
const issueKey = (issue: ScopedHealthIssue, tasks = issue.task_ids) =>
  JSON.stringify([issue.code, issue.assignment_id, tasks]);
const ownershipIssue = ({ code }: ScopedHealthIssue) => code === 'expired_ownership' || code === 'missing_worker_lease';

type ViewState = {
  snapshot: ScopedDashboardHealth | null;
  checkedAt: number;
  phase: 'loading' | 'refreshing' | 'current' | 'failed';
  failure?: 'permission' | 'sign-in' | 'stale' | 'unavailable';
  responseStatus?: number;
  cleared?: ScopedHealthIssue[];
};

function Timestamp({ value }: { value: string }) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? 'Unknown' : (
    <time dateTime={value}>{date.toISOString().slice(0, 19).replace('T', ' ')} UTC</time>
  );
}

function Source({ name, source, checkedAt, historical, missing = false }: {
  name: string;
  source: ScopedHealthSource;
  checkedAt: number;
  historical: boolean;
  missing?: boolean;
}) {
  const status = missing && source.status === 'available' ? 'Signal missing' : sourceAvailability(source, checkedAt);
  return (
    <li className="space-y-1">
      <p className="font-medium">{name} · {historical && status === 'Available' ? 'Last reported available' : status}</p>
      <p className="text-sm text-muted-foreground">Observed <Timestamp value={source.observed_at} /></p>
      {status === STALE_OBSERVATION && <p className="text-sm">Operator · Refresh to confirm this source.</p>}
      {status === 'Signal missing' && <p className="text-sm">Operator · Check the source and refresh.</p>}
      {source.reason && <p className="text-sm">{source.reason}</p>}
      {source.next_step && <p className="text-sm">Operator · {source.next_step}</p>}
    </li>
  );
}

function WorkflowIssue({ issue, index, assignments, canonical }: {
  issue: ScopedHealthIssue;
  index: number;
  assignments: NonNullable<ScopedDashboardHealth['workflow']>['assignments'];
  canonical: boolean;
}) {
  const source = new URLSearchParams({ view: 'health' });
  if (canonical) source.set('entry', 'health');
  const role = issue.responsible_role === 'pm' ? 'PM' : 'Orchestrator';
  const assignment = assignments.find(({ assignment_id }) => assignment_id === issue.assignment_id);
  return (
    <li className="min-w-0 space-y-3 rounded-lg border p-4" id={`health-issue-${index}`} tabIndex={-1}>
      <div>
        <h3 className="font-semibold">{issueTitle(issue)}</h3>
        <p>{issue.reason}</p>
      </div>
      <div className="space-y-1 text-sm text-muted-foreground">
        <p>Observed <Timestamp value={issue.observed_at} /></p>
        <p>Evidence time {issue.evidence_at ? <Timestamp value={issue.evidence_at} /> : 'not recorded'}</p>
        {issue.assignment_id && <p className="break-all">Assignment {issue.assignment_id}</p>}
        {assignment?.state === 'unknown' && <p>Worker expiry unknown</p>}
        {issue.sessions.map((session) => <p className="break-words [overflow-wrap:anywhere]"
          key={`${session.orchestrator_id}/${session.session_id}`}>
          Orchestrator #{session.orchestrator_id} · Session {session.session_id} · Inventory refreshed{' '}
          <Timestamp value={session.refreshed_at} />
        </p>)}
        {issue.model_requirement && <p>
          Required capability {issue.model_requirement.minimum_capability} · Effort {issue.model_requirement.reasoning_effort}
        </p>}
      </div>
      <p className="text-sm"><strong>{role}</strong> · {issue.next_step}</p>
      <ul className="flex flex-wrap gap-x-4 gap-y-2 text-sm" aria-label="Affected tasks">
        {issue.task_ids.map((task) => <li key={task}>
          <a className="underline underline-offset-4" href={taskDetailHref(task, {
            source, execution: assignment?.task_id === task ? assignment.execution_id : null,
          })}>Open task #{task}{assignment?.task_id === task ? ' assignment' : ''}</a>
        </li>)}
      </ul>
    </li>
  );
}

function ServiceObservations({ services, registry, checkedAt }: {
  services: ScopedDashboardHealth['services'];
  registry: ScopedHealthSource;
  checkedAt: number;
}) {
  if (registry.status === 'unavailable') return null;
  if (!services?.length) return <p className="text-sm">No service observations are recorded. Operator · Check service registration if a signal is expected.</p>;
  return (
    <ul className="grid gap-3 sm:grid-cols-2" aria-label="Registered service observations">
      {services.map((service) => {
        const status = serviceObservationStatus(service, checkedAt);
        return <li className="min-w-0 space-y-1 rounded-lg border p-4" key={service.name}>
          <h3 className="font-semibold [overflow-wrap:anywhere]">{service.name}</h3>
          <p className="font-medium">{status}</p>
          <p className="text-sm text-muted-foreground">
            Observed <Timestamp value={service.observed_at} /> · {service.source}
          </p>
          {status !== 'Reported up' && <p className="text-sm">
            Task impact unknown. Operator · Check the service and its heartbeat or ping.
          </p>}
        </li>;
      })}
    </ul>
  );
}

export function HealthView({ canonical }: { canonical: boolean }) {
  const [state, setState] = useState<ViewState>({ snapshot: null, checkedAt: 0, phase: 'loading' });
  const pending = useRef<AbortController | null>(null);
  const refresh = useCallback(async () => {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setState((previous) => ({
      ...previous, phase: previous.snapshot ? 'refreshing' : 'loading', cleared: undefined,
    }));
    try {
      const snapshot = await scopedDashboard.getHealth(controller.signal);
      const checkedAt = Date.now();
      if (controller.signal.aborted) return;
      setState((previous) => {
        const recordedAt = Date.parse(snapshot.observed_at);
        if (!fresh(snapshot.observed_at, checkedAt) ||
          (previous.snapshot && recordedAt < Date.parse(previous.snapshot.observed_at))) {
          return { ...previous, checkedAt, phase: 'failed', failure: 'stale' };
        }
        const issues = new Set(snapshot.workflow?.issues.flatMap((issue) =>
          issue.task_ids.map((task) => issueKey(issue, [task]))));
        const cleared = snapshot.api.status === 'available' && snapshot.workflow_data.status === 'available' &&
          fresh(snapshot.api.observed_at, checkedAt) && fresh(snapshot.workflow_data.observed_at, checkedAt) && snapshot.workflow
          ? previous.snapshot?.workflow?.issues.flatMap((issue) => {
            const tasks = issue.task_ids.filter((task) => !issues.has(issueKey(issue, [task])));
            return tasks.length ? [{ ...issue, task_ids: tasks }] : [];
          }) : undefined;
        return { snapshot, checkedAt, phase: 'current', cleared };
      });
    } catch (error) {
      if (controller.signal.aborted) return;
      const status = error instanceof ScopedRequestError ? error.status : null;
      const failure = status === 401 ? 'sign-in' : status === 403 ? 'permission' : 'unavailable';
      const checkedAt = Date.now();
      setState((previous) => ({
        snapshot: status === 401 || status === 403 ? null : previous.snapshot,
        checkedAt, phase: 'failed', failure, responseStatus: status ?? undefined,
      }));
    }
  }, []);

  useEffect(() => {
    void refresh();
    return () => pending.current?.abort();
  }, [refresh]);

  const { snapshot, checkedAt, phase, failure, responseStatus, cleared } = state;
  const followedSummary = useRef(false);
  useEffect(() => {
    if (!snapshot || followedSummary.current) return;
    const target = location.hash.slice(1);
    if (['health-assignments', 'health-services'].includes(target)) document.getElementById(target)?.focus();
    followedSummary.current = true;
  }, [snapshot]);
  const workflow = snapshot?.workflow;
  const workflowCurrent = phase === 'current' && snapshot && workflow &&
    sourceAvailability(snapshot.api, checkedAt) === 'Available' && sourceAvailability(snapshot.workflow_data, checkedAt) === 'Available';
  const summary = workflowCurrent ? readiness[workflow.state] : null;
  const issues = workflow?.issues ?? [];
  const urgent = issues.find(ownershipIssue) ?? issues[0];
  const issueLink = urgent ? <a className="underline underline-offset-4" href={`#health-issue-${issues.indexOf(urgent)}`}>
    {issueTitle(urgent)}
  </a> : null;
  const registryCurrent = Boolean(snapshot && sourceAvailability(snapshot.service_registry, checkedAt) === 'Available' && snapshot.services);
  const badService = snapshot?.services?.find((service) =>
    serviceObservationStatus(service, checkedAt) !== 'Reported up');
  const serviceAttention = registryCurrent ? badService || !snapshot?.services?.length : true;
  const loading = phase === 'loading' || phase === 'refreshing';
  const failureText = failure === 'permission' ? 'Access denied. System Health requires the PM grant.'
    : failure === 'sign-in' ? 'Sign-in required. The credential is missing or expired.'
    : failure === 'stale' ? 'Refresh failed. The response is stale or its timestamp could not be verified.'
    : 'Refresh failed. The dashboard could not reach the health API.';
  return (
    <div className="space-y-6">
      <section className="space-y-3 rounded-xl border bg-card p-5" aria-labelledby="health-readiness">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <h2 className="text-xl font-semibold" id="health-readiness">
              {summary?.[0] ?? (phase === 'loading' ? 'Checking workflow readiness' : 'Workflow readiness unconfirmed')}
            </h2>
            {summary && <p>{summary[1]}</p>}
          </div>
          <Button type="button" onClick={() => { if (!loading) void refresh(); }} aria-disabled={loading}
            className="aria-disabled:opacity-50">Refresh health</Button>
        </div>
        {phase === 'failed' && <div role="alert" className="space-y-1">
          <p className="font-medium">{failureText}</p>
          <p className="text-sm text-muted-foreground">
            Checked <Timestamp value={new Date(checkedAt).toISOString()} />{responseStatus && ` · HTTP ${responseStatus}`}
          </p>
          {(failure === 'unavailable' || failure === 'stale') && <p className="text-sm">
            Operator · {failure === 'unavailable' ? 'Check the API connection and refresh.' : 'Check the source timestamp and refresh.'}
          </p>}
        </div>}
        {phase === 'failed' && failure === 'sign-in' && <a className="underline" href={canonical ? '/health' : '/scoped?view=health'}>Check sign-in</a>}
        {loading && <p role="status">{phase === 'loading' ? 'Loading health diagnostics…' : 'Refreshing health diagnostics…'}</p>}
        {phase === 'current' && snapshot && <p role="status" className="text-sm text-muted-foreground">
          {workflowCurrent && registryCurrent ? 'Health refreshed.' : 'Health refreshed with incomplete signals.'}{' '}
          Observed <Timestamp value={snapshot.observed_at} />.
        </p>}
        {phase !== 'current' && snapshot && <p className="text-sm">
          Last confirmed read <Timestamp value={snapshot.observed_at} />. Current status is unconfirmed.
        </p>}
        {phase === 'current' && !workflowCurrent && <p>Most urgent issue · <a className="underline" href="#health-sources">Workflow signal unavailable</a></p>}
        {workflowCurrent && (issueLink || serviceAttention) && <p className="break-words [overflow-wrap:anywhere]">
          Most urgent issue · {issueLink ?? <a className="underline" href="#health-services">
            {badService ? `Check ${badService.name}` : 'Service availability unconfirmed'}
          </a>}
        </p>}
        {cleared && cleared.length > 0 && <p role="status" className="text-sm">
          Cleared since the last check · {cleared.map((issue) =>
            `${issueTitle(issue)} on ${issue.task_ids.map((id) => `task #${id}`).join(', ')}`).join(' · ')}.
        </p>}
      </section>
      {snapshot && <>
        <section className="space-y-4" aria-labelledby="health-assignments">
          <h2 className="text-lg font-semibold" id="health-assignments" tabIndex={-1}>Stalled assignments</h2>
          {workflowCurrent && <p className="text-sm text-muted-foreground">
            {workflow.ready} ready · {workflow.active} active · {workflow.waiting} waiting · {blockedTaskCount(workflow)} blocked
            {(workflow.planned_blocked ?? 0) > 0 && ` (${workflow.planned_blocked} before release)`}
          </p>}
          {issues.length ? <ul className="space-y-3">{issues.map((issue, index) =>
            <WorkflowIssue key={issueKey(issue)} issue={issue} index={index} assignments={workflow?.assignments ?? []} canonical={canonical} />)}
          </ul> : <p>{workflow ? 'No stalled assignments in this snapshot.' : 'Stalled assignments could not be verified.'}</p>}
        </section>
        <div className="grid gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
          <section className="min-w-0 space-y-3 rounded-lg border p-4" aria-labelledby="health-sources">
            <h2 className="text-lg font-semibold" id="health-sources" tabIndex={-1}>Data freshness</h2>
            <p className="text-sm text-muted-foreground">Observations older than five minutes need confirmation.</p>
            <ul className="space-y-3">
              <Source name="Workflow data" source={snapshot.workflow_data} checkedAt={checkedAt} historical={phase !== 'current'} missing={!workflow} />
              <Source name="Service registry" source={snapshot.service_registry} checkedAt={checkedAt} historical={phase !== 'current'} missing={!snapshot.services} />
            </ul>
          </section>
          <section className="min-w-0 space-y-3 rounded-lg border p-4" aria-labelledby="health-services">
            <h2 className="text-lg font-semibold" id="health-services" tabIndex={-1}>Service availability</h2>
            <ul><Source name="Scoped API" source={snapshot.api} checkedAt={checkedAt} historical={phase !== 'current'} /></ul>
            {snapshot.service_registry.status === 'unavailable' && <p className="text-sm">Service availability could not be verified.</p>}
            <ServiceObservations services={snapshot.services} registry={snapshot.service_registry} checkedAt={checkedAt} />
          </section>
        </div>
      </>}
    </div>
  );
}
