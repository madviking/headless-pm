import type { ReactNode } from 'react';
import type { ModelPerformanceAttempt, ModelPerformanceContribution, ModelPerformanceGroup, ScopedModelPerformance } from './model-performance';
import { decimalMicrounits, elapsed } from './performance-format';
import { dashboardViewHref, runTraceHref, taskDetailHref } from './task-links';

type View = 'agents' | 'analytics';
type Attempt = ModelPerformanceAttempt;
type Contribution = ModelPerformanceContribution;

const viewNames = { agents: 'Agents', analytics: 'Analytics' };
const roleNames = { developer: 'Developer', qa: 'QA', pm: 'PM', orchestrator: 'Orchestrator' };
const number = new Intl.NumberFormat('en-US');
const unknown = 'Unavailable';

function timestamp(value: string | null | undefined) {
  return value ? <time dateTime={value}>{value.replace('T', ' ').replace(/(?:Z|\+00:00)$/, ' UTC')}</time> : unknown;
}

function timestampMicroseconds(value: string) {
  const milliseconds = Date.parse(value);
  if (!Number.isFinite(milliseconds)) return null;
  const fraction = /\.(\d{1,6})/.exec(value)?.[1] ?? '';
  return BigInt(milliseconds) * BigInt(1000) + BigInt(fraction.padEnd(6, '0').slice(3));
}

function interval(from: string, to: string | null | undefined) {
  const start = timestampMicroseconds(from);
  const end = to ? timestampMicroseconds(to) : null;
  return start !== null && end !== null && end >= start ? elapsed(end - start) : unknown;
}

function Value({ label, children }: { label: string; children: ReactNode }) {
  return <div className="min-w-0">
    <dt className="text-xs font-medium text-muted-foreground">{label}</dt>
    <dd className="break-words text-sm tabular-nums">{children}</dd>
  </div>;
}

function Coverage({ measured, final, executions }: { measured: number; final: number; executions: number }) {
  return <span className="block text-xs text-muted-foreground">{measured}/{executions} measured · {final}/{executions} final</span>;
}

function RunMeasurements({ groups, executions }: { groups: ModelPerformanceGroup[]; executions: number }) {
  const costs = new Map<string, bigint>();
  let costMeasured = 0;
  let costFinalized = 0;
  for (const group of groups) {
    costMeasured += group.cost_measured_count;
    costFinalized += group.cost_finalized_count;
    for (const { currency, amount_microunits } of group.model_spend) {
      costs.set(currency, (costs.get(currency) ?? BigInt(0)) + BigInt(amount_microunits));
    }
  }
  return <section aria-labelledby="run-measurements" className="space-y-3 rounded-xl border p-4">
    <h3 id="run-measurements" className="font-semibold">Run measurements</h3>
    <p className="text-sm text-muted-foreground">{executions} recorded executions in this run, including failed attempts.</p>
    <dl className="grid gap-3 sm:grid-cols-3">
      <Value label="Measured spend">
        {costs.size ? [...costs].sort(([a], [b]) => a.localeCompare(b)).map(([currency, amount]) =>
          <span key={currency} className="block">{currency} {decimalMicrounits(amount)}</span>) : unknown}
        <Coverage measured={costMeasured} final={costFinalized} executions={executions} />
      </Value>
      {(['input_tokens', 'output_tokens'] as const).map((field) => {
        let total = BigInt(0);
        let measured = 0;
        let final = 0;
        for (const group of groups) {
          const sample = group[field];
          total += BigInt(sample.total ?? '0');
          measured += sample.measured_count;
          final += sample.finalized_count;
        }
        return <Value key={field} label={field === 'input_tokens' ? 'Input tokens' : 'Output tokens'}>
          {measured ? number.format(total) : unknown}
          <Coverage measured={measured} final={final} executions={executions} />
        </Value>;
      })}
    </dl>
  </section>;
}

function interrupted(attempt: Attempt) {
  return attempt.state === 'lost_child' || attempt.state === 'lost_launch' || attempt.reported_outcome === 'interrupted';
}

function executionState(attempt: Attempt) {
  switch (attempt.state) {
    case 'lost_child': return 'Interrupted worker';
    case 'lost_launch': return 'Interrupted launch';
    case 'claimed': return 'Claimed';
    case 'reserved': return attempt.stage === 'dispatch' ? 'Assignment reserved' : 'Awaiting claim';
    default: return attempt.state.replaceAll('_', ' ');
  }
}

function taskOutcome(last: Attempt | undefined, latest: Contribution | undefined) {
  if (latest?.review?.verdict === 'approved') return 'Verified';
  if (last?.state === 'blocked') return `${last.stage} blocked`;
  if (last?.state === 'claimed') return `${last.stage} claimed`;
  if (last?.state === 'reserved') return `${last.stage} awaiting claim`;
  if (latest && !latest.review) return 'Awaiting independent review';
  if (latest?.review?.verdict === 'rejected') return 'Correction outstanding';
  if (last && interrupted(last)) return 'Worker interrupted';
  return 'Awaiting development';
}

function AttemptRow({ attempt, source, currentRun, submission, judged, reviewStart }: {
  attempt: Attempt;
  source: URLSearchParams;
  currentRun: string;
  submission?: Contribution;
  judged?: Contribution;
  reviewStart?: Attempt;
}) {
  const { execution_id: id, task_id: task, role, observed, selected } = attempt;
  const review = submission?.review;
  return <li id={`trace-execution-${id}`} tabIndex={-1} className="min-w-0 space-y-3 rounded-xl border p-4">
    <header className="flex flex-wrap items-baseline justify-between gap-2">
      <div>
        <h4 className="font-semibold">{role ? roleNames[role] : 'Role unavailable'} · {attempt.stage} · Attempt {attempt.attempt}</h4>
        <p className="break-words text-sm text-muted-foreground">
          Execution #{id} · {task === null ? 'No task' : `Task #${task}`} · Identity #{attempt.actor_id}
        </p>
      </div>
      <span className="rounded-md border bg-muted px-2 py-0.5 text-sm first-letter:uppercase">{executionState(attempt)}</span>
    </header>
    {attempt.run_id !== currentRun && <p className="break-words text-sm text-muted-foreground">Related run · {attempt.run_id}</p>}
    <dl className="grid gap-3 sm:grid-cols-3">
      <Value label="Started">{timestamp(attempt.started_at)}</Value>
      <Value label="Finished">{timestamp(attempt.finished_at)}</Value>
      <Value label="Recorded work time">
        {attempt.duration_microseconds === null ? unknown : elapsed(BigInt(attempt.duration_microseconds))}
      </Value>
      <Value label="Observed settings">
        {observed.model ?? 'Model unavailable'} · {observed.provider ?? 'Provider unavailable'} · {observed.effort ?? 'Effort unavailable'}
      </Value>
      {role !== 'pm' && role !== 'orchestrator' && <Value label="Selected settings">
        {selected.model ?? 'Model unavailable'} · {selected.provider ?? 'Provider unavailable'} · {selected.effort ?? 'Effort unavailable'}
      </Value>}
      {attempt.reported_outcome && <Value label="Reported outcome">{attempt.reported_outcome}</Value>}
    </dl>
    {task !== null && <div className="space-y-2 border-t pt-3 text-sm">
      <a className="underline underline-offset-2" href={taskDetailHref(task, { execution: id, source })}>Inspect execution #{id}</a>
      {submission && <div className="space-y-2">
        <p className="break-words">
          <a className="font-medium underline underline-offset-2" href={taskDetailHref(task, { execution: id, submission: id, source })}>
            {submission.first_submission ? 'First submission' : 'Correction'} #{id} and proof
          </a>
          {submission.revision && <> · Revision {submission.revision}</>}
        </p>
        <dl className="grid gap-3 sm:grid-cols-3">
          <Value label="Submitted">{timestamp(submission.recorded_at)}</Value>
          <Value label="Next review start">
            {reviewStart && <><a className="underline" href={`#trace-execution-${reviewStart.execution_id}`}>#{reviewStart.execution_id}</a> · </>}
            {timestamp(reviewStart?.started_at)}
          </Value>
          <Value label="Submission to review start">{interval(submission.recorded_at, reviewStart?.started_at)}</Value>
        </dl>
        {review ? <p>
          <a className="underline underline-offset-2" href={`#trace-execution-${review.execution_id}`}>Review #{review.execution_id}</a>
          {' · '}{review.verdict === 'approved' ? 'Approved' : 'Rejected'}
        </p> : <p>Awaiting verdict</p>}
      </div>}
      {judged?.review && <p className="break-words">
        {judged.review.verdict === 'approved' ? 'Approved' : 'Rejected'} submission #{judged.submission_id} · {timestamp(judged.review.recorded_at)}
        {' · '}<a className="font-medium underline underline-offset-2" href={taskDetailHref(task, {
          execution: id, submission: judged.submission_id, source,
        })}>View verdict and proof</a>
      </p>}
    </div>}
  </li>;
}

export function RunTraceView({ performance, run, project, query, view, canonical }: {
  performance: ScopedModelPerformance;
  run: string;
  project: string;
  query: URLSearchParams;
  view: View;
  canonical: boolean;
}) {
  const source = new URLSearchParams(query);
  source.set('view', view);
  if (canonical) source.set('entry', view);
  const back = new URLSearchParams(query);
  back.delete('traceRun');
  const other = view === 'agents' ? 'analytics' : 'agents';
  const exact = performance.attempts.filter(({ run_id }) => run_id === run);
  const taskIds = new Set(exact.flatMap(({ task_id }) => task_id === null ? [] : [task_id]));
  const attempts = performance.attempts.filter(({ run_id, task_id, stage }) =>
    run_id === run || (task_id !== null && taskIds.has(task_id) && stage !== 'planning'));
  const contributions = performance.contributions.filter(({ task_id }) => taskIds.has(task_id));
  const submissions = new Map(contributions.map((row) => [row.submission_id, row]));
  const judgments = new Map(contributions.flatMap((row) => row.review ? [[row.review.execution_id, row] as const] : []));
  const firstVerdicts = contributions.filter(({ first_submission, review }) => first_submission && review);
  const tasks = [...taskIds].map((id) => {
    const last = attempts.findLast((attempt) => attempt.task_id === id && attempt.stage !== 'dispatch');
    const latest = contributions.findLast(({ task_id }) => task_id === id);
    return { id, last, latest, outcome: taskOutcome(last, latest) };
  });
  const verified = tasks.filter(({ outcome }) => outcome === 'Verified').length;
  const related = attempts.length - exact.length;

  function firstReviewStart(submission: Contribution) {
    const nextSubmission = contributions.find(({ task_id, submission_id }) =>
      task_id === submission.task_id && submission_id > submission.submission_id);
    // QA reservations between submissions belong to the same handoff.
    // A lost launch without a recorded start cannot provide an interval.
    return attempts.find(({ task_id, execution_id, role, started_at }) => task_id === submission.task_id
      && role === 'qa' && execution_id > submission.submission_id && started_at
      && (!nextSubmission || execution_id < nextSubmission.submission_id)
      && (!submission.review || execution_id <= submission.review.execution_id));
  }

  return <section aria-labelledby="run-trace" className="space-y-6">
    <header className="space-y-2">
      <nav aria-label="Run trace navigation" className="flex flex-wrap gap-x-5 gap-y-2 text-sm">
        <a className="underline underline-offset-2" href={dashboardViewHref(view, back, canonical)}>Back to {viewNames[view]}</a>
        <a className="underline underline-offset-2" href={runTraceHref(other, new URLSearchParams(), canonical, run)}>
          Open in {viewNames[other]}
        </a>
      </nav>
      <h2 id="run-trace" className="break-words text-2xl font-semibold">Run {run}</h2>
      <p className="break-words text-sm text-muted-foreground">{project} · Native v2 execution records</p>
    </header>
    {!exact.length ? <p role="status" className="rounded-xl border p-4 text-sm">
      Native v2 telemetry is unavailable for this run.
    </p> : <>
      <RunMeasurements groups={performance.observed_groups.filter(({ run_id }) => run_id === run)} executions={exact.length} />
      <section aria-labelledby="run-tasks" className="space-y-3 rounded-xl border p-4">
        <h3 id="run-tasks" className="font-semibold">Task outcomes and linked handoffs</h3>
        {tasks.length ? <>
          <dl className="grid grid-cols-2 gap-3 sm:grid-cols-5">
            <Value label="Verified tasks">{verified}</Value>
            <Value label="Outstanding tasks">{tasks.length - verified}</Value>
            <Value label="First approvals">{firstVerdicts.length
              ? `${firstVerdicts.filter(({ review }) => review?.verdict === 'approved').length}/${firstVerdicts.length}`
              : 'No first verdicts'}</Value>
            <Value label="Corrections submitted">{contributions.filter(({ first_submission }) => !first_submission).length}</Value>
            <Value label="Interrupted attempts">{attempts.filter(interrupted).length}</Value>
          </dl>
          <ul className="space-y-2 border-t pt-3 text-sm">{tasks.map(({ id, last, latest, outcome }) => <li key={id}
            className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <a className="font-medium underline underline-offset-2" href={taskDetailHref(id, { source })}>Task #{id}</a>
            <span className="first-letter:uppercase">{outcome}</span>
            {last?.task_status && <span className="text-muted-foreground">Task status · {last.task_status.replaceAll('_', ' ')}</span>}
            {outcome === 'Verified' && latest?.review && <a className="underline underline-offset-2"
              href={taskDetailHref(id, { execution: latest.review.execution_id, submission: latest.submission_id, source })}>
              Approved proof · Submission #{latest.submission_id}
            </a>}
          </li>)}</ul>
        </> : <p className="text-sm text-muted-foreground">No task was assigned in this run.</p>}
      </section>
      <section aria-labelledby="run-executions" className="space-y-3">
        <h3 id="run-executions" className="font-semibold">Execution timeline</h3>
        {related > 0 && <p className="text-sm text-muted-foreground">
          Includes {related} related executions from the same tasks under other run IDs.
        </p>}
        <ol className="space-y-3">
          {attempts.map((attempt) => {
            const submission = submissions.get(attempt.execution_id);
            return <AttemptRow key={attempt.execution_id} attempt={attempt} source={source} currentRun={run}
              submission={submission} judged={judgments.get(attempt.execution_id)}
              reviewStart={submission && firstReviewStart(submission)} />;
          })}
        </ol>
      </section>
    </>}
  </section>;
}
