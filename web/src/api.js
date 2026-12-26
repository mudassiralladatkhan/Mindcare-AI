// API client for MindCare AI 2.0 (/api/v2/*) with automatic refresh & SSE streaming.
const TOKEN_KEY = 'mindcare_v2_access';
const REFRESH_KEY = 'mindcare_v2_refresh';

export function getAccessToken() {
  return localStorage.getItem(TOKEN_KEY) || '';
}

export function setTokens(access, refresh) {
  if (access) localStorage.setItem(TOKEN_KEY, access);
  if (refresh) localStorage.setItem(REFRESH_KEY, refresh);
}

export function clearTokens() {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(REFRESH_KEY);
}

async function rawFetch(path, options = {}) {
  const token = getAccessToken();
  const headers = { ...(options.headers || {}) };
  if (options.body && !(options.body instanceof FormData)) headers['Content-Type'] = 'application/json';
  if (token) headers.Authorization = `Bearer ${token}`;

  const res = await fetch(path, { ...options, headers });
  if (res.status === 401 && localStorage.getItem(REFRESH_KEY) && !options._retried) {
    const r = await fetch('/api/v2/auth/refresh', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: localStorage.getItem(REFRESH_KEY) }),
    });
    if (r.ok) {
      const data = await r.json();
      setTokens(data.access_token, data.refresh_token);
      return rawFetch(path, { ...options, _retried: true });
    }
    clearTokens();
  }
  return res;
}

export async function api(path, options = {}) {
  const res = await rawFetch(path, options);
  const text = await res.text();
  let json = {};
  try {
    json = text ? JSON.parse(text) : {};
  } catch {
    throw new Error('Server is unreachable or returned invalid data.');
  }
  if (!res.ok) {
    throw new Error(json.detail || `Request failed (${res.status})`);
  }
  return json;
}

export async function streamMessage(conversationId, payload, onEvent) {
  const res = await rawFetch(`/api/v2/conversations/${conversationId}/messages/stream`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = 'Streaming failed.';
    try {
      detail = JSON.parse(errText).detail || detail;
    } catch { /* ignore */ }
    throw new Error(detail);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parts = buffer.split('\n\n');
    buffer = parts.pop() || '';
    for (const part of parts) {
      const line = part.split('\n').find((l) => l.startsWith('data: '));
      if (!line) continue;
      try {
        onEvent(JSON.parse(line.slice(6)));
      } catch { /* ignore malformed chunk */ }
    }
  }
}
