import { LegacyAnalyticsPage } from '@/components/analytics/legacy-analytics-page';
import { ScopedDashboard } from '@/scoped/dashboard-page';

export default function AnalyticsPage() {
  return process.env.DASHBOARD_MODE === 'v2' ? <ScopedDashboard canonicalAnalytics /> : <LegacyAnalyticsPage />;
}
