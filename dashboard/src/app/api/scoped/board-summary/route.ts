import type { NextRequest } from 'next/server';
import { readAsOperator } from '@/scoped/server';

export function GET(request: NextRequest) {
  return readAsOperator(request, '/dashboard/board-summary');
}
