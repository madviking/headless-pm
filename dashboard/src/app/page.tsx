import { LegacyOverview } from '@/components/overview/legacy-overview';
import { ScopedDashboard } from '@/scoped/dashboard-page';

export default function Home() {
  return process.env.DASHBOARD_MODE === 'v2' ? <ScopedDashboard canonicalOverview /> : <LegacyOverview />;
}
