import 'server-only';

function loopbackOrigin(value: string | undefined) {
  // Require a literal loopback address so no DNS lookup can change the destination.
  if (!value || !/^https?:\/\/(?:127\.0\.0\.1|\[::1\])(?::[0-9]{1,5})?\/?(?![\s\S])/.test(value)) return null;
  try {
    return new URL(value);
  } catch {
    return null;
  }
}

export function localLegacyReadConfig() {
  if ((process.env.DASHBOARD_MODE ?? 'v1') !== 'v1' || process.env.DASHBOARD_V1_AUTO_READ !== '1') {
    return null;
  }
  const origin = loopbackOrigin(process.env.DASHBOARD_ORIGIN);
  const api = loopbackOrigin(process.env.DASHBOARD_V1_API_URL);
  const credential = process.env.API_KEY_HEADLESS_PM || process.env.API_KEY || process.env.HEADLESS_PM_API_KEY;
  if (!origin || !api || origin.origin === api.origin || !credential || /[^\x21-\x7e]/.test(credential)) {
    return null;
  }
  return { origin, api, credential };
}
