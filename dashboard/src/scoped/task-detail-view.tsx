import { useEffect, type ReactNode } from 'react';
import type { ScopedTaskDetail } from './task-detail';
import { readTaskLink, taskDetailHref } from './task-links';

const labels = { agents: 'Agents', analytics: 'Analytics', health: 'Health', tasks: 'Tasks' };

function Value({ label, children }: { label: string; children: ReactNode }) {
  return <div className="min-w-0">
    <dt className="text-muted-foreground">{label}</dt>
    <dd className="break-words">{children}</dd>
  </div>;
}

function Proof({ detail, id }: { detail: ScopedTaskDetail; id: number }) {
  const proof = detail.proofs[id];
  switch (proof?.state) {
    case 'file':
      return <a className="underline" target="_blank" rel="noopener noreferrer"
        href={`/api/scoped/tasks/${detail.task_id}/submissions/${id}/proof`}>Open proof file</a>;
    case 'link':
      return proof.url && <span><a className="underline" href={proof.url} target="_blank"
        rel="noopener noreferrer">Open proof link</a> · Link availability unverified</span>;
    case 'optional':
      return 'No proof attached. Proof was optional.';
    case 'missing':
      return 'Required proof is missing.';
    default:
      return 'Proof is inaccessible from this dashboard.';
  }
}

function timestamp(date: string | null) {
  return date ? <time dateTime={date}>{new Date(date).toLocaleString()}</time> : 'Unknown';
}

export function TaskDetailView({ detail, target, query }: {
  detail: ScopedTaskDetail;
  target: ReturnType<typeof readTaskLink>;
  query: URLSearchParams;
}) {
  const { task_id: task, ownership } = detail;
  const source = new URLSearchParams(query.get('from') ?? '');
  const executionIds = new Set(detail.executions.map(({ id }) => id));
  const submissionIds = new Set(detail.submissions.map(({ execution_id }) => execution_id));
  const unknownExecution = target.execution !== null && !executionIds.has(target.execution);
  const unknownSubmission = target.submission !== null && !submissionIds.has(target.submission);
  const selected = target.submission && !unknownSubmission ? `submission-${target.submission}`
    : target.execution && !unknownExecution ? `execution-${target.execution}` : null;
  const actor = (id: number) => detail.actor_names[id] ? `${detail.actor_names[id]} (#${id})` : `Identity #${id}`;
  const latestSubmission = detail.submissions.at(-1);
  const claimedReviewer = latestSubmission && !latestSubmission.review && ownership?.state === 'claimed'
    ? detail.executions.find((entry) => entry.kind === 'worker' && entry.responsibility === 'qa'
      && entry.assignment_id === ownership.assignment_id && entry.actor_id === ownership.actor_id
      && entry.id > latestSubmission.execution_id)
    : undefined;

  useEffect(() => {
    if (selected) document.getElementById(selected)?.focus();
  }, [selected, task]);

  return (
    <section className="space-y-5 rounded-lg border p-5" aria-labelledby="task-detail-heading">
      <header className="space-y-2">
        {target.back && <a className="text-sm underline" href={target.back.href}>Back to {labels[target.back.view]}</a>}
        <h2 className="text-lg font-semibold" id="task-detail-heading">Task {task} detail</h2>
        <p className="break-words">{detail.title}</p>
        <p className="text-sm text-muted-foreground">Status {detail.status.replaceAll('_', ' ')}</p>
        <a className="text-sm underline" href={`/scoped?task=${task}`}>Open task plan</a>
      </header>
      {(unknownExecution || unknownSubmission) && <p role="status">The linked attempt or submission is unavailable on this task.</p>}

      <div className="space-y-2">
        <h3 className="font-medium">Ownership and blockers</h3>
        {ownership ? <>
          <dl className="grid gap-3 text-sm sm:grid-cols-2">
            <Value label={ownership.state === 'reserved' ? 'Intended worker' : 'Recorded owner'}>{actor(ownership.actor_id)}</Value>
            <Value label="Assignment state">{ownership.state}</Value>
            <Value label={ownership.state === 'reserved' ? 'Reservation expires' : 'Assignment expiry'}>{timestamp(ownership.expires_at)}</Value>
            <Value label="Orchestrator inventory">{ownership.inventory === 'stale' ? 'Stale inventory' : ownership.inventory}</Value>
            <Value label="Run">{ownership.run_id}</Value>
            <Value label="Assignment">{ownership.assignment_id}</Value>
          </dl>
          {ownership.cause && <p className="font-medium">{ownership.cause}</p>}
          {(ownership.state === 'expired' || ownership.state === 'unknown') && <p className="text-sm">
            Ask an orchestrator to check assignment <strong className="break-all">{ownership.assignment_id}</strong> with
            {' '}<code>list_recovery</code> in scoped MCP. For a confirmed expiry, the orchestrator can check any saved
            checkpoint artifact and use <code>reconcile_assignment</code> before arranging a replacement.
          </p>}
        </> : <p className="text-sm">No active assignment hold.</p>}
        {detail.blocker && <p className="whitespace-pre-wrap break-words">{detail.blocker}</p>}
        {!ownership && !detail.blocker && detail.status === 'created' && latestSubmission?.review?.verdict === 'rejected' &&
          <p className="text-sm">Ask an orchestrator to arrange correction for submission #{latestSubmission.execution_id}.
            The next worker receives the saved review and proof reference in scoped MCP.</p>}
      </div>

      <div className="space-y-3">
        <h3 className="font-medium">Submissions and reviews</h3>
        {!detail.submissions.length && <p className="text-sm">No submissions recorded.</p>}
        {detail.submissions.map((submission) => {
          const id = submission.execution_id;
          const review = submission.review;
          const reviewer = id === latestSubmission?.execution_id ? claimedReviewer : undefined;
          return <article key={id} id={`submission-${id}`} tabIndex={-1}
            className={`space-y-3 rounded-md border p-4 ${target.submission === id ? 'border-primary' : ''}`}>
            <h4 className="font-medium">
              <a className="underline" href={taskDetailHref(task, { execution: id, submission: id, source })}>Submission #{id}</a>
              {' · '}Attempt {submission.attempt}
            </h4>
            <p className="whitespace-pre-wrap break-words">{submission.contribution}</p>
            <dl className="grid gap-3 text-sm sm:grid-cols-2">
              <Value label="Submitted by">{actor(submission.actor_id)}</Value>
              <Value label="Recorded">{timestamp(submission.recorded_at)}</Value>
              <Value label="Base">{submission.base}</Value>
              {submission.revision && <Value label="Revision">{submission.revision}</Value>}
              {submission.patch_ref && <Value label="Patch">{submission.patch_ref}</Value>}
              <Value label={submission.proof_required ? 'Required proof' : 'Optional proof'}><Proof detail={detail} id={id} /></Value>
              <Value label="Independent reviewer">
                {review ? actor(review.actor_id) : reviewer ? `${actor(reviewer.actor_id)} · Claimed review` : 'Reviewer missing'}
              </Value>
              <Value label="Verdict">{review?.verdict ?? 'Awaiting review'}</Value>
              {review?.proof_access && <Value label="Proof access at review">{review.proof_access}</Value>}
              {review && <Value label="Review execution">
                <a className="underline" href={taskDetailHref(task, { execution: review.execution_id, source })}>#{review.execution_id}</a>
                {' · '}{timestamp(review.recorded_at)}
              </Value>}
            </dl>
            {review && <p className="whitespace-pre-wrap break-words text-sm">{review.findings}</p>}
            {submission.test_results.length > 0 && <p className="break-words text-sm">Tests · {submission.test_results.join(' · ')}</p>}
            {submission.gaps.length > 0 && <p className="break-words text-sm">Gaps · {submission.gaps.join(' · ')}</p>}
          </article>;
        })}
      </div>

      <div className="space-y-3">
        <h3 className="font-medium">Execution history</h3>
        {!detail.executions.length && <p className="text-sm">No v2 executions recorded.</p>}
        {detail.executions.map((entry) => (
          <article key={entry.id} id={`execution-${entry.id}`} tabIndex={-1}
            className={`space-y-3 rounded-md border p-4 ${target.execution === entry.id ? 'border-primary' : ''}`}>
            <h4 className="font-medium">
              <a className="underline" href={taskDetailHref(task, {
                execution: entry.id, submission: submissionIds.has(entry.id) ? entry.id : null, source,
              })}>Execution #{entry.id}</a>
              {' · '}{entry.stage} {entry.kind} · Attempt {entry.attempt}
            </h4>
            <dl className="grid gap-3 text-sm sm:grid-cols-2">
              <Value label="Actor">{actor(entry.actor_id)}</Value>
              <Value label="Execution state">{entry.state.replaceAll('_', ' ')}</Value>
              <Value label="Run">{entry.run_id}</Value>
              {entry.assignment_id && <Value label="Assignment">{entry.assignment_id}</Value>}
              <Value label="Started">{timestamp(entry.started_at)}</Value>
              <Value label="Finished">{timestamp(entry.finished_at)}</Value>
            </dl>
            <dl className="grid gap-3 text-sm sm:grid-cols-3">
              <Value label="Requested">
                Capability {entry.requested_capability ?? 'Unknown'} · Effort {entry.requested_effort ?? 'Unknown'}
              </Value>
              <Value label="Selected">
                Provider {entry.selected_provider ?? 'Unknown'} · Model {entry.selected_model ?? 'Unknown'} · Effort {entry.selected_effort ?? 'Unknown'}
              </Value>
              <Value label="Observed">
                {entry.reports.length ? entry.reports.map((report) => <span className="block" key={report.phase}>
                  {report.phase} · Provider {report.observed_provider ?? 'Unknown'} · Model {report.observed_model ?? 'Unknown'} · Effort {report.observed_effort ?? 'Unknown'}
                </span>) : 'No observation recorded'}
              </Value>
            </dl>
            {entry.contribution && <p className="whitespace-pre-wrap break-words text-sm">{entry.contribution}</p>}
          </article>
        ))}
      </div>
    </section>
  );
}
