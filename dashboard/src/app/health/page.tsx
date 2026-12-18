import { LegacyHealthView } from '@/components/health/legacy-health-view';
import { ScopedDashboard } from '@/scoped/dashboard-page';

export default function HealthPage() {
  return process.env.DASHBOARD_MODE === 'v2' ? <ScopedDashboard canonicalHealth /> : <LegacyHealthView />;
}
