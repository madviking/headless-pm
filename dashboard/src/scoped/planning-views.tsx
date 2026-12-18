import { useEffect, useMemo, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Label } from '@/components/ui/label';
import { scopedDashboard, ScopedRequestError, type PlanningTransition, type ScopedProject, type ScopedRole, type ScopedTaskPlan } from './client';
import { planningDraft } from './planning-drafts';
import { taskDetailHref } from './task-links';

const responsibilityLabel: Record<ScopedRole, string> = {
  pm: 'PM',
  developer: 'Developer',
  qa: 'QA',
  orchestrator: 'Orchestrator',
};

export function ScopedProjectView({ project, responsibilities }: {
  project: ScopedProject;
  responsibilities: ScopedRole[];
}) {
  return (
    <section className="space-y-3 rounded-lg border p-5" aria-labelledby="project-heading">
      <h2 id="project-heading" className="text-lg font-semibold">Project settings</h2>
      <dl className="grid gap-3 text-sm sm:grid-cols-3">
        <div><dt className="font-medium">Granted responsibility</dt>
          <dd>{responsibilities.map((role) => responsibilityLabel[role]).join(', ')}</dd></div>
        <div><dt className="font-medium">Model capability matching</dt>
          <dd>{project.model_capability_enabled ? 'On' : 'Off'}</dd></div>
        <div><dt className="font-medium">Proof required at release</dt>
          <dd>{project.proofs_enabled ? 'On' : 'Off'}</dd></div>
      </dl>
    </section>
  );
}

const actionLabel: Record<PlanningTransition, string> = {
  release: 'Release for dispatch',
  block: 'Block task',
  unblock: 'Unblock task',
};

const actionConfirmation: Record<PlanningTransition, string> = {
  release: 'Task released for orchestrator dispatch.',
  block: 'Task blocked.',
  unblock: 'Blocker cleared.',
};

export function ScopedTaskView({ initialPlan, project, scope, draftKey, onAccessFailure }: {
  initialPlan: ScopedTaskPlan;
  project: ScopedProject;
  scope: string;
  draftKey?: string;
  onAccessFailure: (failure: ScopedRequestError) => void;
}) {
  const [plan, setPlan] = useState(initialPlan);
  const draft = useMemo(() => planningDraft(scope, initialPlan.task_id, draftKey), [scope, initialPlan.task_id, draftKey]);
  const [notes, setNotes] = useState('');
  const [restoring, setRestoring] = useState(true);
  const [busy, setBusy] = useState(false);
  const [stale, setStale] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const pending = useRef<AbortController | null>(null);

  useEffect(() => {
    let active = true;
    void draft.read().then((restored) => {
      if (active) {
        setNotes(restored);
        setRestoring(false);
      }
    });
    return () => {
      active = false;
      pending.current?.abort();
    };
  }, [draft]);

  function saveNotes(value: string) {
    setNotes(value);
    void draft.write(value);
  }

  async function updatePlan(action?: PlanningTransition) {
    if (pending.current) return;
    if (action && (stale || plan.revision === null || !notes.trim() || !plan.allowed_actions.includes(action))) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setMessage('');
    setError('');
    let accepted = false;
    try {
      if (action && plan.revision !== null) {
        await scopedDashboard.applyPlanningAction(plan.task_id, action, {
          scope, revision: plan.revision, notes,
        }, controller.signal);
        if (controller.signal.aborted) return;
        accepted = true;
        saveNotes('');
        setMessage(actionConfirmation[action]);
      }
      const current = await scopedDashboard.getPlan(plan.task_id, controller.signal, scope);
      if (controller.signal.aborted) return;
      setPlan(current);
      setStale(false);
      if (!action) setMessage('Plan refreshed.');
    } catch (failure) {
      if (controller.signal.aborted) return;
      if (failure instanceof ScopedRequestError &&
          (failure.status === 401 || failure.status === 403 || failure.sessionChanged)) {
        onAccessFailure(failure);
        return;
      }
      setStale(true);
      setError(!accepted && action && failure instanceof ScopedRequestError && failure.status === 409
        ? failure.message
        : accepted || !action ? 'Current plan unavailable. Refresh to confirm the latest state.'
        : 'Save could not be confirmed. Refresh the plan before sending your notes.');
    } finally {
      pending.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  return (
    <section className="space-y-4 rounded-lg border p-5" aria-labelledby="plan-heading">
      <div>
        <h2 id="plan-heading" className="text-lg font-semibold">Task {plan.task_id} plan</h2>
        <p className="break-words">{plan.title}</p>
        <p className="text-sm text-muted-foreground">
          Status {plan.status.replaceAll('_', ' ')}
          {plan.priority !== null && ` · Priority ${plan.priority}`}
          {plan.revision !== null && ` · Revision ${plan.revision}`}
        </p>
        {plan.revision === null && <p>No v2 plan has been saved for this task.</p>}
        {plan.blocker && <p className="break-words">Blocker — {plan.blocker}</p>}
        {!!plan.prerequisites?.length && <p>Prerequisites {plan.prerequisites.join(', ')}</p>}
      </div>
      <div className="space-y-3 rounded-md border p-4">
        <h3 className="font-medium">Planning actions</h3>
        {stale && <p className="text-sm">Showing the last confirmed plan.</p>}
        {!stale && !plan.allowed_actions.length && <p className="text-sm">No planning actions available.</p>}
        {(notes || (!stale && plan.allowed_actions.length > 0)) && <div className="space-y-2">
          <Label htmlFor="planning-notes">Action notes</Label>
          <textarea id="planning-notes" rows={3} maxLength={4000} value={notes} disabled={busy || restoring}
            className="w-full rounded-md border bg-background px-3 py-2 text-sm focus-visible:outline-ring"
            onChange={(event) => saveNotes(event.target.value)} />
        </div>}
        <div className="flex flex-wrap items-center gap-2">
          {!stale && plan.allowed_actions.map((action) => (
            <Button key={action} type="button" disabled={busy || !notes.trim()} onClick={() => updatePlan(action)}>
              {actionLabel[action]}
            </Button>
          ))}
          <Button type="button" variant="outline" disabled={busy || restoring} onClick={() => updatePlan()}>Refresh plan</Button>
          {notes && <Button type="button" variant="ghost" disabled={busy} onClick={() => saveNotes('')}>Clear draft</Button>}
          <a className="text-sm underline" href={taskDetailHref(plan.task_id)}>Open task history</a>
        </div>
        {busy && <p role="status">Checking plan…</p>}
        {message && <p role="status">{message}</p>}
        {error && <p role="alert">{error}</p>}
      </div>
      <div className="space-y-1">
        <h3 className="font-medium">Versioned instructions</h3>
        {plan.instructions.length === 0 && <p>No instruction versions recorded for this task.</p>}
        {plan.instructions.map(({ responsibility, version, text }) => (
          <div key={responsibility}>
            <h4 className="text-sm font-medium">{responsibilityLabel[responsibility]} · Version {version}</h4>
            <p className="whitespace-pre-wrap break-words">{text}</p>
          </div>
        ))}
      </div>
      <div className="space-y-1">
        <h3 className="font-medium">Model requirements</h3>
        <p className="text-sm text-muted-foreground">
          {project.model_capability_enabled
            ? 'Matching applies the saved requirements.'
            : 'Matching is off. Saved requirements are shown for reference.'}
        </p>
        <dl className="text-sm">
          {(['developer', 'qa'] as const).map((role) => {
            const requirement = plan.model_requirements?.[role];
            return (
              <div key={role} className="py-1">
                <dt className="font-medium">{responsibilityLabel[role]}</dt>
                <dd className="break-words">
                  {requirement
                    ? `Minimum capability ${requirement.minimum_capability} · Reasoning effort ${requirement.reasoning_effort}`
                    : 'No requirement recorded.'}
                </dd>
              </div>
            );
          })}
        </dl>
      </div>
      <div className="space-y-1">
        <h3 className="font-medium">Proof request</h3>
        <p className="text-sm text-muted-foreground">
          {project.proofs_enabled ? 'Required for release.' : 'Optional for release.'}
        </p>
        <p className="whitespace-pre-wrap break-words">{plan.proof_request ?? 'No proof request recorded.'}</p>
      </div>
    </section>
  );
}
