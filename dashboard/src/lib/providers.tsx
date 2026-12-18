'use client';

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { useEffect, useState, type ComponentType } from 'react';

export function Providers({ children }: { children: React.ReactNode }) {
  const [Devtools, setDevtools] = useState<ComponentType<{ initialIsOpen?: boolean }> | null>(null);
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 30 * 1000, // 30 seconds (reduced for better real-time updates)
            refetchOnWindowFocus: false,
            refetchOnMount: true, // Allow refetch on mount to start polling
            retry: 1, // Reduce retry attempts
            retryDelay: 1000, // 1 second retry delay
          },
        },
      })
  );

  useEffect(() => {
    if (process.env.NODE_ENV !== 'development') return;
    let active = true;
    // Keep diagnostics loading independent of dashboard hydration and sign-in.
    void import('@tanstack/react-query-devtools').then(({ ReactQueryDevtools }) => {
      if (active) setDevtools(() => ReactQueryDevtools);
    }).catch(() => undefined);
    return () => { active = false; };
  }, []);

  return (
    <QueryClientProvider client={queryClient}>
      {children}
      {Devtools && <Devtools initialIsOpen={false} />}
    </QueryClientProvider>
  );
}
