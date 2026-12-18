import { TaskStatus } from '@/lib/types';
import type { ScopedBoardSummary } from './client';
import { taskDetailHref } from './task-links';

export function ScopedTasksView({ tasks, query }: { tasks: ScopedBoardSummary['tasks']; query: URLSearchParams }) {
  const status = Object.values(TaskStatus).find((value) => value === query.get('status'));
  const filtered = status ? tasks.filter((task) => task.status === status) : tasks;
  const source = new URLSearchParams({ view: 'tasks' });
  if (status) source.set('status', status);
  return <section className="space-y-4" aria-labelledby="task-list">
    <h2 id="task-list" className="text-xl font-semibold">{status ? `${status.replaceAll('_', ' ')} tasks` : 'All tasks'}</h2>
    <form className="flex flex-wrap items-center gap-3" action="/tasks">
      <label htmlFor="task-status">Status</label>
      <select className="rounded border bg-background p-2" id="task-status" name="status" defaultValue={status ?? ''}>
        <option value="">All statuses</option>
        {Object.values(TaskStatus).map((value) => <option key={value} value={value}>{value.replaceAll('_', ' ')}</option>)}
      </select>
      <button type="submit" className="rounded border px-3 py-2">Apply filter</button>
    </form>
    <p>{filtered.length} of {tasks.length} tasks</p>
    {filtered.length ? <ul className="divide-y rounded-lg border">
      {filtered.map((task) => <li className="break-words p-3" key={task.id}>
        <a className="underline underline-offset-2" href={taskDetailHref(task.id, { source })}>#{task.id} {task.title}</a>
        <p className="text-sm text-muted-foreground">{task.status.replaceAll('_', ' ')}</p>
      </li>)}
    </ul> : <p>No tasks match this status.</p>}
    <a className="inline-block text-sm underline" href="/scoped">Look up a task by ID</a>
  </section>;
}

export function RegistrationView({ registrations, canonical }: {
  registrations: ScopedBoardSummary['registrations']; canonical: boolean;
}) {
  return <section className="space-y-4" aria-labelledby="registration-list">
    <h2 id="registration-list" className="text-xl font-semibold">Historical registrations</h2>
    <p>{registrations.length} legacy agent registration records</p>
    <a className="inline-block text-sm underline" href={canonical ? '/agents' : '/scoped?view=agents'}>View current worker assignments</a>
    {registrations.length ? <ul className="grid gap-3 sm:grid-cols-2">
      {registrations.map(({ agent_id, role }) => <li className="min-w-0 break-words rounded border p-3" key={agent_id}>
        {agent_id} <span className="block text-sm text-muted-foreground">{role.replaceAll('_', ' ')}</span>
      </li>)}
    </ul> : <p>No legacy agent registrations.</p>}
  </section>;
}
