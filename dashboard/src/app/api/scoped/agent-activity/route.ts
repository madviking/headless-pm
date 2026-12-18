import type { NextRequest } from 'next/server';
import { readAsOperator, scopedResponse } from '@/scoped/server';

export async function GET(request: NextRequest) {
  const limit = request.nextUrl.searchParams.get('limit');
  if (limit === null) return readAsOperator(request, '/dashboard/agent-activity');
  if (!/^(?:[1-9][0-9]?|100)$/.test(limit)) return scopedResponse(400);
  return readAsOperator(request, `/dashboard/agent-activity?limit=${limit}`);
}
