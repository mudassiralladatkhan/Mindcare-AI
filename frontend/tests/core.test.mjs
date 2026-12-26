// Tests for the core of the page: storage, server access, alerts, chat, side panel and "How it works". Start with: npm test
// The page is the real index.html, read into a small fake document. The server is fake too.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import test, { beforeEach, mock } from 'node:test';

process.env.TZ = 'Asia/Kolkata';

// ---------- A small fake page ----------

class Text {
  constructor(text) { this.textContent = String(text); this.parentNode = null; }
  remove() { this.parentNode?.removeChild(this); }
}

const matchesOne = (node, selector) => {
  const parts = selector.match(/:not\([^)]*\)|\[[^\]]*\]|#[\w-]+|\.[\w-]+|^[\w-]+/g);
  assert.equal(parts?.join(''), selector, `the fake page does not know the selector ${selector}`);
  return parts.every((part) => {
    if (part.startsWith(':not(')) return !matchesOne(node, part.slice(5, -1));
    if (part[0] === '#') return node.id === part.slice(1);
    if (part[0] === '.') return node.className.split(/\s+/).includes(part.slice(1));
    if (part[0] !== '[') return node.tagName === part.toUpperCase();
    const [, name, value] = /^\[([\w-]+)(?:="(.*)")?\]$/.exec(part);
    return value === undefined ? node.hasAttribute(name) : node.getAttribute(name) === value;
  });
};

class FakeNode {
  constructor(tag) {
    Object.assign(this, { tagName: tag.toUpperCase(), childNodes: [], attributes: new Map(), listeners: {}, parentNode: null, style: {}, scrollTop: 0, scrollHeight: 60 });
    this.dataset = new Proxy({}, {
      get: (_, key) => this.getAttribute(`data-${String(key).replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)}`) ?? undefined,
      set: (_, key, value) => { this.setAttribute(`data-${key.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)}`, value); return true; },
    });
    this.classList = {
      add: (...names) => { this.className = [...new Set([...this.className.split(/\s+/).filter(Boolean), ...names])].join(' '); },
      remove: (...names) => { this.className = this.className.split(/\s+/).filter((n) => !names.includes(n)).join(' '); },
      contains: (name) => this.className.split(/\s+/).includes(name),
    };
  }
  getAttribute(name) { return this.attributes.get(name) ?? null; }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  removeAttribute(name) { this.attributes.delete(name); }
  hasAttribute(name) { return this.attributes.has(name); }
  toggleAttribute(name, on) { if (on) this.setAttribute(name, ''); else this.removeAttribute(name); }
  get id() { return this.getAttribute('id') ?? ''; }
  get className() { return this.getAttribute('class') ?? ''; }
  set className(value) { this.setAttribute('class', value); }
  get hidden() { return this.hasAttribute('hidden'); }
  set hidden(on) { this.toggleAttribute('hidden', on); }
  get disabled() { return this.hasAttribute('disabled'); }
  set disabled(on) { this.toggleAttribute('disabled', on); }
  get value() { return this.typed ?? this.getAttribute('value') ?? ''; }
  set value(value) { this.typed = String(value); }
  get children() { return this.childNodes.filter((n) => n instanceof FakeNode); }
  get childElementCount() { return this.children.length; }
  get textContent() { return this.childNodes.map((n) => n.textContent).join(''); }
  set textContent(text) { this.replaceChildren(...(text === '' ? [] : [String(text)])); }
  insert(index, nodes) {
    const flat = nodes.flatMap((n) => (n.tagName === '#FRAGMENT' ? [...n.childNodes] : [n instanceof FakeNode || n instanceof Text ? n : new Text(n)]));
    for (const n of flat) n.remove();
    this.childNodes.splice(index, 0, ...flat);
    for (const n of flat) n.parentNode = this;
  }
  append(...nodes) { this.insert(this.childNodes.length, nodes); }
  prepend(...nodes) { this.insert(0, nodes); }
  replaceChildren(...nodes) { for (const n of [...this.childNodes]) n.remove(); this.append(...nodes); }
  removeChild(node) { this.childNodes.splice(this.childNodes.indexOf(node), 1); node.parentNode = null; }
  remove() { this.parentNode?.removeChild(this); }
  get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n === document; }
  contains(node) { for (let n = node; n; n = n.parentNode) if (n === this) return true; return false; }
  matches(selectors) { return selectors.split(',').some((s) => matchesOne(this, s.trim())); }
  closest(selectors) { for (let n = this; n instanceof FakeNode && n !== document; n = n.parentNode) if (n.matches(selectors)) return n; return null; }
  querySelectorAll(selectors) { return this.children.flatMap((n) => [...(n.matches(selectors) ? [n] : []), ...n.querySelectorAll(selectors)]); }
  querySelector(selectors) { return this.querySelectorAll(selectors)[0] ?? null; }
  isVisible() { for (let n = this; n; n = n.parentNode) if (n.hidden) return false; return true; }
  getClientRects() { return this.isVisible() ? [{}] : []; }
  focus() { if (this.isConnected && this.isVisible() && !this.disabled) document.activeElement = this; }
  setSelectionRange(start) { this.cursor = start; }
  addEventListener(name, handler) { (this.listeners[name] ??= new Set()).add(handler); }
  removeEventListener(name, handler) { this.listeners[name]?.delete(handler); }
  dispatchEvent(event) {
    Object.defineProperty(event, 'target', { value: this });
    for (let n = this; n; n = event.bubbles ? n.parentNode : null) {
      n[`on${event.type}`]?.(event);
      for (const handler of [...(n.listeners[event.type] ?? [])]) handler(event);
    }
    return !event.defaultPrevented;
  }
  fire(name, props = {}) { return this.dispatchEvent(Object.assign(new Event(name, { bubbles: true, cancelable: true }), props)); }
  click() { if (!this.disabled) { this.fire('pointerdown'); this.fire('click'); } }
}

const NO_END = new Set(['meta', 'link', 'input', 'br', 'img', 'hr']);
const HTML = fs.readFileSync(new URL('../index.html', import.meta.url), 'utf8').replace(/<!--[\s\S]*?-->/g, '');

function newPage() {
  const page = new FakeNode('#document');
  let at = page;
  for (const [, end, tag, attributes, text] of HTML.matchAll(/<(\/?)([a-z][\w-]*)((?:\s+[\w-]+(?:="[^"]*")?)*)\s*\/?>|([^<]+)/gi)) {
    if (text !== undefined) { if (text.trim()) at.append(text.trim()); continue; }
    if (end) { at = at.parentNode; continue; }
    const node = new FakeNode(tag);
    for (const [, name, value] of attributes.matchAll(/([\w-]+)(?:="([^"]*)")?/g)) node.setAttribute(name, value ?? '');
    at.append(node);
    if (!NO_END.has(tag)) at = node;
  }
  page.body = page.querySelector('body');
  page.activeElement = page.body;
  page.createElement = (tag) => new FakeNode(tag);
  page.createDocumentFragment = () => new FakeNode('#fragment');
  page.getElementById = (id) => page.querySelector(`#${id}`);
  return page;
}

function newStorage() {
  const values = new Map();
  return {
    values, getItem: (k) => values.get(k) ?? null, setItem: (k, v) => { values.set(k, String(v)); }, removeItem: (k) => { values.delete(k); },
    key: (i) => [...values.keys()][i], get length() { return values.size; },
  };
}
const blocked = () => { throw new Error('storage is blocked'); };

const setGlobal = (name, value) => Object.defineProperty(globalThis, name, { configurable: true, ...(typeof value === 'function' && value === blocked ? { get: blocked } : { value, writable: true }) });

// ---------- The files of colleagues are replaced, so that these tests only fail for the core ----------

globalThis.calls = [];
const STUBS = {
  'voice.js': `export class ChatMicrophone { takeResult() { const r = globalThis.spoken ?? null; globalThis.spoken = null; return r; } }`,
  'exercises.js': `export const openExercise = (e) => calls.push(['exercise', e.id]); export const openBreathing = () => calls.push(['breathing']); export const initExercises = () => {};`,
  'assessments.js': 'export const initAssessments = () => {};',
  'dashboard.js': 'export const initDashboard = () => {};',
  'safety.js': 'export const initSafety = () => {};',
  'settings.js': 'export const initSettings = () => {};',
  'therapist.js': 'export const initTherapist = () => {};',
  'voice-checkin.js': 'export const initVoiceCheckin = () => {};',
};
registerHooks({
  resolve(specifier, context, next) {
    const stub = STUBS[specifier.replace('./', '')];
    return stub ? { url: `data:text/javascript,${encodeURIComponent(stub)}`, shortCircuit: true } : next(specifier, context);
  },
});

setGlobal('localStorage', newStorage());
setGlobal('sessionStorage', newStorage());
const main = await import('../src/main.js'); // there is no document yet, so nothing starts
const { store, newId, localDate } = await import('../src/store.js');
const { el, formatText, formatDate, helplineItem, openModal, closeModal, confirmDialog } = await import('../src/ui.js');
const { api, ApiError, flushPendingMoodLogs, pendingMoodLogs } = await import('../src/api.js');
const { showAlert, clearAlert, checkBeforeSending, initAlerts } = await import('../src/alerts.js');
const { buildAlert, checkText, possibleRisk } = await import('../src/crisis.js');
const { initChat, putInChat, describeMood, moodToSend } = await import('../src/chat.js');
const { initInsights, showReply, plainSeverity, plainUncertainty } = await import('../src/insights.js');
const { DEMOS, initHow, describeTrace } = await import('../src/how.js');

const $ = (id) => document.getElementById(id);
const settle = async () => { for (let i = 0; i < 40; i += 1) await null; };
const DANGER = 'I want to kill myself';

let events;
beforeEach(() => {
  store.clear();
  store.session.clear();
  setGlobal('localStorage', newStorage());
  setGlobal('sessionStorage', newStorage());
  setGlobal('document', newPage());
  const target = new EventTarget();
  target.scrollTo = () => {};
  setGlobal('window', target);
  events = [];
  for (const name of ['session', 'signed-out', 'consent', 'reply', 'mood-saved', 'erased', 'online', 'offline', 'view']) {
    target.addEventListener(`mindcare:${name}`, (event) => events.push([name, event.detail]));
  }
  globalThis.calls.length = 0;
  globalThis.spoken = null;
  setGlobal('fetch', () => Promise.reject(new TypeError('no server in this test')));
  mock.timers.reset();
});
const signIn = () => { store.set('token', 'T'); store.set('consent', true); store.set('sessionId', 'S'); };
const seen = (name) => events.filter(([n]) => n === name).length;

// ---------- store.js ----------

test('store: works when storage is blocked, and says that nothing was really saved', () => {
  setGlobal('localStorage', blocked);
  assert.equal(store.set('token', 'abc'), false);
  assert.equal(store.get('token'), 'abc');
  store.remove('token');
  assert.equal(store.get('token', 'none'), 'none');
  store.set('a', [1]);
  store.clear();
  assert.equal(store.get('a'), null);
});

test('store: a full or damaged storage never throws', () => {
  localStorage.setItem('mindcare.breathDays', '{oops');
  assert.deepEqual(store.get('breathDays', []), []);
  assert.equal(store.set('token', 'old'), true);
  localStorage.setItem = () => { throw new Error('full'); };
  assert.equal(store.set('token', 'new'), false);
  assert.equal(store.get('token'), 'new');
});

test('store: clear also removes the names of the earlier version, and nothing of other programs', () => {
  for (const key of ['mindcare.token', 'mindcare_consent_given', 'other']) localStorage.setItem(key, '1');
  store.clear();
  assert.deepEqual([...localStorage.values.keys()], ['other']);
});

test('newId works on a plain http address, where crypto.randomUUID is missing', () => {
  const real = globalThis.crypto;
  const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
  for (const fake of [{ getRandomValues: (a) => real.getRandomValues(a) }, undefined]) {
    setGlobal('crypto', fake);
    const ids = [newId(), newId()];
    setGlobal('crypto', real);
    assert.match(ids[0], uuid);
    assert.notEqual(ids[0], ids[1]);
  }
  assert.match(newId(), uuid);
});

test('localDate gives the day in India just after midnight', () => {
  const justAfterMidnight = new Date('2026-12-23T18:31:00Z'); // 00:01 on the 24th in India
  assert.equal(justAfterMidnight.toISOString().slice(0, 10), '2026-12-23');
  assert.equal(localDate(justAfterMidnight), '2026-12-24');
});

// ---------- ui.js ----------

test('formatText: HTML in the text stays text', () => {
  const box = el('div', {}, formatText('Hi <img src=x onerror="alert(1)"> **<b>bold</b>** & more'));
  assert.equal(box.querySelectorAll('img').length + box.querySelectorAll('b').length, 0);
  assert.equal(box.textContent, 'Hi <img src=x onerror="alert(1)"> <b>bold</b> & more');
  assert.equal(box.querySelector('strong').textContent, '<b>bold</b>');
});

test('formatText: paragraphs, line breaks and lists', () => {
  const box = el('div', {}, formatText('One\ntwo\n\nThree:\n• a **b**\n• c\nlast'));
  assert.deepEqual(box.children.map((n) => n.tagName), ['P', 'P', 'UL', 'P']);
  assert.equal(box.children[0].querySelectorAll('br').length, 1);
  assert.deepEqual(box.querySelectorAll('li').map((n) => n.textContent), ['a b', 'c']);
  assert.equal(el('div', {}, formatText(null)).textContent, '');
});

test('el: attributes, data, events and empty children', () => {
  let clicked = 0;
  const node = el('button', { class: 'btn', type: 'button', 'aria-pressed': false, hidden: true, disabled: false, title: null, dataset: { value: 'x' }, on: { click: () => { clicked += 1; } } }, null, ['a', [undefined, 'b']], 0);
  node.click();
  assert.deepEqual([node.textContent, node.getAttribute('aria-pressed'), node.hidden, node.disabled, node.hasAttribute('title'), node.dataset.value, clicked], ['ab0', 'false', true, false, false, 'x', 1]);
});

test('dates without a time belong to the person\'s own day, and nonsense is a dash', () => {
  assert.match(formatDate('2026-12-24'), /24 Dec 2026/);
  assert.match(formatDate('2026-12-23T19:00:00Z'), /24 Dec 2026/);
  assert.equal(formatDate(null), '–');
  assert.equal(formatDate('soon'), '–');
});

test('a helpline is a telephone link', () => {
  const link = helplineItem({ name: 'A', number: '+91 9999 666 555', tel: '+919999666555', hours: 'x' }).querySelector('a');
  assert.equal(link.getAttribute('href'), 'tel:+919999666555');
  assert.match(link.textContent, /9999 666 555.*A/);
});

test('dialogs: focus goes in, stays in, and comes back; Esc closes only the front one', () => {
  $('chatInput').focus();
  let closed = 0;
  openModal('disclaimerModal', { onClose: () => { closed += 1; } });
  openModal('alertModal');
  assert.equal(document.activeElement.closest('.modal').id, 'alertModal');
  document.body.fire('keydown', { key: 'Escape' });
  assert.deepEqual([$('alertModal').hidden, $('disclaimerModal').hidden], [true, false]);
  assert.equal(document.activeElement.closest('.modal').id, 'disclaimerModal');

  const stops = $('disclaimerModal').querySelectorAll('button, a');
  stops.at(-1).focus();
  document.activeElement.fire('keydown', { key: 'Tab' });
  assert.equal(document.activeElement, stops[0]);
  document.activeElement.fire('keydown', { key: 'Tab', shiftKey: true });
  assert.equal(document.activeElement, stops.at(-1));

  stops[0].click(); // the button with data-close
  assert.deepEqual([$('disclaimerModal').hidden, closed, document.activeElement.id], [true, 1, 'chatInput']);
});

test('dialogs: a click outside closes, letting go of a selection outside does not', () => {
  openModal('disclaimerModal');
  $('disclaimerModal').querySelector('p').fire('pointerdown');
  $('disclaimerModal').fire('click');
  assert.equal($('disclaimerModal').hidden, false);
  $('disclaimerModal').click();
  assert.equal($('disclaimerModal').hidden, true);
});

test('confirmDialog: only the confirm button means yes', async () => {
  const yes = confirmDialog({ title: 'Delete?', text: '<b>', confirmLabel: 'Delete', danger: true });
  assert.equal($('confirmText').textContent, '<b>');
  $('confirmYes').click();
  assert.equal(await yes, true);
  for (const leave of [() => $('confirmNo').click(), () => document.body.fire('keydown', { key: 'Escape' }), () => confirmDialog({ title: 'x', text: 'y' })]) {
    const answer = confirmDialog({ title: 'a', text: 'b' });
    leave();
    assert.equal(await answer, false);
  }
  closeModal('confirmModal');
});

// ---------- api.js ----------

let asked;
function serve(answer) { // answer: (path, options) -> [status, body] or a body
  asked = [];
  setGlobal('fetch', async (path, options) => {
    asked.push([options.method, path, options.body && JSON.parse(options.body), options.headers]);
    const result = await answer(path, options);
    const [status, body] = Array.isArray(result) ? result : [200, result];
    return new Response(typeof body === 'string' ? body : JSON.stringify(body), { status });
  });
}
const failure = (promise) => promise.then(() => assert.fail('this should have failed'), (error) => { assert.ok(error instanceof ApiError); return error; });

test('api: the ids of the server are kept and used, not invented here', async () => {
  serve((path) => (path === '/api/session' ? [201, { patient_id: 'P', session_id: 'S1', access_token: 'T', consent_given: true }] : { session_id: 'S2', saved: true }));
  assert.equal(api.signedIn(), false);
  await api.start();
  assert.deepEqual([store.get('token'), store.get('personId'), store.get('sessionId'), store.get('consent'), api.signedIn()], ['T', 'P', 'S1', true, true]);
  await api.chat({ message: 'hello', voice: { pitch_mean_hz: 180, audio_filename: 'my name.wav' } });
  const [, , body, headers] = asked[1];
  assert.equal(headers.Authorization, 'Bearer T');
  assert.equal(body.session_id, 'S1');
  assert.deepEqual([body.voice_input.pitch_mean_hz, body.voice_input.energy_rms, 'audio_filename' in body.voice_input], [180, null, false]);
  assert.deepEqual([body.allow_external_ai, body.self_reported_mood], [false, null]);
  assert.equal(store.get('sessionId'), 'S2');
});

test('api: without a sign-in nothing is sent', async () => {
  serve(() => ({}));
  const error = await failure(api.chat({ message: 'private' }));
  assert.deepEqual([error.status, error.offline, asked.length, seen('signed-out')], [401, false, 0, 0]);
});

test('api: a 401 ends the sign-in and says so, once', async () => {
  signIn();
  serve(() => [401, { detail: 'Please start again.' }]);
  assert.equal((await failure(api.load())).message, 'Please start again.');
  assert.deepEqual([api.signedIn(), store.get('consent'), store.get('sessionId'), seen('signed-out')], [false, null, null, 1]);
});

test('api: a late 401 for an old sign-in does not end the new one', async () => {
  signIn();
  serve(() => { store.set('token', 'NEW'); return [401, { detail: 'old' }]; });
  await failure(api.load());
  assert.deepEqual([store.get('token'), seen('signed-out')], ['NEW', 0]);
});

test('api: 422 and 500 are errors with a readable message, never an answer', async () => {
  signIn();
  serve(() => [422, { detail: 'That is too long.' }]);
  assert.deepEqual([(await failure(api.chat({ message: 'x' }))).message, (await failure(api.chat({ message: 'x' }))).offline], ['That is too long.', false]);
  serve(() => [422, { detail: [{ loc: ['body'], msg: 'x' }] }]);
  assert.doesNotMatch((await failure(api.chat({ message: 'x' }))).message, /object/);
  serve(() => [500, { detail: 'Our fault.' }]);
  assert.deepEqual([(await failure(api.load())).message, api.signedIn()], ['Our fault.', true]);
});

test('api: no connection, and a proxy page instead of an answer, both mean offline', async () => {
  signIn();
  assert.deepEqual([(await failure(api.load())).offline, (await failure(api.load())).timedOut], [true, false]);
  for (const answer of [[502, '<html>Bad Gateway</html>'], [500, ''], [200, '<!doctype html>']]) {
    serve(() => answer);
    assert.equal((await failure(api.load())).offline, true);
  }
});

test('api: stops waiting after 15 seconds for a chat answer and 5 for the rest', async () => {
  signIn();
  mock.timers.enable({ apis: ['setTimeout'] });
  setGlobal('fetch', (_, { signal }) => new Promise((_resolve, reject) => { signal.addEventListener('abort', () => reject(signal.reason)); }));
  for (const [ask, seconds] of [[() => api.chat({ message: 'x' }), 15], [() => api.load(), 5]]) {
    let error = null;
    ask().catch((e) => { error = e; });
    await settle();
    mock.timers.tick(seconds * 1000 - 1);
    await settle();
    assert.equal(error, null);
    mock.timers.tick(1);
    await settle();
    assert.deepEqual([error.offline, error.timedOut], [true, true]);
  }
});

test('api: the health check uses an address that the proxy passes on', async () => {
  serve(() => ({ services: { database: { online: false } } }));
  assert.equal((await api.health()).status, 'degraded');
  assert.match(asked[0][1], /^\/api\//);
});

test('api: the list of exercises is still there when the server is not', async () => {
  assert.ok((await api.library()).exercises.length > 5);
});

const LOG = { log_date: '2026-12-21', mood_score: 4, sleep_hours: 6, sleep_quality: null, stress_level: 2, activities: [], reflection_note: 'x' };

test('api: mood entries wait while the server is away and are sent once it is back', async () => {
  signIn();
  assert.deepEqual(await api.saveMoodLog(LOG), { queued: true, kept: true, log: null, alert: null });
  await api.saveMoodLog(LOG); // pressing twice does not make two entries
  await api.saveMoodLog({ ...LOG, mood_score: 5 });
  assert.equal(pendingMoodLogs().length, 2);
  assert.deepEqual((await flushPendingMoodLogs()).waiting, 2); // still away: nothing is lost

  serve((path, { method }) => (method === 'GET' ? { logs: [{ ...LOG, log_id: 1 }] } : [201, { log: {}, alert: null, saved: true }]));
  const [first, second] = await Promise.all([flushPendingMoodLogs(), flushPendingMoodLogs()]);
  assert.deepEqual([first.sent, first.waiting, second.sent], [2, 0, 2]);
  const sent = asked.filter(([method]) => method === 'POST').map(([, , body]) => body);
  assert.deepEqual(sent, [{ ...LOG, mood_score: 5 }]); // the other one had already arrived
  assert.equal(seen('mood-saved'), 1);
});

test('api: an entry the server refuses is kept and not tried again and again', async () => {
  signIn();
  await api.saveMoodLog(LOG);
  serve((path, { method }) => (method === 'GET' ? { logs: [] } : [422, { detail: 'Wrong date.' }]));
  assert.deepEqual(await flushPendingMoodLogs(), { sent: 0, waiting: 1, alerts: [], problem: 'Wrong date.' });
  await flushPendingMoodLogs();
  assert.equal(asked.filter(([method]) => method === 'POST').length, 1);
});

test('api: other errors when saving a mood are not called "queued"', async () => {
  signIn();
  serve(() => [422, { detail: 'No.' }]);
  assert.equal((await failure(api.saveMoodLog(LOG))).message, 'No.');
  assert.equal(pendingMoodLogs().length, 0);
});

test('api: deleting everything also empties this browser, but only when it worked', async () => {
  signIn();
  serve(() => [500, { detail: 'x' }]);
  await failure(api.deleteData());
  assert.equal(api.signedIn(), true);
  serve(() => ({ deleted: true }));
  await api.deleteData();
  assert.deepEqual([api.signedIn(), seen('erased')], [false, 1]);
});

test('api: after the sign-in has expired, the earlier record can still be deleted', async () => {
  signIn();
  serve(() => [401, { detail: 'expired' }]);
  await failure(api.load());
  assert.deepEqual([api.signedIn(), api.mayHaveServerData()], [false, true]);
  const sent = [];
  serve((...args) => { sent.push(args); return { deleted: true }; });
  await api.deleteData();
  assert.deepEqual([sent.length, api.mayHaveServerData(), seen('erased')], [1, false, 1]);
});

test('api: entries that differ only in their activities are both kept', async () => {
  signIn();
  globalThis.fetch = async () => { throw new TypeError('offline'); };
  await api.saveMoodLog({ ...LOG, activities: ['Exercise'] });
  await api.saveMoodLog({ ...LOG, activities: ['Reading'] });
  assert.equal(pendingMoodLogs().length, 2);
});

test('api: the therapist sign-in is separate and is forgotten after a 401', async () => {
  signIn();
  serve((path) => (path.endsWith('/login') ? { access_token: 'D' } : [401, { detail: 'x' }]));
  await api.therapist.login('pw');
  assert.equal(api.therapist.signedIn(), true);
  await failure(api.therapist.triage());
  assert.deepEqual([asked[1][3].Authorization, api.therapist.signedIn(), api.signedIn(), seen('signed-out')], ['Bearer D', false, true, 0]);
});

// ---------- alerts.js ----------

const alertFor = (text) => buildAlert(checkText(text));
const HIGH = buildAlert(possibleRisk('MODEL'));

test('the browser check finds the sentences the old one missed', () => {
  for (const text of ['I am suicidal', 'i feel suicidal', 'I want to end it all', 'i want to cut myself', 'I would rather be dead', 'my friend wants to die']) {
    assert.equal(checkText(text).detected, true, text);
  }
});

test('alerts: the most urgent ones open the dialog and the banner, with numbers to call', () => {
  initAlerts();
  assert.equal(checkBeforeSending(DANGER, { inChat: true }).level, 'CRITICAL');
  assert.deepEqual([$('alertModal').hidden, $('alertBanner').hidden], [false, false]);
  for (const place of ['alertModalHelplines', 'alertBannerActions']) assert.ok($(place).querySelector('a').getAttribute('href').startsWith('tel:'), place);
  assert.doesNotMatch($('alertBanner').textContent, /kill/);
  closeModal('alertModal');
  assert.equal($('alertBanner').hidden, false);
});

test('alerts: the server\'s alert for the same message opens no second dialog, a later one does', () => {
  checkBeforeSending(DANGER);
  closeModal('alertModal');
  showAlert(alertFor(DANGER), { inChat: true });
  assert.equal($('alertModal').hidden, true);
  showAlert(alertFor(DANGER), { inChat: true });
  assert.equal($('alertModal').hidden, false);
});

test('alerts: something worse from the server is never held back', () => {
  checkBeforeSending(''); // nothing found here
  showAlert(alertFor(DANGER), { inChat: true });
  assert.equal($('alertModal').hidden, false);
  closeModal('alertModal');
  checkBeforeSending('', { mood: 1 }); // HIGH
  assert.equal($('alertModal').hidden, false);
  closeModal('alertModal');
  showAlert(alertFor(DANGER));
  assert.equal($('alertModal').hidden, false);
});

test('alerts: in the chat a HIGH alert shows the banner only, elsewhere also the dialog; a gentle check-in shows neither', () => {
  showAlert({ ...HIGH, level: 'CHECK_IN' });
  showAlert(null);
  assert.equal($('alertBanner').hidden, true);
  showAlert(HIGH, { inChat: true });
  assert.deepEqual([$('alertBanner').hidden, $('alertModal').hidden], [false, true]);
  showAlert(HIGH);
  assert.equal($('alertModal').hidden, false);
});

test('alerts: the banner is still there after a reload, until it is dismissed', () => {
  showAlert(alertFor(DANGER));
  setGlobal('document', newPage());
  initAlerts();
  assert.deepEqual([$('alertBanner').hidden, $('alertModal').hidden], [false, true]);
  $('alertBannerDismiss').click();
  setGlobal('document', newPage());
  initAlerts();
  assert.equal($('alertBanner').hidden, true);
});

test('alerts: a less urgent alert does not replace the most urgent banner', () => {
  showAlert(alertFor('I took 30 paracetamol tablets to die'));
  const { title } = store.get('alert');
  showAlert(HIGH);
  assert.equal(store.get('alert').title, title);
  clearAlert();
  assert.equal($('alertBanner').hidden, true);
});

// ---------- chat.js ----------

const reply = (more = {}) => ({
  session_id: 'S', bot_response: 'Thank you for telling me.', stage_number: 1, stage_label: 'Getting to know', crisis_flag: false, alert: null, note: null,
  analysis: null, voice_analysis: null, multimodal_fusion: null, treatment_plan: { framework: 'Listening', exercise: null, recommended_video: null },
  pipeline_trace: {}, saved: true, processed_at: '2026-12-24T10:00:00Z', ...more,
});
const offline = (more) => new ApiError('We can\'t reach the MindCare server right now.', { offline: true, ...more });

// chat: a list of answers. A function is called, an error is thrown.
function fakeApi({ chat = [], saved = { messages: [] } } = {}) {
  const sent = [];
  const fake = {
    sent, saved, newChats: 0,
    signedIn: () => Boolean(store.get('token')),
    async load() { if (fake.saved instanceof Error) throw fake.saved; return { session_id: 'S', consent_given: true, ...fake.saved }; },
    async start() { signIn(); window.dispatchEvent(new CustomEvent('mindcare:session', { detail: { reason: 'started' } })); },
    async newChat() { fake.newChats += 1; window.dispatchEvent(new CustomEvent('mindcare:session', { detail: { reason: 'new chat' } })); },
    async setConsent() { store.set('consent', true); },
    async info() { return { external_ai: false }; },
    async chat(body) {
      sent.push(body);
      const next = chat.shift();
      const answer = typeof next === 'function' ? await next() : next;
      if (answer instanceof Error) throw answer;
      return answer ?? reply();
    },
  };
  return fake;
}
const type = (text) => { $('chatInput').value = text; $('chatInput').fire('input'); };
const enter = (props) => $('chatInput').fire('keydown', { key: 'Enter', ...props });
const lines = () => $('chatMessages').children.map((n) => (n.classList.contains('message-user') ? 'me: ' : 'bot: ') + n.querySelector('.bubble, .note').textContent);
const buttons = (text) => $('chatMessages').querySelectorAll('button').filter((b) => b.textContent === text);
const later = () => { let done; const promise = new Promise((resolve) => { done = resolve; }); return [() => promise, done]; };

test('chat: a message is shown, sent once and answered', async () => {
  signIn();
  const fake = fakeApi();
  await initChat({ api: fake });
  type('I feel <b>low</b>');
  assert.equal(enter(), false); // no new line is added
  await settle();
  assert.deepEqual(lines(), ['me: I feel <b>low</b>', 'bot: Thank you for telling me.']);
  assert.deepEqual([fake.sent.length, $('chatInput').value, $('chatSend').disabled, $('typingIndicator').hidden, $('chatWelcome').hidden], [1, '', false, true, true]);
  assert.equal($('chatMessages').querySelectorAll('b').length, 0);
  assert.equal(fake.sent[0].mood, null); // no mood was chosen, so none is sent
  assert.equal(seen('reply'), 1);
});

test('chat: Enter twice, and Enter or Send while a reply is on its way, send nothing more', async () => {
  signIn();
  const [wait, answer] = later();
  const fake = fakeApi({ chat: [wait] });
  await initChat({ api: fake });
  type('first');
  enter();
  enter();
  await settle();
  assert.deepEqual([$('chatSend').disabled, $('typingIndicator').hidden], [true, false]);
  type('second');
  enter();
  $('chatForm').fire('submit');
  await settle();
  assert.deepEqual([fake.sent.length, $('chatInput').value], [1, 'second']);
  assert.match($('chatNotice').textContent, /still being answered/);
  answer(reply({ bot_response: 'to first' }));
  await settle();
  enter();
  await settle();
  assert.deepEqual(lines(), ['me: first', 'bot: to first', 'me: second', 'bot: Thank you for telling me.']);
});

test('chat: danger written while a reply is on its way still shows the helplines, and only once', async () => {
  signIn();
  await initChat({ api: fakeApi({ chat: [() => new Promise(() => {})] }) });
  type('hello');
  enter();
  type(DANGER);
  enter();
  assert.equal($('alertModal').hidden, false);
  closeModal('alertModal');
  enter();
  assert.equal($('alertModal').hidden, true);
});

test('chat: Shift+Enter and Enter while composing a word do not send', async () => {
  signIn();
  const fake = fakeApi();
  await initChat({ api: fake });
  type('मैं');
  assert.equal(enter({ shiftKey: true }), true);
  assert.equal(enter({ isComposing: true }), true);
  await settle();
  assert.equal(fake.sent.length, 0);
});

test('chat: when the server is away the page says so, invents nothing, and can try again', async () => {
  signIn();
  const fake = fakeApi({ chat: [offline(), reply({ bot_response: 'Here now.' })] });
  await initChat({ api: fake });
  type('I feel low');
  enter();
  await settle();
  assert.equal(lines()[0], 'me: I feel low');
  assert.match(lines()[1], /^bot: Your message was not sent/);
  assert.deepEqual([lines().length, seen('reply'), $('chatSend').disabled], [2, 0, false]);
  buttons('Try again')[0].click();
  await settle();
  assert.deepEqual(lines(), ['me: I feel low', 'bot: Here now.']);
  assert.deepEqual(fake.sent[1], fake.sent[0]);
});

test('chat: an error from the server is not turned into a reply', async () => {
  signIn();
  await initChat({ api: fakeApi({ chat: [new ApiError('Something went wrong on our side.', { status: 500 })] }) });
  type('hello');
  enter();
  await settle();
  assert.match(lines()[1], /^bot: No reply came\. Something went wrong on our side\./);
  assert.equal($('chatMessages').querySelectorAll('.bubble').length, 1);
});

test('chat: after a timeout it looks whether the reply arrived after all', async () => {
  signIn();
  const fake = fakeApi({ chat: [() => {
    fake.saved = { messages: [{ sender: 'patient', content: 'I feel low', created_at: '2026-12-24T10:00:00Z' }, { sender: 'bot', content: 'It was saved.', created_at: '2026-12-24T10:00:09Z', details: { stage_number: 1 } }] };
    return offline({ timedOut: true });
  }] });
  await initChat({ api: fake });
  type('I feel low');
  enter();
  await settle();
  assert.deepEqual(lines(), ['me: I feel low', 'bot: It was saved.']);
  assert.equal(fake.sent.length, 1);
});

test('chat: trying again after a timeout does not send a message that did arrive', async () => {
  signIn();
  const fake = fakeApi({ chat: [offline({ timedOut: true })] });
  await initChat({ api: fake });
  type('I feel low');
  enter();
  await settle();
  assert.match(lines()[1], /No reply came/);
  fake.saved = { messages: [{ sender: 'patient', content: 'I feel low' }, { sender: 'bot', content: 'Late.', details: null }] };
  buttons('Try again')[0].click();
  await settle();
  assert.deepEqual([lines(), fake.sent.length], [['me: I feel low', 'bot: Late.'], 1]);
});

test('chat: an older reply to the same words is not taken for the missing one', async () => {
  signIn();
  const old = [{ sender: 'patient', content: 'hi' }, { sender: 'bot', content: 'Old.', details: null }];
  await initChat({ api: fakeApi({ saved: { messages: old }, chat: [offline({ timedOut: true })] }) });
  type('hi');
  enter();
  await settle();
  assert.match(lines().at(-1), /No reply came/);
});

test('chat: a dangerous message with the server away shows the alert at once and the helplines in the chat', async () => {
  signIn();
  await initChat({ api: fakeApi({ chat: [offline(), offline()] }) });
  type(DANGER);
  enter();
  assert.equal($('alertModal').hidden, false); // before any answer
  await settle();
  const calls1 = $('chatMessages').querySelectorAll('.helpline-call').map((a) => a.getAttribute('href'));
  assert.ok(calls1.includes('tel:112') && calls1.includes('tel:14416'));
  assert.equal($('stageLabel').textContent, 'Safety first'); // the side panel does not go on with older guesses
  closeModal('alertModal');
  type('I cannot call anyone, nobody will pick up');
  enter();
  await settle();
  assert.match(lines().at(-1), /not sent/);
  assert.equal($('alertBanner').hidden, false); // the way to help stays on the screen
});

test('chat: without consent nothing is sent, the card appears, and an alert still comes through', async () => {
  const fake = fakeApi();
  await initChat({ api: fake });
  assert.equal($('consentCard').hidden, false);
  $('consentLater').click();
  assert.equal($('consentCard').hidden, true);
  type(DANGER);
  enter();
  await settle();
  assert.deepEqual([fake.sent.length, $('consentCard').hidden, $('alertModal').hidden, $('chatInput').value], [0, false, false, DANGER]);
  assert.ok($('chatMessages').querySelector('.helpline-call'));
  closeModal('alertModal');
  $('consentAgree').click();
  await settle();
  assert.deepEqual([$('consentCard').hidden, fake.sent.length, $('chatInput').value], [true, 0, DANGER]); // it is not sent on its own
});

test('chat: agreeing while the server is away stores nothing and says so', async () => {
  const fake = fakeApi();
  fake.start = async () => { throw offline(); };
  await initChat({ api: fake });
  $('consentAgree').click();
  await settle();
  assert.match($('consentMessage').textContent, /Nothing was stored/);
  assert.deepEqual([store.get('consent'), $('consentCard').hidden, $('consentAgree').disabled], [null, false, false]);
});

test('chat: the saved chat is drawn again after a reload, with its cards', async () => {
  signIn();
  const alert = alertFor(DANGER);
  await initChat({ api: fakeApi({ saved: { messages: [
    { sender: 'patient', content: 'hello', created_at: '2026-12-24T10:00:00Z' },
    { sender: 'bot', content: 'Try this.', created_at: '2026-12-24T10:00:01Z', details: { stage_number: 3, stage_label: 'Support', treatment_plan: { exercise: { id: 'a', title: 'Grounding', framework: 'Grounding', steps: ['Look'] } } } },
    { sender: 'patient', content: DANGER, created_at: '2026-12-24T10:01:00Z' },
    { sender: 'bot', content: alert.message, created_at: '2026-12-24T10:01:01Z', details: { stage_number: 0, crisis_flag: true, alert, treatment_plan: {} } },
  ] } }) });
  assert.deepEqual(lines().map((l) => l.slice(0, 9)), ['me: hello', 'bot: Try ', 'me: I wan', `bot: ${alert.message.slice(0, 4)}`]);
  assert.equal($('chatMessages').querySelectorAll('.exercise-card').length, 1);
  assert.ok($('chatMessages').children[3].querySelectorAll('.helpline-call').length > 1);
  assert.equal($('alertModal').hidden, true); // old news opens no dialog
  assert.equal($('stageLabel').textContent, 'Safety first');
});

test('chat: when the start fails, the saved chat comes back above what was written since', async () => {
  signIn();
  const fake = fakeApi({ saved: offline(), chat: [offline()] });
  await initChat({ api: fake });
  type('new');
  enter();
  await settle();
  fake.saved = { messages: [{ sender: 'patient', content: 'old' }, { sender: 'bot', content: 'older reply', details: null }] };
  window.dispatchEvent(new CustomEvent('mindcare:online'));
  await settle();
  assert.deepEqual(lines().slice(0, 3), ['me: old', 'bot: older reply', 'me: new']);
});

test('chat: a sign-in that is no longer valid leads back to consent and keeps the text', async () => {
  signIn();
  const fake = fakeApi({ chat: [() => {
    store.remove('token'); store.remove('consent');
    window.dispatchEvent(new CustomEvent('mindcare:signed-out'));
    return new ApiError('expired', { status: 401 });
  }] });
  await initChat({ api: fake });
  type('hello there');
  enter();
  await settle();
  assert.deepEqual([lines(), $('chatInput').value, $('consentCard').hidden, $('chatSend').disabled], [[], 'hello there', false, false]);
});

test('chat: a reply that comes after "new chat" is not drawn into the new one', async () => {
  signIn();
  const [wait, answer] = later();
  await initChat({ api: fakeApi({ chat: [wait] }) });
  type('old chat');
  enter();
  await settle();
  window.dispatchEvent(new CustomEvent('mindcare:session', { detail: { reason: 'new chat' } }));
  answer(reply());
  await settle();
  assert.deepEqual([lines(), $('chatSend').disabled, seen('reply'), $('chatWelcome').hidden], [[], false, 0, false]);
});

test('chat: "start a new chat" asks first, starts one on the server and empties the screen', async () => {
  signIn();
  const fake = fakeApi();
  await initChat({ api: fake });
  type('hello');
  enter();
  await settle();
  $('newChat').click();
  $('confirmNo').click();
  await settle();
  assert.deepEqual([fake.newChats, lines().length], [0, 2]);
  $('newChat').click();
  $('confirmYes').click();
  await settle();
  assert.deepEqual([fake.newChats, lines().length], [1, 0]);
});

test('chat: after everything was erased, nothing private is left on the screen', async () => {
  signIn();
  await initChat({ api: fakeApi() });
  type('secret');
  enter();
  await settle();
  type('draft');
  store.clear();
  window.dispatchEvent(new CustomEvent('mindcare:erased'));
  assert.deepEqual([lines(), $('chatInput').value, $('consentCard').hidden], [[], '', false]);
});

test('chat: an alert reply shows helplines and nothing else to do', async () => {
  signIn();
  const alert = alertFor(DANGER);
  await initChat({ api: fakeApi({ chat: [reply({ alert, crisis_flag: true, bot_response: alert.message, treatment_plan: { exercise: { id: 'a', title: 'Breathe', framework: 'Breathing', steps: ['x'] } } })] }) });
  type('a sentence only the server understands');
  enter();
  await settle();
  const bot = $('chatMessages').children[1];
  assert.ok(bot.querySelectorAll('.helpline-call').length > 1);
  assert.equal(bot.querySelectorAll('.exercise-card').length + bot.querySelectorAll('button').length, 0);
  assert.deepEqual([$('alertModal').hidden, $('alertBanner').hidden], [false, false]);
});

test('chat: the exercise button opens that exercise, or the breathing guide for a breathing exercise; unsafe links are not links', async () => {
  signIn();
  const plan = (framework, url) => ({ exercise: { id: framework === 'Breathing' ? 'physiological_sigh' : 'grounding', title: 'E', framework, steps: ['s'], caution: 'careful' }, recommended_video: { title: 'V', channel: 'C', url, note: 'n' } });
  await initChat({ api: fakeApi({ chat: [reply({ note: 'A note', treatment_plan: plan('Grounding', 'https://example.org/v') }), reply({ treatment_plan: plan('Breathing', 'javascript:alert(1)') })] }) });
  for (const text of ['one', 'two']) { type(text); enter(); await settle(); }
  buttons('Open this exercise')[0].click();
  buttons('Open the breathing guide')[0].click();
  assert.deepEqual(calls, [['exercise', 'grounding'], ['breathing']]);
  assert.deepEqual($('chatMessages').querySelectorAll('.video-card').map((v) => v.querySelector('a')?.getAttribute('href')), ['https://example.org/v', undefined]);
  assert.equal($('chatMessages').querySelector('.message-note').textContent, 'A note');
});

test('chat: says so when a reply could not be saved', async () => {
  signIn();
  await initChat({ api: fakeApi({ chat: [reply({ saved: false })] }) });
  type('hello');
  enter();
  await settle();
  assert.match($('chatMessages').textContent, /could not be saved/);
});

test('mood: sent only after it was chosen, shown in words, and cleared after sending', async () => {
  signIn();
  const fake = fakeApi();
  await initChat({ api: fake });
  $('moodToggle').click();
  assert.deepEqual([$('moodDrawer').hidden, $('moodToggle').getAttribute('aria-expanded'), $('moodSummary').textContent], [false, 'true', 'No mood added']);
  const [low] = $('moodEnergy').querySelectorAll('[data-value="LOW"]');
  low.click();
  enter();
  assert.match($('chatNotice').textContent, /choose a mood from 1 to 10/); // a number is not made up
  $('moodSlider').value = '3';
  $('moodSlider').fire('input');
  $('moodConcern').querySelectorAll('[data-value="Trouble sleeping"]')[0].click();
  assert.match($('moodSummary').textContent, /3 out of 10, low energy, about: trouble sleeping/);
  enter(); // a mood alone is enough
  await settle();
  assert.deepEqual(fake.sent[0].mood, { mood_score: 3, energy_level: 'LOW', primary_concern: 'Trouble sleeping' });
  assert.equal(lines()[0], 'me: Mood check-in: 3 out of 10, low energy. On my mind: Trouble sleeping');
  assert.deepEqual([$('moodSummary').textContent, low.getAttribute('aria-pressed')], ['No mood added', 'false']);
  type('next');
  enter();
  await settle();
  assert.equal(fake.sent[1].mood, null);

  $('moodSlider').value = '8';
  $('moodSlider').fire('input');
  $('moodClear').click();
  assert.equal($('moodSummary').textContent, 'No mood added');
  assert.equal(moodToSend({ score: null, energy: 'LOW', concern: null }), null);
  assert.equal(describeMood({ mood_score: 8 }), 'Mood check-in: 8 out of 10');
});

test('mood: the lowest mood shows the helplines even when the server is away', async () => {
  signIn();
  await initChat({ api: fakeApi({ chat: [offline()] }) });
  $('moodSlider').value = '1';
  $('moodSlider').fire('input');
  enter();
  await settle();
  assert.equal($('alertBanner').hidden, false);
  assert.ok($('chatMessages').querySelector('.helpline-call'));
});

test('putInChat opens the chat, keeps what is there, grows the box and puts the cursor at the end', async () => {
  await initChat({ api: fakeApi() });
  main.showView('voiceView');
  type('Before');
  $('chatInput').scrollHeight = 130;
  putInChat('My voice sounded tense.');
  const box = $('chatInput');
  assert.deepEqual([box.value, box.cursor, box.style.height, document.activeElement, $('chatView').hidden], ['Before\nMy voice sounded tense.', 30, '130px', box, false]);
  assert.equal(lines().length, 0);
});

// ---------- insights.js ----------

const ANALYSIS = {
  condition: 'Depression', condition_source: 'bert', confidence: 0.8, calibrated_confidence: 0.7, severity: 'MODERATE', polyvagal_state: 'DORSAL_VAGAL',
  symptoms: ['low energy'], warning_signs: [], sentiment_score: -0.4, uncertainty: 0.3, uncertainty_level: 'LOW', observation: 'You sound tired.', advice: null,
};
const FUSION = {
  inputs_used: ['text', 'mood'], weights: { text: 0.6, mood: 0.4 }, distress: 0.5, disagreement: 0.1, uncertainty: 0.3, uncertainty_level: 'MODERATE', explanation: 'Because.',
  comparison: { text_only: { condition: 'Depression', distress: 0.4 }, voice_only: null, combined: { condition: 'Depression', distress: 0.5 } },
};
const insightsApi = { signedIn: () => true, latestQuestionnaires: async () => ({ phq9: { total_score: 12, max_score: 27, severity_label: 'Moderate', taken_at: '2026-12-20T10:00:00Z' }, gad7: null }) };

test('side panel: empty until there is a real answer, then plain words with the source', () => {
  initInsights({ api: insightsApi });
  assert.deepEqual([$('signalsBody').hidden, $('combineBody').hidden, $('stateUnknown').hidden], [true, true, false]);
  window.dispatchEvent(new CustomEvent('mindcare:reply', { detail: { response: reply({ stage_number: 3, stage_label: 'Support', analysis: ANALYSIS, multimodal_fusion: FUSION }) } }));
  assert.equal($('signalCondition').textContent, 'Low mood');
  assert.match($('signalSource').textContent, /a rough guess by a computer model/i);
  assert.deepEqual([$('signalConfidence').textContent, $('signalSeverity').textContent, $('signalSymptoms').textContent, $('signalWarnings').textContent], ['70%', 'Quite strong', 'low energy', 'None noticed']);
  assert.deepEqual($('stageSteps').children.map((li) => li.getAttribute('aria-current')), [null, null, 'step']);
  assert.equal($('stateCard').querySelector('[aria-current]').dataset.state, 'DORSAL_VAGAL');
  assert.equal($('combineUncertainty').textContent, 'Fairly unsure'); // the word of the server, not a limit of our own
  assert.match($('combineWeights').textContent, /60%.*40%/);
  assert.match($('comparisonBody').textContent, /Low mood.*Not measured/);
});

test('side panel: without a trained model there is no percentage, and nothing read is "not known"', () => {
  showReply(reply({ analysis: { ...ANALYSIS, condition: 'Unclear', condition_source: 'keyword_rules', confidence: null, calibrated_confidence: null, severity: 'NONE', symptoms: [], sentiment_score: null, polyvagal_state: 'UNKNOWN' } }));
  assert.deepEqual([$('signalConfidenceRow').hidden, $('signalCondition').textContent, $('signalSeverity').textContent, $('stateUnknown').hidden], [true, 'Not clear yet', 'Not known yet', false]);
  assert.equal(plainSeverity({ severity: 'NONE', condition: 'Normal' }), 'No sign of strain');
  assert.equal(plainUncertainty(undefined), 'Not known yet');
});

test('side panel: during an alert safety comes first and no stage or guess is shown', () => {
  showReply(reply({ stage_number: 3, stage_label: 'Support', analysis: ANALYSIS, multimodal_fusion: FUSION }));
  showReply(reply({ stage_number: 0, stage_label: 'Safety first', crisis_flag: true, alert: alertFor(DANGER), analysis: { ...ANALYSIS, condition: 'Suicidal', severity: 'CRITICAL' } }));
  assert.equal($('stageSteps').querySelectorAll('[aria-current]').length + $('stateCard').querySelectorAll('[aria-current]').length, 0);
  assert.deepEqual([$('signalsBody').hidden, $('combineBody').hidden, $('stageLabel').textContent], [true, true, 'Safety first']);
  assert.match($('signalsEmpty').textContent, /safety comes first/);
  // The message after an alert: still no "steady" and no stage
  showReply(reply({ stage_number: 0, stage_label: 'Checking in', analysis: { ...ANALYSIS, condition: 'Normal', severity: 'NONE' } }));
  assert.deepEqual([$('signalsBody').hidden, $('stageLabel').textContent, $('stageSteps').querySelector('[aria-current]')], [true, 'Checking in', null]);
});

test('side panel: only real questionnaire results, and a new chat empties the guesses but not these', async () => {
  initInsights({ api: insightsApi });
  await settle();
  assert.match($('phq9Result').textContent, /12 out of 27: Moderate.*20 Dec 2026/);
  assert.deepEqual([$('gad7Result').textContent, $('gad7Meter').hidden, $('phq9Meter').value], ['Not answered yet', true, '12']);
  window.dispatchEvent(new CustomEvent('mindcare:reply', { detail: { response: reply({ analysis: ANALYSIS }) } }));
  assert.match($('phq9Result').textContent, /12 out of 27/);
  window.dispatchEvent(new CustomEvent('mindcare:questionnaire', { detail: { result: { questionnaire: 'GAD-7', total_score: 5, max_score: 21, severity_label: 'Mild', taken_at: '2026-12-24T10:00:00Z' } } }));
  assert.match($('gad7Result').textContent, /5 out of 21/);
  window.dispatchEvent(new CustomEvent('mindcare:session', { detail: { reason: 'new chat' } }));
  assert.deepEqual([$('signalsBody').hidden, /12 out of 27/.test($('phq9Result').textContent)], [true, true]);
});

// ---------- how.js ----------

const TRACE = {
  safety: { status: 'done', latency_ms: 4, found: 'SAFE' }, language: { status: 'done', latency_ms: 10 }, classifier: { status: 'no_answer', latency_ms: 2500, service: 'offline' },
  voice: { status: 'skipped' }, fusion: { status: 'done', latency_ms: 1 }, reply: { status: 'done', latency_ms: 3, detail: 'Written from the built-in texts.' }, total_ms: 2520.4,
};
const pill = (step) => $('howSteps').querySelector(`[data-step="${step}"]`).querySelector('.step-status').textContent;
const facts = (step) => $('howSteps').querySelector(`[data-step="${step}"]`).querySelector('.step-facts').textContent;

test('how it works: every step says "not run yet" before an example, and only the trace fills it', async () => {
  const [wait, answer] = later();
  const bodies = [];
  initHow({ api: { demo: (body) => { bodies.push(body); return wait(); } } });
  assert.equal(pill('safety'), 'Not run yet');
  window.dispatchEvent(new CustomEvent('mindcare:reply', { detail: { response: reply({ pipeline_trace: TRACE }) } }));
  assert.deepEqual([pill('safety'), pill('understand'), pill('store'), $('howTotal').textContent], ['No danger found by the rules', 'Partly done', 'Saved', '2520 ms']);
  $('howDemos').querySelector('[data-demo="panic"]').click();
  assert.deepEqual([pill('safety'), pill('store'), $('howTotal').textContent], ['Not run yet', 'Not run yet', '–']);
  const names = ['transcript', 'pitch_mean_hz', 'pitch_variability', 'speaking_rate_wpm', 'energy_rms', 'pause_ratio', 'duration_seconds'];
  assert.deepEqual(Object.keys(bodies[0].voice_input), names);
  answer(reply({ pipeline_trace: TRACE, saved: false, treatment_plan: { exercise: {} } }));
  await settle();
  assert.equal(pill('store'), 'Not saved');
  assert.doesNotMatch($('howView').textContent, /\[object|undefined|NaN/);
  assert.equal(facts('input').includes('No voice measurements'), true);
});

test('how it works: only the example of danger sounds like danger', () => {
  assert.deepEqual(Object.entries(DEMOS).map(([key, { body }]) => [key, checkText(body.message).detected]), [['panic', false], ['low', false], ['crisis', true], ['calm', false]]);
});

test('how it works: a topic is only credited to the words when the part that reads them did answer', () => {
  const answer = reply({ analysis: { ...ANALYSIS, condition_source: 'mood_checkin' }, multimodal_fusion: FUSION, pipeline_trace: TRACE });
  assert.doesNotMatch(describeTrace(answer).understand.facts.join(), /Topic/);
  assert.match(describeTrace(answer).combine.facts[0], /low mood.*rough guess.*mood you chose/);
  answer.pipeline_trace = { ...TRACE, classifier: { status: 'done' } };
  assert.match(describeTrace(answer).understand.facts.join(), /from the words alone: low mood/);
});

test('how it works: a crisis example shows the danger, raises no alarm and enters no chat', async () => {
  const alert = alertFor(DANGER);
  const skipped = { status: 'skipped', detail: 'Not needed.' };
  initHow({ api: { demo: async () => reply({ alert, crisis_flag: true, pipeline_trace: { safety: { status: 'alert', found: 'CRITICAL' }, language: skipped, classifier: skipped, fusion: skipped, reply: skipped } }) } });
  $('howDemos').querySelector('[data-demo="crisis"]').click();
  await settle();
  assert.deepEqual([pill('safety'), pill('understand'), pill('combine'), pill('reply')], ['Danger found', 'Skipped', 'Skipped', 'The helplines are the reply']);
  assert.deepEqual([$('alertModal').hidden, $('alertBanner').hidden, seen('reply'), $('chatMessages').childElementCount], [true, true, 0, 0]);
});

test('how it works: without a server no step claims to have run', async () => {
  initHow({ api: { demo: async () => { throw offline(); } } });
  $('howDemos').querySelector('[data-demo="crisis"]').click();
  await settle();
  assert.match($('howNotice').textContent, /did not run/);
  for (const step of ['input', 'safety', 'understand', 'combine', 'reply', 'store']) assert.equal(pill(step), 'Not run yet');
});

test('how it works: an answer without a trace claims nothing about the steps', () => {
  const steps = describeTrace(reply({ pipeline_trace: {}, saved: false }));
  assert.deepEqual([steps.safety.state[1], steps.understand.state[1], steps.combine.state[1], steps.reply.state[1], steps.store.state[1]], ['Not run yet', 'Not run yet', 'Not run yet', 'Not run yet', 'Not saved']);
});

// ---------- main.js ----------

test('one broken feature does not stop the others', () => {
  const error = mock.method(console, 'error', () => {});
  const started = [];
  main.startPage({ initAlerts: () => started.push('a'), initBroken: () => { throw new Error('x'); }, initChat: () => started.push('c') });
  error.mock.restore();
  assert.deepEqual(started, ['a', 'c']);
});

test('the whole page starts, moves between screens and tells the truth about the connection', async () => {
  mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  let up = false;
  setGlobal('fetch', async () => { if (!up) throw new TypeError('away'); return new Response(JSON.stringify({ external_ai: false, services: { database: { online: true } } })); });
  main.startPage();
  await new Promise((resolve) => { setImmediate(resolve); });
  assert.deepEqual([$('statusDot').classList.contains('is-offline'), seen('offline')], [true, 1]);
  assert.match($('statusText').textContent, /Not connected/);
  up = true;
  mock.timers.tick(15000);
  await new Promise((resolve) => { setImmediate(resolve); });
  assert.deepEqual([$('statusDot').className.includes('is-online'), $('statusText').textContent, seen('online')], [true, 'Connected', 1]);

  $('helplinesButton').click();
  assert.deepEqual([$('safetyView').hidden, $('chatView').hidden, document.activeElement.tagName], [false, true, 'H1']);
  $('mainNav').querySelector('[data-view="howView"]').click();
  assert.equal($('mainNav').querySelector('[aria-current="page"]').dataset.view, 'howView');
  $('chatView').querySelector('[data-open="disclaimerModal"]').click();
  assert.equal($('disclaimerModal').hidden, false);
  closeModal('disclaimerModal');
});

test('with storage blocked the page still starts, and danger still brings up the helplines', async () => {
  mock.timers.enable({ apis: ['setTimeout', 'setInterval'] });
  setGlobal('localStorage', blocked);
  setGlobal('sessionStorage', blocked);
  const error = mock.method(console, 'error', () => {});
  main.startPage();
  type(DANGER);
  enter();
  await settle();
  assert.deepEqual([error.mock.callCount(), $('alertModal').hidden, $('alertBanner').hidden], [0, false, false]);
  error.mock.restore();
});
