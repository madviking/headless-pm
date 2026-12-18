const loopback = new Set(['localhost', '127.0.0.1', '[::1]']);

export function dashboardOrigin(value: string | undefined) {
  try {
    const url = new URL(value ?? '');
    if ((url.protocol === 'https:' || (url.protocol === 'http:' && loopback.has(url.hostname))) &&
        !url.username && !url.password && url.pathname === '/' && !url.search && !url.hash) {
      return url;
    }
  } catch {
    // Invalid settings leave the scoped dashboard unavailable.
  }
  return null;
}
