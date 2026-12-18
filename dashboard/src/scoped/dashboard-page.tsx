'use client';

import Link from 'next/link';
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import {
  scopedDashboard, ScopedRequestError, type ScopedAgentActivity, type ScopedBoardSummary, type ScopedIdentity, type ScopedProject, type ScopedTaskPlan,
} from '@/scoped/client';
import { OverviewView } from '@/scoped/overview-view';
import { RegistrationView, ScopedTasksView } from '@/scoped/board-summary-views';
import { fresh, STALE_OBSERVATION } from '@/scoped/freshness';
import { AgentActivityView } from '@/scoped/agent-activity-view';
import { HealthView } from '@/scoped/health-view';
import { ModelPerformanceView } from '@/scoped/model-performance-view';
import type { ScopedModelPerformance } from '@/scoped/model-performance';
import { reconcilePlanningDrafts, removeLegacyPlanningDrafts } from '@/scoped/planning-drafts';
import { ScopedProjectView, ScopedTaskView } from '@/scoped/planning-views';
import { RunTraceView } from '@/scoped/run-trace-view';
import type { ScopedTaskDetail } from '@/scoped/task-detail';
import { TaskDetailView } from '@/scoped/task-detail-view';
import { positiveId, readTaskLink, taskDetailHref } from '@/scoped/task-links';

export function ScopedDashboard({ canonicalAgents = false, canonicalAnalytics = false, canonicalHealth = false,
  canonicalOverview = false, canonicalTasks = false }: {
  canonicalAgents?: boolean;
  canonicalAnalytics?: boolean;
  canonicalHealth?: boolean;
  canonicalOverview?: boolean;
  canonicalTasks?: boolean;
}) {
  const [identity, setIdentity] = useState<ScopedIdentity | null>(null);
  const [project, setProject] = useState<ScopedProject | null>(null);
  const [plan, setPlan] = useState<ScopedTaskPlan | null>(null);
  const [board, setBoard] = useState<ScopedBoardSummary | null>(null);
  const [detail, setDetail] = useState<ScopedTaskDetail | null>(null);
  const [activity, setActivity] = useState<ScopedAgentActivity | null>(null);
  const [performance, setPerformance] = useState<ScopedModelPerformance | null>(null);
  const [query, setQuery] = useState(() => new URLSearchParams());
  const [taskId, setTaskId] = useState('');
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState('');
  const pending = useRef<AbortController | null>(null);
  const changes = useRef<BroadcastChannel | null>(null);
  const operatorRef = useRef<ScopedIdentity | null>(null);
  const credentialInput = useRef<HTMLInputElement | null>(null);
  function selectedView(selection: URLSearchParams) {
    if (canonicalOverview) return 'overview';
    if (canonicalTasks) return 'tasks';
    return canonicalAgents ? 'agents' : canonicalAnalytics ? 'analytics' : canonicalHealth ? 'health' : selection.get('view');
  }
  const view = selectedView(query);
  const agents = view === 'agents';
  const analytics = view === 'analytics';
  const health = view === 'health';
  const overview = view === 'overview';
  const tasks = view === 'tasks';
  const registrations = agents && query.get('list') === 'registrations';
  const taskLookup = !agents && !analytics && !health && !overview && !tasks;
  const traceRun = agents || analytics ? query.get('traceRun') : null;

  const setOperator = useCallback((operator: ScopedIdentity | null) => {
    reconcilePlanningDrafts(operator?.draft_key ? operator.draft_scope : undefined);
    operatorRef.current = operator;
    setIdentity(operator);
  }, []);

  const loseOverviewAccess = useCallback(() => {
    setOperator(null);
    setProject(null);
    changes.current?.postMessage('changed');
  }, [setOperator]);

  function losePlanningAccess(failure: ScopedRequestError, notify: boolean) {
    reconcilePlanningDrafts();
    setPlan(null);
    if (failure.status === 401 || failure.sessionChanged) {
      setOperator(null);
      setProject(null);
    }
    if (notify) changes.current?.postMessage('planning-access-lost');
  }

  async function loadPlan(id: number, signal: AbortSignal, operator: ScopedIdentity | null, notify: boolean) {
    try {
      const restored = await scopedDashboard.getPlan(id, signal, operator?.draft_scope);
      if (!signal.aborted) setPlan(restored);
    } catch (failure) {
      if (!signal.aborted && failure instanceof ScopedRequestError &&
          (failure.status === 403 || failure.sessionChanged)) losePlanningAccess(failure, notify);
      throw failure;
    }
  }

  async function loadActivity(signal: AbortSignal) {
    try {
      const next = await scopedDashboard.getAgentActivity(signal, 100);
      if (!signal.aborted) {
        if (!fresh(next.observed_at, Date.now())) {
          setError(STALE_OBSERVATION);
          return;
        }
        setQuery(new URLSearchParams(location.search));
        setActivity(next);
      }
    } catch (failure) {
      if (!(failure instanceof ScopedRequestError && failure.status === 403)) throw failure;
      if (!signal.aborted) setError('Agent activity requires a PM or orchestrator grant.');
    }
  }

  async function loadProject(operator: ScopedIdentity, signal: AbortSignal) {
    const selection = new URLSearchParams(location.search);
    const view = selectedView(selection);
    if (view === 'health') return;
    const result = await scopedDashboard.getProject(signal);
    if (signal.aborted) return;
    setProject(result);
    const id = positiveId(selection.get('task'));
    const showAgents = view === 'agents';
    if (view === 'overview') return;
    if (view === 'tasks' || (showAgents && selection.get('list') === 'registrations')) {
      if (!operator.responsibilities.includes('pm')) {
        setError('Project task and registration records require the PM grant.');
        return;
      }
      const summary = await scopedDashboard.getBoardSummary(signal);
      if (signal.aborted) return;
      if (fresh(summary.observed_at, Date.now())) setBoard(summary);
      else setError(STALE_OBSERVATION);
      return;
    }
    const showAnalytics = view === 'analytics';
    if (showAnalytics || (showAgents && selection.get('traceRun'))) {
      if (selection.get('traceRun') && !operator.responsibilities.includes('pm')) {
        setError('Run trace requires the PM grant.');
        return;
      }
      const metrics = await scopedDashboard.getModelPerformance(signal);
      if (!signal.aborted) {
        setQuery(new URLSearchParams(location.search));
        setPerformance(metrics);
      }
    } else if (showAgents) {
      await loadActivity(signal);
    } else if (id && selection.get('detail') === '1') {
      const restored = await scopedDashboard.getTaskDetail(id, signal);
      if (!signal.aborted) setDetail(restored);
    } else if (id && operator.responsibilities.includes('pm')) {
      await loadPlan(id, signal, operator, false);
    }
  }

  function run(action: (signal: AbortSignal) => Promise<void>) {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setPlan(null);
    setDetail(null);
    setBoard(null);
    setActivity(null);
    setPerformance(null);
    setError('');
    setBusy(true);
    action(controller.signal).catch((failure: unknown) => {
      if (controller.signal.aborted) return;
      if (failure instanceof ScopedRequestError && failure.status === 401) {
        losePlanningAccess(failure, true);
      }
      setError(failure instanceof ScopedRequestError ? failure.message : 'Dashboard connection failed.');
    }).finally(() => {
      if (!controller.signal.aborted) setBusy(false);
    });
  }

  useEffect(() => {
    const selection = new URLSearchParams(location.search);
    setTaskId(selection.get('task') ?? '');
    setQuery(selection);
    function refreshIdentity() {
      setIdentity(null);
      setProject(null);
      run(async (signal) => {
        try {
          const operator = await scopedDashboard.getIdentity(signal);
          if (signal.aborted) return;
          setOperator(operator);
          await loadProject(operator, signal);
        } catch (failure) {
          if (signal.aborted) return;
          if (failure instanceof ScopedRequestError && (failure.status === 401 || failure.status === 403)) {
            setOperator(null);
            setProject(null);
            if (failure.status === 401) return;
          }
          throw failure;
        }
      });
    }
    function onPageShow(event: PageTransitionEvent) {
      if (event.persisted) refreshIdentity();
    }

    let visibilityCheck: AbortController | undefined;
    async function checkVisibleSession() {
      if (document.visibilityState !== 'visible' || !operatorRef.current) return;
      visibilityCheck?.abort();
      const controller = new AbortController();
      visibilityCheck = controller;
      const prior = operatorRef.current;
      try {
        const operator = await scopedDashboard.getIdentity(controller.signal);
        if (!controller.signal.aborted && operatorRef.current === prior &&
            (operator.draft_scope !== prior.draft_scope || operator.draft_key !== prior.draft_key)) {
          setOperator(operator);
          changes.current?.postMessage('changed');
          refreshIdentity();
        }
      } catch (failure) {
        if (!controller.signal.aborted && operatorRef.current === prior && failure instanceof ScopedRequestError &&
            (failure.status === 401 || failure.status === 403)) {
          losePlanningAccess(failure, true);
          refreshIdentity();
        }
      }
    }

    removeLegacyPlanningDrafts();
    const channel = typeof BroadcastChannel === 'undefined' ? null : new BroadcastChannel('headless-pm-dashboard-session');
    changes.current = channel;
    if (channel) {
      channel.onmessage = ({ data }) => {
        if (data === 'planning-access-lost') reconcilePlanningDrafts();
        refreshIdentity();
      };
    }
    document.addEventListener('visibilitychange', checkVisibleSession);
    window.addEventListener('pageshow', onPageShow);
    refreshIdentity();
    return () => {
      pending.current?.abort();
      visibilityCheck?.abort();
      channel?.close();
      changes.current = null;
      document.removeEventListener('visibilitychange', checkVisibleSession);
      window.removeEventListener('pageshow', onPageShow);
    };
  // The canonical route chooses its view for the lifetime of the page.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [canonicalAgents, canonicalAnalytics, canonicalHealth, canonicalOverview, canonicalTasks]);

  function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const credential = credentialInput.current?.value.trim();
    event.currentTarget.reset();
    if (!credential) return;
    run(async (signal) => {
      let operator;
      try {
        operator = await scopedDashboard.signIn(credential, signal);
      } catch (failure) {
        if (!signal.aborted && failure instanceof ScopedRequestError) {
          setOperator(null);
          changes.current?.postMessage('changed');
        }
        throw failure;
      }
      if (!signal.aborted) {
        setOperator(operator);
        changes.current?.postMessage('changed');
        await loadProject(operator, signal);
      }
    });
  }

  function signOut() {
    run(async (signal) => {
      await scopedDashboard.signOut();
      if (!signal.aborted) {
        setOperator(null);
        setProject(null);
        changes.current?.postMessage('changed');
      }
    });
  }

  function readPlan(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const id = Number(taskId);
    if (!Number.isSafeInteger(id) || id <= 0) return;
    const url = new URL(location.href);
    url.search = new URLSearchParams({ task: String(id) }).toString();
    setQuery(url.searchParams);
    window.history.replaceState(window.history.state, '', url);
    run(async (signal) => {
      await loadPlan(id, signal, identity, identity?.responsibilities.includes('pm') ?? false);
    });
  }

  function readDetail() {
    const id = positiveId(taskId);
    if (!id) return;
    const url = new URL(taskDetailHref(id), location.origin);
    window.history.replaceState(window.history.state, '', url);
    setQuery(url.searchParams);
    run(async (signal) => {
      const result = await scopedDashboard.getTaskDetail(id, signal);
      if (!signal.aborted) setDetail(result);
    });
  }

  return (
    <main className={`container mx-auto space-y-6 px-4 py-8 ${agents || analytics || health || overview || tasks ? 'max-w-5xl' : 'max-w-2xl'}`}>
      <h1 className="text-3xl font-bold">{overview ? 'Project Overview' : tasks ? 'Tasks' : health ? 'System Health' : analytics ? 'Analytics' : agents ? 'Agents' : project?.name ?? 'Headless PM dashboard'}</h1>
      {identity ? (
        <>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p>
              Signed in as <strong>{identity.name}</strong>
            </p>
            <div className="flex flex-wrap items-center gap-3">
              {!overview && <Link className="text-sm underline" href="/" prefetch={false}>Overview</Link>}
              {!tasks && <a className="text-sm underline" href="/tasks">Tasks</a>}
              {!agents && <a className="text-sm underline" href="/agents">Agents</a>}
              {!analytics && <a className="text-sm underline" href="/analytics">Analytics</a>}
              {!health && <a className="text-sm underline" href="/health">System Health</a>}
              <Button type="button" variant="outline" onClick={signOut} disabled={busy}>Sign out</Button>
            </div>
          </div>
          {taskLookup && project && <ScopedProjectView project={project} responsibilities={identity.responsibilities} />}
          {taskLookup && <form onSubmit={readPlan} className="space-y-3 rounded-lg border p-5">
            <h2 className="text-lg font-semibold">Tasks</h2>
            <p className="text-sm text-muted-foreground">
              {identity.responsibilities.includes('pm')
                ? 'Open a task plan to see its available planning actions.'
                : 'Viewing task plans and making planning changes require the PM grant.'}
            </p>
            <Label htmlFor="task">Task ID</Label>
            <Input id="task" name="task" type="number" min="1" step="1" required
              value={taskId} onChange={(event) => setTaskId(event.target.value)} />
            <div className="flex flex-wrap gap-2">
              <Button type="submit" disabled={busy}>Read task plan</Button>
              <Button type="button" variant="outline" disabled={busy || !positiveId(taskId)}
                onClick={readDetail}>View task history</Button>
            </div>
          </form>}
        </>
      ) : (
        <form onSubmit={signIn} className="space-y-3 rounded-lg border p-5" autoComplete="off">
          {health && <p>Workflow readiness is unconfirmed. System Health requires a scoped PM sign-in.</p>}
          <Label htmlFor="credential">Scoped v2 credential</Label>
          <Input id="credential" ref={credentialInput} type="password" autoComplete="off"
            maxLength={104} required disabled={busy} />
          <Button type="submit" disabled={busy}>Sign in</Button>
        </form>
      )}
      {busy && <p role="status">Connecting…</p>}
      {error && <p role="alert" className="text-red-700">{error}</p>}
      {identity && overview && project && !busy && (identity.responsibilities.includes('pm')
        ? <OverviewView project={project.name} onAccessFailure={loseOverviewAccess} />
        : <p>Project Overview requires the PM grant.</p>)}
      {identity && board && tasks && <ScopedTasksView tasks={board.tasks} query={query} />}
      {identity && board && registrations && <RegistrationView registrations={board.registrations} canonical={canonicalAgents} />}
      {identity && health && <HealthView canonical={canonicalHealth} />}
      {identity && activity && agents && <AgentActivityView activity={activity} query={query} canonical={canonicalAgents}
        canReadTask={identity.responsibilities.includes('pm')} busy={busy} refresh={() => run(loadActivity)} />}
      {identity && agents && !registrations && !traceRun && error && <Button type="button" variant="outline" onClick={() => run(loadActivity)}
        disabled={busy}>Retry activity</Button>}
      {identity && performance && traceRun && (agents || analytics) && project &&
        <RunTraceView performance={performance} run={traceRun} project={project.name} query={query}
          view={agents ? 'agents' : 'analytics'} canonical={agents ? canonicalAgents : canonicalAnalytics} />}
      {identity && performance && analytics && !traceRun &&
        <ModelPerformanceView performance={performance} query={query} canonical={canonicalAnalytics} />}
      {identity && (analytics || traceRun) && error && (!traceRun || identity.responsibilities.includes('pm')) &&
        <Button type="button" variant="outline" onClick={() => run((signal) => loadProject(identity, signal))}
          disabled={busy}>{traceRun ? 'Retry run trace' : 'Retry analytics'}</Button>}
      {detail && <TaskDetailView detail={detail} query={query} target={readTaskLink(query)} />}
      {plan && project && identity && <ScopedTaskView key={`${identity.draft_scope}:${plan.task_id}`}
        initialPlan={plan} project={project} scope={identity.draft_scope} draftKey={identity.draft_key}
        onAccessFailure={(failure) => {
          losePlanningAccess(failure, true);
          setError(failure.message);
        }} />}
    </main>
  );
}
