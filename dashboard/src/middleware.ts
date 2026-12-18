import { NextResponse, type NextRequest } from 'next/server';
import { dashboardOrigin } from '@/scoped/origin';

export function middleware(request: NextRequest) {
  const mode = process.env.DASHBOARD_MODE ?? 'v1';
  if (mode !== 'v1' && mode !== 'v2') return new NextResponse(null, { status: 503 });
  const scoped = mode === 'v2';
  const page = request.nextUrl.pathname;
  if (scoped && !['/', '/tasks', '/scoped', '/agents', '/analytics', '/health'].includes(page)) {
    const origin = dashboardOrigin(process.env.DASHBOARD_ORIGIN);
    if (!origin) return new NextResponse(null, { status: 503 });
    return NextResponse.redirect(new URL('/scoped', origin));
  }
  if (!scoped && page === '/scoped') {
    return new NextResponse(null, { status: 404 });
  }
  return NextResponse.next();
}

export const config = {
  matcher: ['/((?!api/|_next/|favicon.ico).*)'],
};
