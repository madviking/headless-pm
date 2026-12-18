import type { NextRequest } from 'next/server';
import { scopedResponse, writePlanningActionAsOperator } from '@/scoped/server';
import { positiveId } from '@/scoped/task-links';

export async function POST(request: NextRequest, { params }: {
  params: Promise<{ taskId: string; action: string }>;
}) {
  const { taskId, action } = await params;
  const id = positiveId(taskId);
  if (!id || (action !== 'release' && action !== 'block' && action !== 'unblock')) return scopedResponse(404);
  return writePlanningActionAsOperator(request, id, action);
}
