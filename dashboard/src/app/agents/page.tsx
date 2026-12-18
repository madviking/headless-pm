import { LegacyAgentsPage } from '@/components/agents/legacy-agents-page';
import { ScopedDashboard } from '@/scoped/dashboard-page';

export default function AgentsPage() {
  return process.env.DASHBOARD_MODE === 'v2' ? <ScopedDashboard canonicalAgents /> : <LegacyAgentsPage />;
}
