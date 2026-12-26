// Small notes this browser keeps: the sign-in, the choices, and mood entries that wait for the server.
// Browsers can block storage, or run out of space. Nothing in here ever throws: what cannot be written is kept in memory
// until the page is closed.

const PREFIX = 'mindcare.';
const OLD_PREFIX = 'mindcare_'; // names used by an earlier version of this page

function createStore(findStorage) {
  const memory = new Map(); // JSON text of the values that could not be written

  function get(key, fallback = null) {
    try {
      const text = memory.has(key) ? memory.get(key) : findStorage().getItem(PREFIX + key);
      return JSON.parse(text) ?? fallback;
    } catch {
      return fallback; // blocked, or the saved value is damaged
    }
  }

  // True only when the value will still be there after a reload.
  function set(key, value) {
    if (value === undefined) {
      remove(key);
      return true;
    }
    const text = JSON.stringify(value);
    try {
      findStorage().setItem(PREFIX + key, text);
      memory.delete(key);
      return true;
    } catch {
      memory.set(key, text);
      return false;
    }
  }

  function remove(key) {
    memory.delete(key);
    try {
      findStorage().removeItem(PREFIX + key);
    } catch { /* blocked, so there was nothing to remove */ }
  }

  function clear() {
    memory.clear();
    try {
      const storage = findStorage();
      const names = Array.from({ length: storage.length }, (_, i) => storage.key(i));
      for (const name of names) if (name.startsWith(PREFIX) || name.startsWith(OLD_PREFIX)) storage.removeItem(name);
    } catch { /* blocked, so there was nothing to remove */ }
  }

  return { get, set, remove, clear };
}

// The storage is looked up each time, because just reading "window.localStorage" can already throw.
export const store = {
  ...createStore(() => globalThis.localStorage),
  session: createStore(() => globalThis.sessionStorage), // forgotten when the tab is closed
};

export function newId() {
  const { crypto } = globalThis;
  if (crypto?.randomUUID) return crypto.randomUUID();
  // Browsers offer randomUUID only on https and localhost, but the page must also work on a plain http address.
  const bytes = crypto?.getRandomValues ? crypto.getRandomValues(new Uint8Array(16)) : Uint8Array.from({ length: 16 }, () => Math.random() * 256);
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  return hex.replace(/^(.{8})(.{4})(.{4})(.{4})(.{12})$/, '$1-$2-$3-$4-$5');
}

// The calendar day where the person is. toISOString() would give yesterday's date in India until 5:30 in the morning.
export function localDate(date = new Date()) {
  const two = (n) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;
}
