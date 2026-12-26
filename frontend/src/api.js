// Everything the page asks the server. Each function gives back what the server answers, unchanged, or throws an ApiError
// whose message can be shown as it is. There are no made-up answers in here.
import { API_BASE } from './config.js';
import { newId, store } from './store.js';
import localLibrary from './wellness-library.json' with { type: 'json' };

const CHAT_SECONDS = 15;
const OTHER_SECONDS = 5;

const OFFLINE = 'We can\'t reach the MindCare server right now.';
const TOO_SLOW = 'The server took too long to answer.';
const NOT_STARTED = 'Please agree to the data notice on the Chat page first.';
const UNCLEAR = 'Something went wrong on our side. Please try again in a moment.';

export class ApiError extends Error {
  // offline: the server could not be reached or was too slow, so trying again later can help.
  // timedOut: the request did leave this device, so the server may have received it.
  constructor(message, { status = 0, offline = false, timedOut = false } = {}) {
    super(message);
    this.name = 'ApiError';
    Object.assign(this, { status, offline, timedOut });
  }
}

const tell = (name, detail) => window.dispatchEvent(new CustomEvent(name, { detail }));

async function request(path, { method = 'GET', body, token, seconds = OTHER_SECONDS } = {}) {
  const headers = {};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (token) headers.Authorization = `Bearer ${token}`;

  const stop = new AbortController();
  const timer = setTimeout(() => stop.abort(), seconds * 1000);
  let response;
  let text;
  try {
    response = await fetch(API_BASE + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), signal: stop.signal });
    text = await response.text();
  } catch {
    const timedOut = stop.signal.aborted;
    throw new ApiError(timedOut ? TOO_SLOW : OFFLINE, { offline: true, timedOut });
  } finally {
    clearTimeout(timer);
  }

  let answer;
  try {
    answer = JSON.parse(text);
  } catch {
    // Not from MindCare: the proxy in front of it says that nobody is home.
    throw new ApiError(OFFLINE, { status: response.status, offline: true });
  }
  if (!response.ok) {
    throw new ApiError(typeof answer?.detail === 'string' ? answer.detail : UNCLEAR, { status: response.status });
  }
  return answer;
}

// ---------- The person using this browser ----------

const token = () => store.get('token');

async function personal(path, options = {}) {
  const used = token();
  if (!used) throw new ApiError(NOT_STARTED, { status: 401 });
  try {
    return await request(path, { ...options, token: used });
  } catch (error) {
    // A slow answer to an old sign-in must not end a newer one.
    if (error.status === 401 && token() === used) signOut();
    throw error;
  }
}

function signOut() {
  store.set('oldToken', token()); // it opens nothing any more, but it can still delete the earlier record
  for (const key of ['token', 'personId', 'sessionId', 'consent']) store.remove(key);
  tell('mindcare:signed-out');
}

async function start() {
  const answer = await request('/api/session', { method: 'POST', body: { consent_given: true } });
  store.set('token', answer.access_token);
  store.set('personId', answer.patient_id);
  store.set('sessionId', answer.session_id);
  store.set('consent', true);
  tell('mindcare:session', { reason: 'started' });
  return answer;
}

async function load() {
  const used = token();
  const answer = await personal('/api/session');
  if (answer.access_token && token() === used) store.set('token', answer.access_token); // lasts longer than the old one
  store.set('personId', answer.patient_id);
  store.set('sessionId', answer.session_id);
  store.set('consent', answer.consent_given);
  return answer;
}

async function newChat() {
  const answer = await personal('/api/session/new', { method: 'POST' });
  store.set('sessionId', answer.session_id);
  tell('mindcare:session', { reason: 'new chat' });
  return answer;
}

async function setConsent(given) {
  if (given && !token()) return start();
  const answer = await personal('/api/consent', { method: 'PUT', body: { consent_given: given } });
  store.set('consent', answer.consent_given);
  tell('mindcare:consent', { given: answer.consent_given });
  return answer;
}

// Only the fields the server knows, so that nothing else (a file name, for example) leaves this device by accident.
function voiceFields(voice) {
  if (!voice) return null;
  const names = ['transcript', 'pitch_mean_hz', 'pitch_variability', 'speaking_rate_wpm', 'energy_rms', 'pause_ratio', 'duration_seconds'];
  return Object.fromEntries(names.map((name) => [name, voice[name] ?? null]));
}

async function chat({ message, voice = null, mood = null, allowExternalAi = store.get('externalAi') === true }) {
  const answer = await personal('/api/chat', {
    method: 'POST',
    seconds: CHAT_SECONDS,
    body: {
      message,
      session_id: store.get('sessionId'),
      voice_input: voiceFields(voice),
      self_reported_mood: mood,
      allow_external_ai: allowExternalAi,
    },
  });
  if (answer.session_id) store.set('sessionId', answer.session_id);
  return answer;
}

// ---------- Mood entries, which may have to wait for the server ----------

const SAME_ENTRY = ['log_date', 'mood_score', 'sleep_hours', 'sleep_quality', 'stress_level', 'reflection_note'];
const activitiesOf = (log) => JSON.stringify([...(log.activities ?? [])].sort());
const sameEntry = (a, b) => SAME_ENTRY.every((key) => (a[key] ?? null) === (b[key] ?? null)) && activitiesOf(a) === activitiesOf(b);

export function pendingMoodLogs() {
  const saved = store.get('pendingMoodLogs', []);
  return Array.isArray(saved) ? saved : [];
}

// The server's answer, or { queued: true, kept } when the server could not be reached. The entry then waits in this
// browser and flushPendingMoodLogs() sends it later. kept is false when it will not survive closing the page.
async function saveMoodLog(log) {
  try {
    return await personal('/api/mood/daily', { method: 'POST', body: log });
  } catch (error) {
    if (!error.offline) throw error;
    const waiting = pendingMoodLogs();
    const entry = waiting.find((other) => sameEntry(other, log)) ?? { id: newId(), created_at: new Date().toISOString(), ...log };
    const kept = store.set('pendingMoodLogs', [entry, ...waiting.filter((other) => other !== entry)]);
    return { queued: true, kept, log: null, alert: null };
  }
}

let flushing = null;
const refused = new Set(); // entries the server did not accept: not tried again until the page is reloaded

// Sends the entries that were saved while the server was away. Resolves to { sent, waiting, alerts, problem }.
export function flushPendingMoodLogs() {
  flushing ??= flush().finally(() => { flushing = null; });
  return flushing;
}

async function flush() {
  const result = { sent: 0, waiting: 0, alerts: [], problem: null };
  const todo = pendingMoodLogs().filter((entry) => !refused.has(entry.id));
  if (todo.length && token() && store.get('consent') === true) {
    try {
      // If only the answer got lost last time, the server already has the entry.
      const { logs } = await personal('/api/mood/daily?limit=366');
      for (const entry of todo.reverse()) { // the oldest first
        if (!logs.some((saved) => sameEntry(saved, entry))) {
          const { id, created_at, ...log } = entry;
          let answer;
          try {
            answer = await personal('/api/mood/daily', { method: 'POST', body: log });
          } catch (error) {
            if (error.offline || error.status === 401 || error.status >= 500) throw error;
            answer = { saved: false, note: error.message };
          }
          if (answer.alert) result.alerts.push(answer.alert);
          if (answer.saved === false) {
            refused.add(id);
            result.problem = answer.note;
            continue;
          }
        }
        // Read again: another entry may have been added in the meantime.
        store.set('pendingMoodLogs', pendingMoodLogs().filter((other) => other.id !== entry.id));
        result.sent += 1;
      }
    } catch { /* the server is away again: the rest keeps waiting */ }
  }
  result.waiting = pendingMoodLogs().length;
  if (result.sent) tell('mindcare:mood-saved', { sent: result.sent });
  return result;
}

// ---------- Exercises ----------

async function library() {
  try {
    return await request('/api/wellness/library');
  } catch {
    return localLibrary; // the same list, kept in the page
  }
}

const mayHaveServerData = () => Boolean(token() || store.get('oldToken'));

async function deleteData() {
  let answer = { deleted: true };
  const old = store.get('oldToken');
  if (old) {
    // 401: the earlier record is already gone, so there is nothing left to delete.
    await request('/api/me', { method: 'DELETE', token: old }).catch((error) => { if (error.status !== 401) throw error; });
    store.remove('oldToken');
  }
  if (token()) answer = await personal('/api/me', { method: 'DELETE' });
  store.clear();
  tell('mindcare:erased');
  return answer;
}

// ---------- The therapist screen, with its own sign-in ----------

const THERAPIST = '/api/dashboard/therapist';

async function asTherapist(path, options = {}) {
  const used = store.session.get('therapistToken');
  if (!used) throw new ApiError('Please sign in first.', { status: 401 });
  try {
    return await request(path, { ...options, token: used });
  } catch (error) {
    if (error.status === 401 && store.session.get('therapistToken') === used) store.session.remove('therapistToken');
    throw error;
  }
}

const therapist = {
  signedIn: () => Boolean(store.session.get('therapistToken')),
  status: () => request('/api/dashboard/status'),
  async login(password) {
    const { access_token } = await request('/api/dashboard/login', { method: 'POST', body: { password } });
    store.session.set('therapistToken', access_token);
  },
  logout: () => store.session.remove('therapistToken'),
  triage: () => asTherapist(`${THERAPIST}/triage`),
  trend: (id) => asTherapist(`/api/dashboard/patient/${encodeURIComponent(id)}/mood-trend`),
  crisisLog: (openOnly = false) => asTherapist(`${THERAPIST}/crisis-log?open_only=${Boolean(openOnly)}`),
  acknowledge: (id) => asTherapist(`${THERAPIST}/crisis-log/${encodeURIComponent(id)}/acknowledge`, { method: 'POST' }),
  sample: () => request('/api/dashboard/sample'),
};

// Only addresses under /api are passed on to the server, so its own /health page is out of reach from here.
async function health() {
  const { services } = await request('/api/info');
  return { status: services.database.online ? 'healthy' : 'degraded' };
}

const post = (path) => (body) => personal(path, { method: 'POST', body });

export const api = {
  signedIn: () => Boolean(token()),
  mayHaveServerData,
  start,
  load,
  newChat,
  setConsent,
  chat,
  questionnaire: (name, answers) => personal(`/api/assessment/${name}`, { method: 'POST', body: { answers } }),
  latestQuestionnaires: () => personal('/api/assessment/latest'),
  saveMoodLog,
  moodLogs: (limit = 30) => personal(`/api/mood/daily?limit=${limit}`),
  // The server groups the chat messages by day, so it needs to know when the person's day starts.
  moodPatterns: () => personal(`/api/mood/patterns?utc_offset_minutes=${-new Date().getTimezoneOffset()}`),
  addJournal: post('/api/journal'),
  journal: () => personal('/api/journal?limit=500'),
  library,
  recommend: (body) => request('/api/wellness/recommend', { method: 'POST', body, token: token() }),
  feedback: post('/api/wellness/feedback'),
  exportData: () => personal('/api/me/export'),
  deleteData,
  info: () => request('/api/info'),
  health,
  demo: (body) => request('/api/demo', { method: 'POST', body, seconds: CHAT_SECONDS }),
  therapist,
};
