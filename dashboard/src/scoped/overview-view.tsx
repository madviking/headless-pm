'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { EpicProgressCard } from '@/components/epics/epic-progress-card';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { TaskStatus } from '@/lib/types';
import { scopedDashboard, ScopedRequestError } from './client';
import { blockedTaskCount, fresh, serviceObservationStatus, sourceAvailability, STALE_OBSERVATION } from './freshness';
import { taskDetailHref } from './task-links';

function Summary({ title, value, href, description }: {
  title: string;
  value: number | string;
  href: string;
  description?: string;
}) {
  return <Card>
    <CardHeader className="pb-2">
      <CardTitle className="text-base"><a className="underline underline-offset-4" href={href}>{title}</a></CardTitle>
    </CardHeader>
    <CardContent>
      <p className={typeof value === 'number' ? 'text-2xl font-bold' : 'text-sm font-medium'}>{value}</p>
      {description && <p className="text-sm text-muted-foreground">{description}</p>}
    </CardContent>
  </Card>;
}

type Source<T> = { data: T; status: 'Available' } | { data: null; status: string };

function readSource<T>(result: PromiseSettledResult<T>, checkedAt: number, observedAt?: (data: T) => string): Source<T> {
  if (result.status === 'rejected') {
    const denied = result.reason instanceof ScopedRequestError && result.reason.status === 403;
    return { data: null, status: denied ? 'Access denied' : 'Unavailable' };
  }
  return !observedAt || fresh(observedAt(result.value), checkedAt) ? { data: result.value, status: 'Available' }
    : { data: null, status: STALE_OBSERVATION };
}

async function readOverview(signal: AbortSignal) {
  const results = await Promise.allSettled([
    scopedDashboard.getBoardSummary(signal), scopedDashboard.getAgentActivity(signal, 1),
    scopedDashboard.getModelPerformance(signal), scopedDashboard.getHealth(signal),
  ]);
  for (const result of results) {
    if (result.status === 'rejected' && result.reason instanceof ScopedRequestError &&
        (result.reason.status === 401 || result.reason.sessionChanged)) throw result.reason;
  }
  const checkedAt = Date.now();
  const timestamp = (data: { observed_at: string }) => data.observed_at;
  return {
    board: readSource(results[0], checkedAt, timestamp), activity: readSource(results[1], checkedAt, timestamp),
    analytics: readSource(results[2], checkedAt), health: readSource(results[3], checkedAt, timestamp), checkedAt,
  };
}

export function OverviewView({ project, onAccessFailure }: { project: string; onAccessFailure: () => void }) {
  const [snapshot, setSnapshot] = useState<Awaited<ReturnType<typeof readOverview>> | null>(null);
  const [failed, setFailed] = useState(false);
  const pending = useRef<AbortController | null>(null);
  const refresh = useCallback(async () => {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setSnapshot(null);
    setFailed(false);
    try {
      const result = await readOverview(controller.signal);
      if (!controller.signal.aborted) setSnapshot(result);
    } catch (error) {
      if (controller.signal.aborted) return;
      if (error instanceof ScopedRequestError) onAccessFailure();
      else setFailed(true);
    }
  }, [onAccessFailure]);

  useEffect(() => {
    void refresh();
    return () => pending.current?.abort();
  }, [refresh]);

  const board = snapshot?.board.data;
  const activity = snapshot?.activity.data;
  const health = snapshot?.health.data;
  const checkedAt = snapshot?.checkedAt ?? 0;
  const apiStatus = health ? sourceAvailability(health.api, checkedAt) : snapshot?.health.status;
  const workflowStatus = health && apiStatus === 'Available'
    ? sourceAvailability(health.workflow_data, checkedAt) : apiStatus;
  const registryStatus = health && apiStatus === 'Available'
    ? sourceAvailability(health.service_registry, checkedAt) : apiStatus;
  const workflow = workflowStatus === 'Available' ? health?.workflow : null;
  const services = registryStatus === 'Available' ? health?.services : null;
  const serviceStates = services?.map((service) => serviceObservationStatus(service, checkedAt));
  const staleServices = serviceStates?.filter((status) => status === STALE_OBSERVATION).length ?? 0;
  const reportedUp = serviceStates?.filter((status) => status === 'Reported up').length ?? 0;
  const committed = board?.tasks.filter(({ status }) => status === TaskStatus.Committed).length;

  return <div className="space-y-6">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <p className="text-muted-foreground">{project}</p>
      <Button type="button" variant="outline" disabled={!snapshot && !failed} onClick={() => void refresh()}>Refresh overview</Button>
    </div>
    {!snapshot && (failed ? <p role="alert">Overview could not be refreshed.</p> : <p role="status">Reading project summaries…</p>)}
    {snapshot && <>
      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4" aria-label="Project counts">
        <Summary title="Total tasks" value={board?.tasks.length ?? snapshot.board.status} href="/tasks" />
        <Summary title="Verified tasks" value={snapshot.analytics.data?.verified_task_costs.length ?? snapshot.analytics.status}
          href="/analytics?scope=verified" description="Latest submission independently approved" />
        <Summary title="Committed tasks" value={committed ?? snapshot.board.status} href="/tasks?status=committed"
          description="Tasks with committed status" />
        <Summary title="Blocked tasks" value={workflow ? blockedTaskCount(workflow) : workflowStatus === 'Available' ? 'Signal missing' : workflowStatus ?? 'Unavailable'}
          href="/health#health-assignments" description="Recorded plan and workflow blockers" />
        <Summary title="Historical registrations" value={board?.registrations.length ?? snapshot.board.status} href="/agents?list=registrations"
          description="Legacy agent registration records" />
        <Summary title="Running workers" value={activity?.counts.active_claims ?? snapshot.activity.status} href="/agents?state=claimed"
          description="Workers with a current claimed assignment" />
        <Summary title="Service observations" value={services?.length ?? (registryStatus === 'Available' ? 'Signal missing' : registryStatus ?? 'Unavailable')}
          href="/health#health-services" description={serviceStates ? `${reportedUp} reported up${staleServices ? ` · ${staleServices} ${STALE_OBSERVATION.toLowerCase()}${staleServices === 1 ? '' : 's'}` : ''}` : undefined} />
      </section>
      <div className="grid gap-6 lg:grid-cols-3">
        <section className="space-y-4 lg:col-span-2" aria-labelledby="overview-epics">
          <h2 className="text-xl font-semibold" id="overview-epics">Active Epics</h2>
          {board?.epics.length ? <div className="grid gap-4 sm:grid-cols-2">
            {board.epics.map((epic) => <EpicProgressCard key={epic.id} epic={epic} completionLabel="Committed" />)}
          </div> : <p>{board ? 'No epics created yet.' : snapshot.board.status}</p>}
        </section>
        <section className="space-y-4" aria-labelledby="overview-activity">
          <h2 className="text-xl font-semibold" id="overview-activity">Recent Activity</h2>
          {board?.tasks.length ? <ul className="space-y-3 rounded-lg border p-4">
            {board.tasks.slice(0, 5).map((task) => <li className="min-w-0 break-words" key={task.id}>
              <a className="underline underline-offset-2" href={taskDetailHref(task.id)}>{task.title}</a>
              <p className="text-sm text-muted-foreground">{task.status.replaceAll('_', ' ')}</p>
            </li>)}
          </ul> : <p>{board ? 'No recent task activity.' : snapshot.board.status}</p>}
        </section>
      </div>
    </>}
  </div>;
}
