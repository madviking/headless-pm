import { NextResponse, type NextRequest } from 'next/server';
import { localLegacyReadConfig } from '@/legacy/local-read-config';

const headers = { 'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff' };
const filterText = /^[^\u0000-\u001f\u007f]{1,100}(?![\s\S])/u;
const decimal = /^[0-9]{1,16}(?![\s\S])/;
const bool = /^(true|false)(?![\s\S])/;
const filtersByResource: Record<string, ReadonlyMap<string, RegExp>> = {
  '/agents': new Map(),
  '/changes': new Map([['since', decimal], ['agent_id', filterText]]),
  '/changelog': new Map([['hours', decimal]]),
  '/context': new Map(),
  '/documents': new Map([['author_id', filterText], ['type', filterText]]),
  '/epics': new Map(),
  '/mentions': new Map([['agent_id', filterText], ['unread_only', bool]]),
  '/mentions/by-role': new Map([['role', filterText], ['unread_only', bool]]),
  '/services': new Map(),
  '/tasks': new Map(),
};

function filterRules(resource: string) {
  if (Object.hasOwn(filtersByResource, resource)) return filtersByResource[resource];
  if (/^\/(?:documents|features)\/[1-9][0-9]{0,15}(?![\s\S])/.test(resource)) return new Map<string, RegExp>();
  return null;
}

export async function GET(request: NextRequest) {
  const config = localLegacyReadConfig();
  if (!config) return new NextResponse(null, { headers, status: 404 });

  const origin = request.headers.get('origin');
  if (request.headers.get('host') !== config.origin.host ||
      (origin !== null && origin !== config.origin.origin) ||
      request.headers.get('sec-fetch-site') !== 'same-origin' ||
      request.headers.get('x-headless-pm-local-read') !== '1') {
    return new NextResponse(null, { headers, status: 403 });
  }

  const query = new URLSearchParams(request.nextUrl.searchParams);
  const resources = query.getAll('resource');
  if (resources.length !== 1) return new NextResponse(null, { headers, status: 400 });
  const [resource] = resources;
  const rules = filterRules(resource);
  if (!rules) return new NextResponse(null, { headers, status: 404 });
  query.delete('resource');
  const upstream = new URL('/api/v1' + resource, config.api);
  for (const [name, value] of query) {
    if (upstream.searchParams.has(name) || !rules.get(name)?.test(value)) {
      return new NextResponse(null, { headers, status: 400 });
    }
    upstream.searchParams.set(name, value);
  }

  try {
    const response = await fetch(upstream, {
      headers: { 'X-API-Key': config.credential },
      cache: 'no-store',
      redirect: 'error',
      signal: AbortSignal.timeout(10_000),
    });
    if (response.ok) return NextResponse.json(await response.json(), { headers });
    if ([401, 403, 404, 422].includes(response.status)) {
      return new NextResponse(null, { headers, status: response.status });
    }
  } catch {
    // Keep upstream errors and request details out of the browser and dashboard log.
  }
  return new NextResponse(null, { headers, status: 502 });
}

function methodNotAllowed() {
  return new NextResponse(null, { headers, status: 405 });
}

export {
  methodNotAllowed as HEAD,
  methodNotAllowed as OPTIONS,
  methodNotAllowed as POST,
  methodNotAllowed as PUT,
  methodNotAllowed as PATCH,
  methodNotAllowed as DELETE,
};
