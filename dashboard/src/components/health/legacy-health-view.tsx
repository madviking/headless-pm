'use client';

import { useQuery } from '@tanstack/react-query';
import { PageLayout } from '@/components/layout/page-layout';
import { Button } from '@/components/ui/button';
import { HeadlessPMClient, LegacyRequestError } from '@/lib/api/client';

const apiClient = new HeadlessPMClient();

export function LegacyHealthView() {
  const { data, dataUpdatedAt, error, isFetching, refetch } = useQuery({
    queryKey: ['service-observations'],
    queryFn: () => apiClient.getServiceObservations(),
    retry: false,
  });
  const denied = error instanceof LegacyRequestError && (error.status === 401 || error.status === 403);
  const observations = denied ? undefined : data;

  return (
    <PageLayout mainClassName="max-w-5xl space-y-6">
      <header className="flex flex-wrap items-start justify-between gap-3">
        <h1 className="text-3xl font-bold">System Health</h1>
        <Button type="button" aria-disabled={isFetching} onClick={() => { if (!isFetching) void refetch(); }}>
          Refresh health
        </Button>
      </header>
      <p>Workflow readiness is unconfirmed in this v1 installation. The v1 registry provides service observations.</p>
      <section className="space-y-3 rounded-lg border p-4" aria-labelledby="legacy-services">
        <h2 className="text-lg font-semibold" id="legacy-services">Service availability</h2>
        {isFetching && <p role="status">Reading service records…</p>}
        {error && <p role="alert">{denied ? 'Service registry access denied.' : 'The service registry could not be reached.'}</p>}
        {observations && <p className="text-sm text-muted-foreground">
          {error ? 'Last registry read' : 'Registry read'} <time dateTime={new Date(dataUpdatedAt).toISOString()}>
            {new Date(dataUpdatedAt).toLocaleString()}
          </time>
        </p>}
        {observations?.length === 0 && <p>No service observations are recorded.</p>}
        {observations && observations.length > 0 && <ul className="grid gap-3 sm:grid-cols-2">
          {observations.map((observation) => {
            const stamp = [observation.last_heartbeat, observation.last_ping_at]
              .flatMap((value) => value ? [value] : []).sort().at(-1);
            return <li className="space-y-1 rounded-lg border p-4 [overflow-wrap:anywhere]" key={observation.id}>
              <h3 className="font-semibold">{observation.service_name}</h3>
              <p>{stamp ? `Recorded status · ${observation.status}` : 'Availability unconfirmed'}</p>
              {stamp && <p className="text-sm">Observed <time dateTime={stamp}>{stamp.replace('T', ' ')}</time> UTC</p>}
              {observation.status !== 'up' && <p className="text-sm">Operator · Check the service and its heartbeat or ping.</p>}
            </li>;
          })}
        </ul>}
      </section>
    </PageLayout>
  );
}
