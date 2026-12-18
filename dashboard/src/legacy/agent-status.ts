import { TaskStatus, type Task } from '@/lib/types';

export function seenRecently(lastSeen?: string, now = Date.now()) {
  if (!lastSeen) return false;
  const timestamp = /(?:Z|[+-]\d\d:\d\d)$/.test(lastSeen) ? lastSeen : `${lastSeen}Z`;
  const age = now - Date.parse(timestamp);
  return age >= 0 && age < 5 * 60_000;
}

export function legacyWorkerAssignments(tasks?: Task[]) {
  return new Map(tasks?.flatMap((task) =>
    task.status === TaskStatus.UnderWork && task.locked_by ? [[task.locked_by, task.id] as const] : [],
  ));
}
