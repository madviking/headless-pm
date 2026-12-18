import type { NextRequest } from 'next/server';
import { readProofAsOperator, scopedResponse } from '@/scoped/server';
import { positiveId } from '@/scoped/task-links';

export async function GET(request: NextRequest, { params }: {
  params: Promise<{ taskId: string; submissionId: string }>;
}) {
  const { taskId, submissionId } = await params;
  const task = positiveId(taskId);
  const submission = positiveId(submissionId);
  if (!task || !submission) return scopedResponse(404);
  return readProofAsOperator(request, task, submission);
}
