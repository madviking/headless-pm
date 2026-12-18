import type { ScopedDashboardHealth, ScopedHealthSource } from './health';

export const STALE_OBSERVATION = 'Stale observation';
const freshnessWindow = 5 * 60_000;
const allowedClockSkew = 60_000;

export function fresh(timestamp: string, checkedAt: number) {
  const age = checkedAt - Date.parse(timestamp);
  return age >= -allowedClockSkew && age < freshnessWindow;
}

export function sourceAvailability(source: ScopedHealthSource, checkedAt: number) {
  if (!fresh(source.observed_at, checkedAt)) return STALE_OBSERVATION;
  return source.status === 'available' ? 'Available' : 'Unavailable';
}

export function serviceObservationStatus(
  service: NonNullable<ScopedDashboardHealth['services']>[number], checkedAt: number,
) {
  if (!fresh(service.observed_at, checkedAt)) return STALE_OBSERVATION;
  if (service.source === 'registry') return 'Availability unconfirmed';
  if (service.status === 'up') return 'Reported up';
  return service.status === 'down' ? 'Reported down' : 'Starting';
}

export function blockedTaskCount(workflow: NonNullable<ScopedDashboardHealth['workflow']>) {
  return workflow.blocked + (workflow.planned_blocked ?? 0);
}
