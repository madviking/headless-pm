import type { NextRequest } from 'next/server';
import { readAsOperator } from '@/scoped/server';

export async function GET(request: NextRequest) {
  return readAsOperator(request, '/dashboard/model-performance');
}
