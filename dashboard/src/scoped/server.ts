import { randomBytes } from 'node:crypto';
import { NextRequest, NextResponse } from 'next/server';
import type { PlanningTransition, ScopedIdentity } from './client';
import { dashboardOrigin } from './origin';

const sessionAge = 30 * 60;
const cookieName = 'headless_pm_dashboard';
type ApiIdentity = Omit<ScopedIdentity, 'draft_scope' | 'draft_key'>;

interface DashboardSession {
  credential: string;
  expires: number;
  draftScope: string;
  draftKey?: string;
}

function dashboardIdentity(identity: ApiIdentity, session: DashboardSession): ScopedIdentity {
  if (identity.responsibilities[0] === 'pm') session.draftKey ??= randomBytes(32).toString('base64');
  else delete session.draftKey;
  return {
    ...identity,
    draft_scope: session.draftScope,
    ...(session.draftKey && { draft_key: session.draftKey }),
  };
}

const store = globalThis as typeof globalThis & {
  headlessPmDashboardSessions?: Map<string, DashboardSession>;
};
const sessions = store.headlessPmDashboardSessions ??= new Map();

export function scopedConfig(request: NextRequest) {
  if (process.env.DASHBOARD_MODE !== 'v2') return { status: 404 } as const;

  const origin = dashboardOrigin(process.env.DASHBOARD_ORIGIN);
  const api = dashboardOrigin(process.env.DASHBOARD_V2_API_URL);
  if (!origin || !api) return { status: 503 } as const;

  const writes = request.method === 'POST' || request.method === 'DELETE';
  if (writes && request.headers.get('origin') !== origin.origin) {
    return { status: 403 } as const;
  }
  return { status: 200, api: api.origin, secure: origin.protocol === 'https:' } as const;
}

export function scopedResponse(status: number, body?: unknown) {
  const headers = { 'Cache-Control': 'private, no-store', Vary: 'Cookie' };
  return body === undefined
    ? new NextResponse(null, { headers, status })
    : NextResponse.json(body, { headers, status });
}

export function endSession(request: NextRequest, response: NextResponse, secure: boolean) {
  const id = request.cookies.get(cookieName)?.value;
  if (id) sessions.delete(id);
  setSessionCookie(response, '', 0, secure);
}

function setSessionCookie(response: NextResponse, value: string, maxAge: number, secure: boolean) {
  response.cookies.set(cookieName, value, { httpOnly: true, sameSite: 'strict', secure, path: '/', maxAge });
}

export function startSession(request: NextRequest, credential: string, identity: ApiIdentity, secure: boolean) {
  // Retain credentials in process memory with bounded lifetime and capacity.
  const now = Date.now();
  for (const [id, session] of sessions) {
    if (session.expires <= now) sessions.delete(id);
  }
  if (sessions.size >= 256 && !sessions.has(request.cookies.get(cookieName)?.value ?? '')) {
    return scopedResponse(503);
  }
  const id = randomBytes(32).toString('hex');
  const session: DashboardSession = {
    credential,
    expires: now + sessionAge * 1000,
    draftScope: randomBytes(16).toString('hex'),
  };
  const response = scopedResponse(200, dashboardIdentity(identity, session));
  endSession(request, response, secure);
  sessions.set(id, session);
  setSessionCookie(response, id, sessionAge, secure);
  return response;
}

export async function readScoped<T>(api: string, path: string, credential: string) {
  try {
    const response = await fetch(api + '/api/v2' + path, {
      headers: { 'X-API-Key': credential },
      cache: 'no-store',
      redirect: 'error',
      signal: AbortSignal.timeout(10_000),
    });
    if (response.ok) return { status: 200, body: await response.json() as T } as const;
    return { status: [401, 403, 404].includes(response.status) ? response.status : 502 } as const;
  } catch {
    return { status: 502 } as const;
  }
}

async function withOperator(
  request: NextRequest,
  read: (api: string, credential: string, identity: ScopedIdentity) => Promise<NextResponse>,
) {
  const config = scopedConfig(request);
  if (config.status !== 200) return scopedResponse(config.status);

  const id = request.cookies.get(cookieName)?.value;
  const session = id && sessions.get(id);
  if (!id || !session || session.expires <= Date.now()) {
    if (id) sessions.delete(id);
    return scopedResponse(401);
  }

  const identity = await verifyCredential(config.api, session.credential);
  if (!sessions.has(id) || session.expires <= Date.now()) return scopedResponse(401);
  const result = identity.status === 200 && identity.body
    ? await read(config.api, session.credential, dashboardIdentity(identity.body, session))
    : scopedResponse(identity.status === 200 ? 502 : identity.status);
  // A concurrent sign-out or session expiry invalidates an in-flight read.
  if (!sessions.has(id) || session.expires <= Date.now()) return scopedResponse(401);
  if (result.status === 401 || identity.status === 403) sessions.delete(id);
  return result;
}

function sessionChanged() {
  const response = scopedResponse(409);
  response.headers.set('X-Dashboard-Session-Changed', '1');
  return response;
}

export function readAsOperator(request: NextRequest, path: string, expectedScope?: string) {
  return withOperator(request, async (api, credential, identity) => {
    if (path === '/identity') return scopedResponse(200, identity);
    if (expectedScope && expectedScope !== identity.draft_scope) return sessionChanged();
    const result = await readScoped(api, path, credential);
    return scopedResponse(result.status, result.body);
  });
}

export async function writePlanningActionAsOperator(request: NextRequest, taskId: number, action: PlanningTransition) {
  const config = scopedConfig(request);
  if (config.status !== 200) return scopedResponse(config.status);
  const form = await request.json().catch(() => null);
  return withOperator(request, async (api, credential, identity) => {
    if (identity.responsibilities[0] !== 'pm') return scopedResponse(403);
    if (!form || typeof form.scope !== 'string' || !Number.isSafeInteger(form.revision) ||
        form.revision <= 0 || typeof form.notes !== 'string' || !form.notes.trim() || form.notes.length > 4000) {
      return scopedResponse(422);
    }
    if (form.scope !== identity.draft_scope) return sessionChanged();

    try {
      const result = await fetch(`${api}/api/v2/tasks/${taskId}/actions/${action}`, {
        method: 'POST',
        headers: { 'X-API-Key': credential, 'Content-Type': 'application/json' },
        body: JSON.stringify({ revision: form.revision, notes: form.notes }),
        cache: 'no-store',
        redirect: 'error',
        signal: AbortSignal.timeout(10_000),
      });
      if (result.ok) return scopedResponse(204);
      return scopedResponse([401, 403, 404, 409, 422].includes(result.status) ? result.status : 502);
    } catch {
      return scopedResponse(502);
    }
  });
}

export function readProofAsOperator(request: NextRequest, taskId: number, submissionId: number) {
  return withOperator(request, async (api, credential) => {
    try {
      const result = await fetch(`${api}/api/v2/dashboard/tasks/${taskId}/submissions/${submissionId}/proof`, {
        headers: { 'X-API-Key': credential },
        cache: 'no-store',
        redirect: 'error',
        signal: AbortSignal.timeout(10_000),
      });
      if (!result.ok) {
        return scopedResponse([401, 403, 404].includes(result.status) ? result.status : 502);
      }
      const text = result.headers.get('Content-Type') === 'text/plain; charset=utf-8';
      const response = scopedResponse(200);
      response.headers.set('Content-Type', text ? 'text/plain; charset=utf-8' : 'application/octet-stream');
      response.headers.set('Content-Security-Policy', "default-src 'none'; sandbox");
      response.headers.set('X-Content-Type-Options', 'nosniff');
      if (!text) response.headers.set('Content-Disposition', 'attachment; filename="submission-proof"');
      return new NextResponse(await result.arrayBuffer(), { headers: response.headers });
    } catch {
      return scopedResponse(502);
    }
  });
}

export async function verifyCredential(api: string, credential: string) {
  if (!/^hpm_v2_[a-f0-9]{32}\.[a-f0-9]{64}$/.test(credential)) return { status: 401 } as const;
  const identity = await readScoped<ApiIdentity>(api, '/identity', credential);
  if (identity.status === 200 && identity.body?.responsibilities?.length !== 1) return { status: 403 } as const;
  return identity;
}
