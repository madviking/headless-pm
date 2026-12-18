'use client';

import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { connectLocalLegacyReads, HeadlessPMClient, setLegacyCredential } from '@/lib/api/client';

export function LegacyAccess({ children, tryLocalReads }: { children: ReactNode; tryLocalReads: boolean }) {
  const [hydrated, setHydrated] = useState(false);
  const [authorized, setAuthorized] = useState(false);
  const [localAccess, setLocalAccess] = useState<'checking' | 'ready' | 'unavailable'>(
    tryLocalReads ? 'checking' : 'unavailable',
  );
  const [connecting, setConnecting] = useState(false);
  const [error, setError] = useState('');
  const credentialInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setHydrated(true);
    if (!tryLocalReads) return;
    const request = new AbortController();
    connectLocalLegacyReads(request.signal).then(
      () => { if (!request.signal.aborted) setLocalAccess('ready'); },
      () => {
        if (request.signal.aborted) return;
        setLocalAccess('unavailable');
        setError('Could not open the local read connection. You can connect with a v1 API key.');
      },
    );
    return () => request.abort();
  }, [tryLocalReads]);

  async function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const input = credentialInput.current;
    if (!hydrated || connecting || !input?.value) return;
    const credential = input.value;
    input.value = '';

    setConnecting(true);
    setError('');
    try {
      await new HeadlessPMClient(undefined, credential).getTasks();
      setLegacyCredential(credential);
      setAuthorized(true);
    } catch {
      setError('Could not connect to the legacy API. Check the URL and v1 key.');
    } finally {
      setConnecting(false);
    }
  }

  const keyForm = (
    <>
      <form onSubmit={connect} autoComplete="off" className="space-y-3 rounded-lg border p-5">
        <Label htmlFor="legacy-credential">Legacy v1 API key</Label>
        {/* The password is read through its ref so native form submission cannot serialize it. */}
        <Input ref={credentialInput} id="legacy-credential" type="password" autoComplete="off" required disabled={!hydrated || connecting} />
        <Button type="submit" disabled={!hydrated || connecting}>Connect</Button>
        <noscript><p>Enable JavaScript to connect to the legacy API.</p></noscript>
      </form>
      {error && <p role="alert" className="text-red-700">{error}</p>}
    </>
  );

  if (localAccess === 'ready' || authorized) {
    return (
      <>
        {localAccess === 'ready' && !authorized && (
          <details className="container mx-auto max-w-xl px-4 py-3">
            <summary className="cursor-pointer text-sm">Local read access. Enter a key to edit.</summary>
            <div className="space-y-2 pt-2">{keyForm}</div>
          </details>
        )}
        {children}
      </>
    );
  }

  return (
    <main className="container mx-auto max-w-xl space-y-6 px-4 py-10">
      <h1 className="text-3xl font-bold">Headless PM dashboard</h1>
      {localAccess === 'checking' ? (
        <>
          <p role="status">Connecting to the local dashboard…</p>
          <noscript><p>Enable JavaScript to connect to the legacy API.</p></noscript>
        </>
      ) : keyForm}
    </main>
  );
}
