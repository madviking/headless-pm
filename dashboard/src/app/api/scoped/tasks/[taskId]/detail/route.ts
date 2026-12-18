import type { NextRequest } from 'next/server';
import { readAsOperator, scopedResponse } from '@/scoped/server';
import { positiveId } from '@/scoped/task-links';

export async function GET(request: NextRequest, { params }: { params: Promise<{ taskId: string }> }) {
  const taskId = positiveId((await params).taskId);
  if (!taskId) return scopedResponse(404);
  return readAsOperator(request, `/dashboard/tasks/${taskId}/detail`);
}
