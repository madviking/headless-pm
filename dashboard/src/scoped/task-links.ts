const sourceViews = ['agents', 'analytics', 'health', 'tasks'] as const;
type SourceView = typeof sourceViews[number];

export function positiveId(value: string | null) {
  if (value === null || !/^[1-9]\d*$/.test(value)) return null;
  const id = Number(value);
  return Number.isSafeInteger(id) ? id : null;
}

function sourceView(value: string | null): value is SourceView {
  return sourceViews.some((view) => view === value);
}

export function taskDetailHref(taskId: number, links: {
  execution?: number | null;
  submission?: number | null;
  source?: URLSearchParams;
} = {}) {
  const query = new URLSearchParams({ task: String(taskId), detail: '1' });
  if (links.execution) query.set('execution', String(links.execution));
  if (links.submission) query.set('submission', String(links.submission));
  const view = links.source?.get('view') ?? null;
  if (sourceView(view) && links.source) query.set('from', links.source.toString());
  return `/scoped?${query}`;
}

export function readTaskLink(query: URLSearchParams) {
  const source = new URLSearchParams(query.get('from') ?? '');
  const view = source.get('view');
  return {
    execution: positiveId(query.get('execution')),
    submission: positiveId(query.get('submission')),
    back: sourceView(view) ? {
      href: view === 'tasks' ? `/tasks?${new URLSearchParams({ status: source.get('status') ?? '' })}`
        : source.get('entry') === 'health' && view === 'health' ? '/health'
        : source.get('entry') === view && (view === 'agents' || view === 'analytics')
        ? dashboardViewHref(view, source, true) : `/scoped?${source}`,
      view,
    } : null,
  };
}

export function dashboardViewHref(view: 'agents' | 'analytics', source: URLSearchParams, canonical: boolean) {
  const query = new URLSearchParams(source);
  query.delete('entry');
  if (canonical) query.delete('view');
  else query.set('view', view);
  const search = query.toString();
  const path = canonical ? `/${view}` : '/scoped';
  return search ? `${path}?${search}` : path;
}

export function runTraceHref(view: 'agents' | 'analytics', source: URLSearchParams, canonical: boolean, run: string) {
  const query = new URLSearchParams(source);
  query.set('traceRun', run);
  return dashboardViewHref(view, query, canonical);
}
