const legacyPrefix = 'headless-pm-draft:';
const prefix = 'headless-pm-sealed-draft:';
// An edit already encrypting must never recreate a draft after it is cleared.
const writes = new Map<string, symbol>();
const encoder = new TextEncoder();

function removeFromStorage(matches: (key: string) => boolean) {
  try {
    for (const key of Object.keys(sessionStorage)) {
      if (matches(key)) sessionStorage.removeItem(key);
    }
  } catch { /* Browser storage is optional. */ }
}

export function removeLegacyPlanningDrafts() {
  removeFromStorage((key) => key.startsWith(legacyPrefix));
}

export function reconcilePlanningDrafts(keepScope?: string) {
  const keepPrefix = keepScope && `${prefix}${keepScope}:`;
  for (const key of writes.keys()) {
    if (!keepPrefix || !key.startsWith(keepPrefix)) writes.delete(key);
  }
  removeFromStorage((key) => key.startsWith(prefix) && (!keepPrefix || !key.startsWith(keepPrefix)));
}

function decode(value: string) {
  return Uint8Array.from(atob(value), (char) => char.charCodeAt(0));
}

function encode(bytes: Uint8Array) {
  return btoa(String.fromCharCode(...bytes));
}

export function planningDraft(scope: string, taskId: number, draftKey?: string) {
  const storageKey = `${prefix}${scope}:${taskId}`;
  const additionalData = encoder.encode(storageKey);

  function getKey() {
    return draftKey &&
      crypto.subtle.importKey('raw', decode(draftKey), 'AES-GCM', false, ['encrypt', 'decrypt']);
  }

  return {
    async read() {
      try {
        const stored = sessionStorage.getItem(storageKey);
        const key = stored && await getKey();
        if (!key || !stored) return '';
        const [iv, encrypted] = stored.split('.');
        const plaintext = await crypto.subtle.decrypt({
          name: 'AES-GCM', iv: decode(iv), additionalData,
        }, key, decode(encrypted));
        return new TextDecoder().decode(plaintext);
      } catch {
        return '';
      }
    },
    async write(notes: string) {
      const edit = Symbol();
      writes.set(storageKey, edit);
      try {
        if (!notes) {
          sessionStorage.removeItem(storageKey);
          return;
        }
        const key = await getKey();
        if (!key) return;
        const iv = crypto.getRandomValues(new Uint8Array(12));
        const encrypted = await crypto.subtle.encrypt({
          name: 'AES-GCM', iv, additionalData,
        }, key, encoder.encode(notes));
        if (writes.get(storageKey) === edit) {
          sessionStorage.setItem(storageKey, `${encode(iv)}.${encode(new Uint8Array(encrypted))}`);
        }
      } catch {
        /* The draft remains in the current view when browser storage is unavailable. */
      } finally {
        if (writes.get(storageKey) === edit) writes.delete(storageKey);
      }
    },
  };
}
