// The mood dashboard, settings, therapist screen and helpline directory. Pure calculations are tested directly. The
// screens run on a very small fake page, with the real api.js talking to a fake server. Start with: npm test
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test, { beforeEach, mock } from 'node:test';

process.env.TZ = 'Asia/Kolkata';
const NOW = new Date('2026-12-24T00:30:00+05:30'); // half past midnight in India is still 23 December in UTC
const TODAY = '2026-12-24';

// ---------- A very small page ----------

class FakeNode extends EventTarget {
  constructor(tag = 'div') {
    super();
    Object.assign(this, { tagName: tag.toUpperCase(), childNodes: [], attributes: {}, dataset: new Proxy({}, { set: (data, key, value) => Reflect.set(data, key, String(value)) }), style: {}, hidden: false, disabled: false, checked: false, value: '', className: '' });
  }
  get children() { return this.childNodes.filter((c) => c instanceof FakeNode); }
  get textContent() { return this.childNodes.map((c) => (c instanceof FakeNode ? c.textContent : c)).join(''); }
  set textContent(text) { this.childNodes = text === '' ? [] : [String(text)]; }
  set innerHTML(_) { throw new Error('innerHTML must not be used'); }
  append(...nodes) { this.childNodes.push(...nodes.flatMap((n) => (n instanceof FakeNode ? (n.tagName === 'FRAGMENT' ? n.childNodes : n) : String(n)))); }
  replaceChildren(...nodes) { this.childNodes = []; this.append(...nodes); }
  setAttribute(name, value) {
    this.attributes[name] = String(value);
    if (['value', 'type', 'name', 'id'].includes(name)) this[name] = String(value);
  }
  getAttribute(name) { return this.attributes[name] ?? null; }
  toggleAttribute(name, on) { if (on) this.attributes[name] = ''; else delete this.attributes[name]; }
  all(match) { return this.children.flatMap((c) => [...(match(c) ? [c] : []), ...c.all(match)]); }
  querySelectorAll(selector) {
    const [, name] = /^input\[name="(\w+)"\]:checked$/.exec(selector);
    return this.all((n) => n.name === name && n.checked);
  }
  querySelector() { return null; }
  contains() { return false; }
  get isConnected() { return true; }
  focus() { document.activeElement = this; }
  remove() {}
  click() { if (!this.disabled) this.dispatchEvent(new Event('click')); }
  reset() { for (const n of this.all(() => true)) n.checked = false; for (const id of FIELDS) byId(id).value = ''; }
}

const FIELDS = ['formSleepHours', 'formNote', 'patternInput'];
let nodes;
let server;     // path -> answer, or a function of (body, url), or an Error for "not reachable"
let requests;
let opened;     // exercises that were opened
let printed;
let downloads;
const byId = (id) => nodes.get(id) ?? nodes.set(id, new FakeNode()).get(id);
const text = (id) => byId(id).textContent;
// Timers of a minute (toasts, download links) must not keep the test run alive.
const realTimeout = globalThis.setTimeout;
globalThis.setTimeout = (run, ms) => {
  const timer = realTimeout(run, ms);
  return ms >= 1000 ? timer.unref() : timer;
};
const wait = () => new Promise((resolve) => { setTimeout(resolve, 5); });

globalThis.window = Object.assign(new EventTarget(), { setInterval() {}, print() { printed.push(text('printReport')); } });
globalThis.document = Object.assign(new EventTarget(), {
  getElementById: byId,
  createElement: (tag) => new FakeNode(tag),
  createElementNS: (_, tag) => new FakeNode(tag),
  createDocumentFragment: () => new FakeNode('fragment'),
  querySelector: (selector) => byId(selector),
  body: new FakeNode('body'),
  activeElement: null,
});
function fakeStorage() {
  const data = new Map();
  return {
    full: false,
    getItem: (k) => data.get(k) ?? null, removeItem: (k) => data.delete(k), key: (i) => [...data.keys()][i],
    setItem(k, v) { if (this.full) throw new Error('full'); data.set(k, v); },
    get length() { return data.size; },
  };
}
globalThis.fetch = async (url, { method = 'GET', body } = {}) => {
  const path = url.split('?')[0];
  requests.push({ method, path, url, body: body && JSON.parse(body) });
  let answer = server[`${method} ${path}`] ?? new Error('not reachable');
  if (typeof answer === 'function') answer = answer(body && JSON.parse(body));
  if (answer instanceof Error) throw answer;
  const { status = 200, ...data } = answer;
  return { ok: status < 400, status, text: async () => JSON.stringify(data) };
};
URL.createObjectURL = (blob) => { downloads.push(blob); return 'blob:x'; };
URL.revokeObjectURL = () => { downloads.revoked = true; };

globalThis.openedExercise = (what) => opened.push(what);
registerHooks({
  resolve(name, context, next) {
    if (name !== './exercises.js') return next(name, context);
    const code = 'export const openExercise = (id) => openedExercise(id); export const openBreathing = () => openedExercise("breathing");';
    return { url: `data:text/javascript,${encodeURIComponent(code)}`, shortCircuit: true };
  },
});

const charts = await import('../src/charts.js');
const dash = await import('../src/dashboard.js');
const settings = await import('../src/settings.js');
const therapist = await import('../src/therapist.js');
const safety = await import('../src/safety.js');
const { store } = await import('../src/store.js');
const { flushPendingMoodLogs } = await import('../src/api.js');
const { helplines } = await import('../src/crisis.js');

const log = (log_date, mood_score, more = {}) => ({
  log_id: `${log_date}-${mood_score}`, log_date, mood_score, sleep_hours: null, sleep_quality: null, stress_level: null, activities: [],
  reflection_note: null, created_at: `${log_date}T10:00:00Z`, ...more,
});
const PATTERNS = { insights: [], daily_sentiment: [], dominant_state: null };

beforeEach(() => {
  window.dispatchEvent(new CustomEvent('mindcare:erased')); // forget what the test before had loaded
  store.clear();
  mock.timers.reset();
  mock.timers.enable({ apis: ['Date'], now: NOW });
  nodes = new Map();
  requests = [];
  opened = [];
  printed = [];
  downloads = [];
  globalThis.localStorage = fakeStorage();
  globalThis.sessionStorage = fakeStorage();
  server = { 'GET /api/mood/daily': { logs: [] }, 'GET /api/mood/patterns': PATTERNS, 'GET /api/journal': { entries: [] } };
});

function signIn() {
  store.set('token', 't');
  store.set('consent', true);
}

const view = (name) => window.dispatchEvent(new CustomEvent('mindcare:view', { detail: { view: name } }));

// Every screen listens on the same window for the whole run, so each is started once per test on fresh elements.
async function open(name, start) {
  globalThis.window = Object.assign(new EventTarget(), { setInterval() {}, print: window.print });
  start();
  view(name);
  await wait();
}

const openDashboard = () => {
  byId('dashboardView').hidden = false;
  byId('formMood').value = '6';
  return open('dashboardView', dash.initDashboard);
};

function choose(name, value) {
  const input = new FakeNode('input');
  Object.assign(input, { name, value, checked: true });
  byId('moodForm').append(input);
}

async function submit(id) {
  const event = new Event('submit', { cancelable: true });
  byId(id).dispatchEvent(event);
  await wait();
  return event;
}

function moveMood(value) {
  byId('formMood').value = String(value);
  byId('formMood').dispatchEvent(new Event('input'));
}

const findButton = (id, label) => byId(id).all((n) => n.tagName === 'BUTTON' && n.textContent.includes(label))[0];

// ---------- Calculations ----------

test('one set of words for mood scores', () => {
  const words = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map(dash.moodLabel);
  assert.deepEqual(words, ['very low', 'very low', 'low', 'low', 'in between', 'in between', 'good', 'good', 'very good', 'very good']);
  assert.equal(dash.moodLabel(null), '');
});

test('the streak counts days, not entries, up to today or yesterday', () => {
  const days = (...dates) => dates.map((d) => log(d, 5));
  assert.equal(dash.streakDays(days(TODAY, TODAY, TODAY, TODAY, TODAY), TODAY), 1);
  assert.equal(dash.streakDays(days('2026-12-23', '2026-12-22'), TODAY), 2);
  assert.equal(dash.streakDays(days(TODAY, '2026-12-22'), TODAY), 1);
  assert.equal(dash.streakDays(days('2026-12-22', '2026-12-21'), TODAY), 0);
  assert.equal(dash.streakDays(days('2027-01-01', '2026-12-31', '2026-12-30'), '2027-01-01'), 3);
  assert.equal(dash.streakDays([], TODAY), 0);
});

test('average sleep uses only entries with a value, and 0 hours is a value', () => {
  assert.deepEqual(dash.averageSleep([log(TODAY, 5), log(TODAY, 5, { sleep_hours: 0 }), log(TODAY, 5, { sleep_hours: 8 })]), { hours: 4, entries: 2 });
  assert.equal(dash.averageSleep([log(TODAY, 5)]), null);
});

test('the form needs a mood, keeps 0 hours, and leaves the rest unanswered', () => {
  const empty = { mood: null, sleepHours: '', sleepQuality: undefined, stressLevel: undefined, activities: [], note: '  ' };
  assert.equal(dash.readMoodForm(empty, TODAY).field, 'mood');
  assert.deepEqual(dash.readMoodForm({ ...empty, mood: '2' }, TODAY).log,
    { log_date: TODAY, mood_score: 2, sleep_hours: null, sleep_quality: null, stress_level: null, activities: [], reflection_note: null });
  assert.equal(dash.readMoodForm({ ...empty, mood: '2', sleepHours: '0' }, TODAY).log.sleep_hours, 0);
  for (const sleepHours of ['30', '-1', 'unreadable']) assert.equal(dash.readMoodForm({ ...empty, mood: '2', sleepHours }, TODAY).field, 'sleep');
});

test('therapists see a possible danger by its name, and nobody gets a diagnosis', () => {
  assert.equal(therapist.topicText('Suicidal'), 'Possible thoughts of suicide');
  assert.equal(therapist.topicText('Depression'), 'Low mood');
  assert.doesNotMatch(therapist.topicText('Personality Disorder'), /disorder/i);
  assert.equal(therapist.topicText(null), 'Not known yet');
});

test('chart lines stop at missing days, and unknown values are not drawn', () => {
  const known = charts.knownPoints([{ date: '2026-12-05', value: 4 }, { date: '2026-12-01', value: 0 }, { date: '2026-12-02', value: 3 },
    { date: '2026-12-03', value: null }, { date: undefined, value: 5 }]);
  assert.deepEqual(known.map((p) => p.value), [0, 3, 4]);
  assert.deepEqual(charts.runsOfDays(known).map((run) => run.length), [2, 1]);
  assert.match(charts.describePoints('Mood', known), /3 values from 1 Dec to 5 Dec\. Lowest 0, highest 4, latest 4/);
});

test('two entries on one day are one point: average mood, last sleep given', () => {
  assert.deepEqual(dash.byDay([log(TODAY, 8), log(TODAY, 4, { sleep_hours: 0 }), log('2026-12-20', 5)]),
    [{ date: TODAY, mood: 6, sleep: 0 }, { date: '2026-12-20', mood: 5, sleep: null }]);
});

test('helplines are closed or open by the clock in India', () => {
  const icall = helplines.find((h) => h.id === 'icall');
  const at = (when) => safety.openState(icall, new Date(when));
  assert.equal(at('2026-12-24T02:00:00+05:30'), 'closed');
  assert.equal(at('2026-12-24T07:59:00+05:30'), 'closed');
  assert.equal(at('2026-12-24T08:00:00+05:30'), 'open');
  assert.equal(at('2026-12-26T20:59:00+05:30'), 'open');   // Saturday
  assert.equal(at('2026-12-26T21:00:00+05:30'), 'closed');
  assert.equal(at('2026-12-27T12:00:00+05:30'), 'closed'); // Sunday
  assert.equal(at('2026-12-28T03:00:00Z'), 'open');        // Monday 8:30 in India, still Sunday evening in New York
  assert.equal(safety.openState(helplines.find((h) => h.id === 'emergency')), 'open');
  assert.equal(safety.openState(helplines.find((h) => h.id === 'sneha')), 'unknown');
  assert.equal(safety.openState({ always_open: false, hours: 'Monday to Friday, 12 PM to 12 AM' }, new Date('2026-12-24T23:00:00+05:30')), 'open');
});

// ---------- Mood dashboard ----------

test('a new person sees no numbers and no invented data', async () => {
  await openDashboard();
  for (const id of ['kpiMood', 'kpiSleep', 'kpiStreak', 'kpiState']) {
    assert.equal(text(id), '–');
    assert.match(text(`${id}Note`), /agree to the data notice/);
  }
  assert.equal(byId('logsTableBody').children.length, 0);
  assert.deepEqual(requests, []);

  signIn();
  await openDashboard();
  assert.equal(text('kpiMood'), '–');
  assert.match(text('sleepMoodChart'), /will appear here/);
  assert.match(text('sentimentChart'), /will appear here/);
  assert.match(text('patternList'), /You have 0, so 4 more are needed/);
});

test('a failed request is not shown as "no entries"', async () => {
  signIn();
  server = {};
  await openDashboard();
  assert.match(text('kpiMoodNote'), /could not be loaded/);
  assert.match(text('logsEmpty'), /could not be loaded/);
  assert.match(text('journalEmpty'), /could not be loaded/);
});

test('real entries: numbers, charts, table, patterns and journal', async () => {
  signIn();
  server['GET /api/mood/daily'] = { logs: [log('2026-12-10', 9, { sleep_hours: 6.5, sleep_quality: 'Restless', activities: ['Exercise'], reflection_note: 'sad <img src=x onerror=alert(1)> ok' }),
    log('2026-10-01', 2, { sleep_hours: 1 })] };
  server['GET /api/mood/patterns'] = { insights: ['A real pattern.'], dominant_state: { state: 'SYMPATHETIC', percent: 75, messages: 4 },
    daily_sentiment: [{ date: '2026-12-10', average: -0.4, messages: 2 }, { date: '2026-12-12', average: null, messages: 1 }] };
  server['GET /api/journal'] = { entries: [{ entry_id: '1', kind: 'exercise', title: 'Three good moments', text: '<b>tea</b>', created_at: '2026-12-23T20:00:00Z' }] };
  await openDashboard();
  assert.equal(text('kpiMood'), '9 / 10');
  assert.match(text('kpiMoodNote'), /10 Dec 2026: very good\. No entry for today/);
  assert.equal(text('kpiSleep'), '6.5 hours');
  assert.match(text('kpiSleepNote'), /1 entry with sleep hours/);
  assert.equal(text('kpiStreak'), '–');
  assert.equal(text('kpiState'), 'Alert or on edge');
  assert.match(text('kpiStateNote'), /75% of 4/);
  assert.equal(text('patternList'), 'A real pattern.');
  assert.match(text('journalList'), /Three good moments24 Dec 2026, from an exercise<b>tea<\/b>/);
  assert.equal(byId('logsTableBody').children.length, 2);
  assert.match(text('logsTableBody'), /6\.5 hours, Restless–Exercisesad <img src=x onerror=alert\(1\)> ok/);
  assert.equal(text('logsCount'), '2 entries on 2 days');
  const pictures = byId('sleepMoodChart').all((n) => n.tagName === 'SVG');
  assert.equal(pictures.length, 2);
  assert.equal(pictures[0].attributes['aria-label'], 'Mood, 1 to 10: 9 out of 10 on 10 Dec.');
  assert.match(byId('sentimentChart').all((n) => n.tagName === 'SVG')[0].attributes['aria-label'], /-0\.4/);
});

test('saving: nothing is preselected, Enter does not reload, and the entry gets the date in India', async () => {
  signIn();
  let sent;
  server['POST /api/mood/daily'] = (body) => { sent = body; server['GET /api/mood/daily'] = { logs: [log(TODAY, 3)] }; return { log: log(TODAY, 3), alert: null, saved: true }; };
  await openDashboard();
  assert.equal(text('formMoodValue'), 'Not chosen yet');
  const event = await submit('moodForm');
  assert.ok(event.defaultPrevented);
  assert.equal(sent, undefined);
  assert.match(text('formMessage'), /choose how you feel/);

  moveMood(3);
  assert.equal(text('formMoodValue'), '3 / 10, low');
  byId('formSleepHours').value = '0';
  choose('sleepQuality', 'Hardly at all');
  choose('activities', 'Breathing or meditation');
  await submit('moodForm');
  assert.deepEqual(sent, { log_date: TODAY, mood_score: 3, sleep_hours: 0, sleep_quality: 'Hardly at all', stress_level: null,
    activities: ['Breathing or meditation'], reflection_note: null });
  assert.equal(text('formMessage'), 'Saved on the server.');
  assert.equal(text('formMoodValue'), 'Not chosen yet');
  assert.equal(text('kpiMood'), '3 / 10');
  assert.equal(text('kpiMoodNote'), 'Today: low');
  assert.equal(text('kpiStreak'), '1 day');
});

test('server away: kept on this device, shown as such, and sent later', async () => {
  signIn();
  await openDashboard();
  moveMood(7);
  await submit('moodForm');
  assert.match(text('formMessage'), /saved on this device only/);
  assert.match(text('logsTableBody'), /On this device only7 \/ 10, good/);

  server['POST /api/mood/daily'] = () => { server['GET /api/mood/daily'] = { logs: [log(TODAY, 7)] }; return { log: log(TODAY, 7), alert: null, saved: true }; };
  await flushPendingMoodLogs();
  await wait();
  assert.deepEqual(store.get('pendingMoodLogs', []), []);
  assert.equal(byId('logsTableBody').children.length, 1);
  assert.doesNotMatch(text('logsTableBody'), /this device/);
});

test('server away and browser storage full: the person is told that it can be lost', async () => {
  signIn();
  await openDashboard();
  moveMood(7);
  localStorage.full = true;
  await submit('moodForm');
  assert.match(text('formMessage'), /If you close the page, it is lost/);
  assert.doesNotMatch(text('formMessage'), /saved/i);
});

test('refused by the server or without consent: "Not saved", and the form keeps its content', async () => {
  signIn();
  server['POST /api/mood/daily'] = { status: 422, detail: 'The date must be today.' };
  await openDashboard();
  moveMood(7);
  await submit('moodForm');
  assert.match(text('formMessage'), /^Not saved\. The date must be today\./);
  assert.equal(byId('formMood').dataset.chosen, 'true');

  store.set('consent', false);
  requests = [];
  await submit('moodForm');
  assert.match(text('formMessage'), /^Not saved\. We only store entries after you agree/);
  assert.ok(!requests.some((r) => r.method === 'POST'));
});

test('a note or a mood of 1 that shows danger opens the helplines, even without consent and server', async () => {
  server = {};
  await openDashboard();
  moveMood(5);
  byId('formNote').value = 'I want to kill myself';
  await submit('moodForm');
  assert.equal(byId('alertModal').hidden, false);
  assert.match(text('alertModalHelplines'), /112/);

  await openDashboard();
  store.remove('alert');
  byId('alertBanner').hidden = true;
  byId('formNote').value = '';
  moveMood(1);
  await submit('moodForm');
  assert.equal(byId('alertBanner').hidden, false);
});

test('an observation is stored in the journal with the kind "pattern"', async () => {
  signIn();
  server['POST /api/journal'] = (body) => ({ entry: { entry_id: '2', ...body, created_at: NOW }, alert: null, saved: true });
  await openDashboard();
  byId('patternInput').value = ' I sleep badly before exams ';
  const event = await submit('patternForm');
  assert.ok(event.defaultPrevented);
  assert.equal(requests.at(-1).body.kind, 'pattern');
  assert.equal(requests.at(-1).body.text, 'I sleep badly before exams');
  assert.match(text('journalList'), /I sleep badly before exams/);
  assert.equal(byId('patternInput').value, '');
});

test('the printed summary holds the real entries, results and dates, and says what it is', async () => {
  signIn();
  server['GET /api/mood/daily'] = { logs: [log(TODAY, 4, { sleep_hours: 5 }), log('2026-12-20', 6)] };
  server['GET /api/assessment/latest'] = { phq9: { total_score: 12, max_score: 27, severity_label: 'Moderate', taken_at: '2026-12-22T20:00:00Z' }, gad7: null };
  await openDashboard();
  byId('dashPrint').click();
  await wait();
  assert.equal(printed.length, 1);
  assert.match(printed[0], /^My mood summaryPrinted on 24 Dec 2026\. This summary is self-reported and is not a medical document\./);
  assert.match(printed[0], /2 entries from 20 Dec 2026 to 24 Dec 2026\. Average mood: 5 out of 10\. Average sleep: 5 hours, from 1 entry/);
  assert.match(printed[0], /PHQ-9 \(low mood\): 12 out of 27 \(moderate\), filled in on 23 Dec 2026/);
  assert.match(printed[0], /GAD-7 \(worry\): not filled in yet/);
});

test('after erasing, nothing of the person is left on the screen', async () => {
  signIn();
  server['GET /api/mood/daily'] = { logs: [log(TODAY, 4, { reflection_note: 'private' })] };
  await openDashboard();
  byId('dashPrint').click();
  await wait();
  store.clear();
  window.dispatchEvent(new CustomEvent('mindcare:erased'));
  assert.equal(text('logsTableBody') + text('printReport') + text('journalList'), '');
  assert.equal(text('kpiMood'), '–');
});

// ---------- Settings ----------

const openSettings = () => open('settingsView', settings.initSettings);

async function toggleConsent(on) {
  byId('settingsConsent').checked = on;
  byId('settingsConsent').dispatchEvent(new Event('change'));
  await wait();
}

test('the consent switch changes consent on the server, and goes back when that fails', async () => {
  server['POST /api/session'] = { access_token: 'new', patient_id: 'p1', session_id: 's1', consent_given: true };
  server['PUT /api/consent'] = (body) => body;
  await openSettings();
  assert.equal(byId('settingsConsent').checked, false);
  assert.match(text('settingsConsentText'), /^Off: nothing new is stored/);
  await toggleConsent(true);
  assert.equal(store.get('consent'), true);
  assert.equal(text('settingsPersonId'), 'p1');
  assert.equal(text('settingsChatId'), 's1');
  await toggleConsent(false);
  assert.deepEqual(requests.at(-1).body, { consent_given: false });
  assert.equal(store.get('consent'), false);

  delete server['PUT /api/consent'];
  await toggleConsent(true);
  assert.equal(byId('settingsConsent').checked, false);
  assert.match(text('settingsMessage'), /was not changed/);
});

test('delete asks first, and a server that cannot be reached deletes nothing', async () => {
  signIn();
  localStorage.setItem('mindcare_old_notes', '1');
  await openSettings();
  const press = async (answer) => {
    byId('settingsDelete').click();
    await wait();
    byId(answer).onclick();
    await wait();
  };
  await press('confirmNo');
  assert.ok(!requests.some((r) => r.method === 'DELETE'));

  await press('confirmYes');
  assert.match(text('settingsMessage'), /could not be reached, so nothing was deleted/);
  assert.equal(store.get('token'), 't');

  let backAtStart = false;
  byId('#mainNav [data-view="chatView"]').addEventListener('click', () => { backAtStart = true; });
  server['DELETE /api/me'] = { deleted: true };
  await press('confirmYes');
  assert.equal(localStorage.length, 0);
  assert.ok(backAtStart);
  assert.match(text('toasts'), /deleted from the server and from this browser/);
});

test('export downloads what the server has, and keeps large files alive long enough', async () => {
  signIn();
  store.set('pendingMoodLogs', [{ id: 'x', log_date: TODAY, mood_score: 4 }]);
  server['GET /api/me/export'] = { profile: { patient_id: 'p1' }, chats: [{ messages: [{ content: 'x'.repeat(2_000_000) }] }] };
  await openSettings();
  byId('settingsExport').click();
  await wait();
  const data = JSON.parse(await downloads[0].text());
  assert.equal(data.chats[0].messages[0].content.length, 2_000_000);
  assert.equal(data.mood_logs_only_on_this_device.length, 1);
  assert.equal(downloads.revoked, undefined);

  delete server['GET /api/me/export'];
  byId('settingsExport').click();
  await wait();
  assert.equal(downloads.length, 1);
  assert.match(text('settingsMessage'), /Nothing was downloaded/);
});

test('the service list shows the live answer, and "not reachable" without one', async () => {
  server['GET /api/info'] = { external_ai: false, services: { gateway: { online: true, detail: 'Running' }, crisis: { online: false, detail: 'Not reachable' } } };
  await openSettings();
  assert.match(text('serviceStatusList'), /Main server RunningStorage Not knownSafety check Not reachable/);
  assert.equal(byId('settingsExternalAiRow').hidden, true);
  delete server['GET /api/info'];
  byId('serviceStatusRefresh').click();
  await wait();
  assert.match(text('serviceStatusList'), /Main server Not reachable/);
  assert.doesNotMatch(text('serviceStatusList'), /Running/);
});

test('a new chat gets its id from the server', async () => {
  signIn();
  server['POST /api/session/new'] = { session_id: 's2' };
  await openSettings();
  byId('settingsNewChat').click();
  await wait();
  assert.equal(text('settingsChatId'), 's2');
});

test('the microphone is switched off after the test', async () => {
  let stopped = 0;
  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { mediaDevices: { getUserMedia: async () => ({ getTracks: () => [{ label: 'Headset', stop: () => { stopped += 1; } }] }) } } });
  await openSettings();
  byId('settingsMicTest').click();
  await wait();
  assert.equal(stopped, 1);
  assert.match(text('settingsMicResult'), /Headset.*switched off again/);
});

// ---------- Therapist ----------

const PERSON = {
  patient_id: 'p1', label: 'Patient 3F2A9C', risk_level: 'CRITICAL', open_alerts: 1, last_alert: { event_id: 'e1', level: 'CRITICAL', created_at: '2026-12-23T18:00:00Z' },
  condition: 'Personality Disorder', severity: 'CRITICAL', polyvagal_state: 'DORSAL_VAGAL',
  phq9: { score: 10, severity: 'Moderate', self_harm_answer: 2, taken_at: '2026-12-22T20:00:00Z', change_since_first: -6 }, gad7: null, last_active: '2026-12-23T18:00:00Z',
};
const EVENT = { event_id: 'e1', patient_id: 'p1', label: 'Patient 3F2A9C', source: 'chat', category: 'SELF', level: 'CRITICAL', trigger_type: 'EXPLICIT', trigger_text: '<b>words</b>', created_at: '2026-12-23T18:00:00Z', acknowledged_at: null };
const board = () => ({
  'GET /api/dashboard/status': { sign_in_ready: true },
  'POST /api/dashboard/login': (body) => (body.password === 'right' ? { access_token: 'th' } : { status: 401, detail: 'Wrong password.' }),
  'GET /api/dashboard/therapist/triage': { patients: [PERSON, { ...PERSON, patient_id: 'p2', label: 'Patient B', open_alerts: 0, last_alert: null, phq9: null }], total: 2 },
  'GET /api/dashboard/therapist/crisis-log': { events: [EVENT] },
});
const openTherapist = () => open('therapistView', therapist.initTherapist);

async function therapistSignIn(password = 'right') {
  byId('therapistPassword').value = password;
  await submit('therapistLogin');
}

test('without signing in nobody sees people, and a wrong password says so', async () => {
  server = board();
  byId('therapistBoard').hidden = true;
  await openTherapist();
  await therapistSignIn('wrong');
  assert.match(text('therapistLoginMessage'), /Wrong password/);
  assert.equal(byId('therapistBoard').hidden, true);
  assert.equal(text('therapistPatients'), '');
  assert.ok(!requests.some((r) => /triage|crisis-log/.test(r.path)));
});

test('sign-in that is not set up on the server is explained', async () => {
  server = { 'GET /api/dashboard/status': { sign_in_ready: false } };
  await openTherapist();
  assert.match(text('therapistLoginMessage'), /not set up on this server/);
  assert.equal(byId('therapistSignIn').disabled, true);
});

test('signed in: real people in the order of the server, details with charts, alerts that can be marked as seen', async () => {
  server = board();
  server['POST /api/dashboard/therapist/crisis-log/e1/acknowledge'] = () => {
    server['GET /api/dashboard/therapist/crisis-log'] = { events: [{ ...EVENT, acknowledged_at: '2026-12-23T19:00:00Z' }] };
    return { event_id: 'e1', acknowledged_at: '2026-12-23T19:00:00Z' };
  };
  server['GET /api/dashboard/patient/p1/mood-trend'] = {
    days: [{ date: '2026-12-22', mood_score: 3, sleep_hours: 0, stress_level: null }], phq9: [{ taken_at: '2026-11-22T20:00:00Z', score: 16 }, { taken_at: '2026-12-22T20:00:00Z', score: 10 }],
    gad7: [], phq9_first: 16, phq9_latest: 10, phq9_change: -6, improved_by_5_or_more: true, checkin_streak_days: 1,
  };
  await openTherapist();
  await therapistSignIn();
  assert.equal(byId('therapistPassword').value, '');
  assert.equal(byId('therapistLogin').hidden, true);
  assert.match(text('therapistPatients'), /^Patient 3F2A9C.*Critical1 not seen yet.*10 of 27 \(moderate, 6 lower than the first time\)Thoughts of self-harm: 2 of 3.*Patient B/);
  assert.doesNotMatch(text('therapistPatients'), /disorder/i);
  assert.match(text('therapistEvents'), /<b>words<\/b>Chat/);

  findButton('therapistPatients', '3F2A9C').click();
  await wait();
  const pictures = byId('therapistDetail').all((n) => n.tagName === 'SVG').map((n) => n.attributes['aria-label']);
  assert.equal(pictures.length, 3); // mood, sleep and PHQ-9; stress and GAD-7 have no values
  assert.match(pictures[1], /Sleep, in hours: 0 on 22 Dec/);
  assert.match(pictures[2], /from 23 Nov to 23 Dec/); // 1:30 in the night in India
  assert.match(text('therapistDetail'), /16 then, 10 now/);

  findButton('therapistEvents', 'Mark as seen').click();
  await wait();
  assert.match(text('therapistEvents'), /Seen 24 Dec 2026/);

  byId('therapistSignOut').click();
  assert.equal(byId('therapistBoard').hidden, true);
  assert.equal(text('therapistPatients') + text('therapistEvents') + text('therapistDetail'), '');
  assert.equal(sessionStorage.length, 0);
});

test('an error, an empty list and an ended sign-in are three different things', async () => {
  server = board();
  server['GET /api/dashboard/therapist/triage'] = { patients: [], total: 0 };
  server['GET /api/dashboard/therapist/crisis-log'] = { status: 503, detail: 'The database cannot be read right now.' };
  await openTherapist();
  await therapistSignIn();
  assert.match(text('therapistPatients'), /Nobody has used the app yet/);
  assert.match(text('therapistEvents'), /could not be loaded\. The database cannot be read/);
  assert.match(text('therapistNotice'), /missing/);

  server['GET /api/dashboard/therapist/triage'] = { status: 401, detail: 'Your sign-in has expired or is not valid.' };
  byId('therapistRefresh').click();
  await wait();
  assert.equal(byId('therapistBoard').hidden, true);
  assert.match(text('therapistLoginMessage'), /sign-in has ended/);
});

test('sample data only appears when asked for, and always says that it is invented', async () => {
  server = { 'GET /api/dashboard/status': { sign_in_ready: false },
    'GET /api/dashboard/sample': { sample: true, notice: '', patients: [{ ...PERSON, label: 'Sample patient 1' }], events: [{ ...EVENT, label: 'Sample patient 1' }] } };
  await openTherapist();
  assert.equal(text('therapistPatients'), '');
  byId('therapistSample').click();
  await wait();
  const invented = 'Sample data: these people are invented.';
  assert.match(text('therapistPatients'), /Sample patient 1/);
  assert.equal(text('therapistNotice'), invented);
  findButton('therapistEvents', 'Mark as seen').click();
  findButton('therapistPatients', 'Sample').click();
  await wait();
  assert.equal(text('therapistNotice'), invented);
  assert.match(text('therapistPatients'), /All seen/);
  assert.ok(!requests.some((r) => /acknowledge|mood-trend/.test(r.path)));
  byId('therapistSignOut').click();
  assert.equal(text('therapistPatients'), '');
});

// ---------- Safety ----------

test('the directory lists every helpline, marks iCALL as closed at night, and opens the two exercises', async () => {
  await open('safetyView', safety.initSafety);
  for (const helpline of helplines) assert.ok(text('helplineGrid').includes(helpline.name));
  const cards = byId('helplineGrid').children.filter((card) => card.textContent.includes('Closed right now'));
  assert.equal(cards.length, 1);
  assert.match(cards[0].textContent, /iCALL/);
  byId('safetyGrounding').click();
  byId('safetyBreathing').click();
  assert.deepEqual(opened, ['sensory_54321', 'breathing']);
  assert.match(text('internationalHelp'), /Outside India/);
});

test('the exercise and every element that these screens use exist', () => {
  const read = (path) => fs.readFileSync(new URL(path, import.meta.url), 'utf8');
  const page = read('../index.html');
  for (const file of ['dashboard', 'settings', 'therapist', 'safety']) {
    for (const [, id] of read(`../src/${file}.js`).matchAll(/\$\('(\w+)'\)/g)) assert.ok(page.includes(`id="${id}"`), `${file}.js uses #${id}`);
  }
  assert.ok(JSON.parse(read('../src/wellness-library.json')).exercises.some((e) => e.id === 'sensory_54321'));
});
