import { LegacyTasksPage } from '@/components/tasks/legacy-tasks-page';
import { TaskStatus } from '@/lib/types';
import { ScopedDashboard } from '@/scoped/dashboard-page';

export default async function TasksPage({ searchParams }: { searchParams: Promise<{ status?: string }> }) {
  if (process.env.DASHBOARD_MODE === 'v2') return <ScopedDashboard canonicalTasks />;
  const { status } = await searchParams;
  const selected = Object.values(TaskStatus).find((value) => value === status);
  return <LegacyTasksPage key={selected ?? ''} status={selected} />;
}
