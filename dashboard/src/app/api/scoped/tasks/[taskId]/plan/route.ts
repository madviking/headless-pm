import type { NextRequest } from 'next/server';
import { readAsOperator, scopedResponse } from '@/scoped/server';

export async function GET(request: NextRequest, { params }: { params: Promise<{ taskId: string }> }) {
  const { taskId } = await params;
  if (!/^[1-9]\d*$/.test(taskId) || !Number.isSafeInteger(Number(taskId))) return scopedResponse(404);
  const scope = request.headers.get('X-Dashboard-Draft-Scope') ?? undefined;
  return readAsOperator(request, `/dashboard/tasks/${taskId}/plan`, scope);
}
