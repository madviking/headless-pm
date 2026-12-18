import type { NextRequest } from 'next/server';
import {
  endSession, readAsOperator, scopedConfig, scopedResponse, startSession, verifyCredential,
} from '@/scoped/server';

export function GET(request: NextRequest) {
  return readAsOperator(request, '/identity');
}

export async function POST(request: NextRequest) {
  const config = scopedConfig(request);
  if (config.status !== 200) return scopedResponse(config.status);

  const form: unknown = await request.json().catch(() => null);
  const credential = form && typeof form === 'object' && 'credential' in form ? form.credential : null;
  const result = typeof credential === 'string'
    ? await verifyCredential(config.api, credential)
    : { status: 400 } as const;
  if (result.status === 200 && result.body && typeof credential === 'string') {
    return startSession(request, credential, result.body, config.secure);
  }
  const response = scopedResponse(result.status);
  endSession(request, response, config.secure);
  return response;
}

export function DELETE(request: NextRequest) {
  const config = scopedConfig(request);
  if (config.status !== 200) return scopedResponse(config.status);

  const response = scopedResponse(204);
  endSession(request, response, config.secure);
  return response;
}
