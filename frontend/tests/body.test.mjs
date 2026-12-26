// Voice measurements, speaking into the chat box, breathing exercises and questionnaires. Start with: npm test
import assert from 'node:assert/strict';
import { setMaxListeners } from 'node:events';
import fs from 'node:fs';
import test, { beforeEach } from 'node:test';

// ---------- A small pretend page, with only what these scripts use ----------

class Node extends EventTarget {
  constructor(tag = 'div') {
    super();
    Object.assign(this, { tagName: tag.toUpperCase(), children: [], parentElement: null, attributes: {}, dataset: {}, className: '',
      value: '', checked: false, disabled: false, hidden: false, isConnected: true });
    this.style = { setProperty: (name, value) => { this.style[name] = value; } };
  }
  setAttribute(name, value) { this.attributes[name] = String(value); if (['value', 'name', 'type', 'id'].includes(name)) this[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  removeAttribute(name) { delete this.attributes[name]; if (name === 'value') this.value = undefined; }
  toggleAttribute(name, on) { this[name] = on; }
  append(...nodes) {
    for (const node of nodes) {
      if (node instanceof Node && node.tagName === '#FRAGMENT') { this.append(...node.children); continue; }
      if (node instanceof Node) node.parentElement = this;
      this.children.push(node instanceof Node ? node : String(node));
    }
  }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  after(node) { this.parentElement.append(node); }
  hasChildNodes() { return this.children.length > 0; }
  remove() {}
  get textContent() { return this.children.map((c) => (typeof c === 'string' ? c : c.textContent)).join(''); }
  set textContent(text) { this.children = text === '' ? [] : [String(text)]; }
  get all() { return this.children.flatMap((c) => (typeof c === 'string' ? [] : [c, ...c.all])); }
  contains(node) { return node === this || this.all.includes(node); }
  closest() { return null; }
  matches(selector) {
    const [, tag, name, checked] = /^(\w+)?(?:\[name="(.+?)"\])?(:checked)?$/.exec(selector) ?? [];
    return (!tag || this.tagName === tag.toUpperCase()) && (!name || this.name === name) && (!checked || this.checked);
  }
  querySelector(selector) { return this.all.find((n) => selector !== '.modal-panel' && n.matches(selector)) ?? null; }
  querySelectorAll(selector) { return this.all.filter((n) => (selector === '[data-category]' ? n.dataset.category : n.matches(selector))); }
  getClientRects() { return [1]; }
  getContext() { return null; }
  reset() { for (const n of this.all) n.checked = false; }
  focus() { document.activeElement = this; }
  click() { if (!this.disabled) this.dispatchEvent(new Event('click')); }
}

const nodes = new Map();
const $ = (id) => {
  if (!nodes.has(id)) nodes.set(id, new Node());
  return nodes.get(id);
};
globalThis.window = globalThis;
const windowEvents = new EventTarget();
setMaxListeners(0, windowEvents); // each test makes its own microphone
window.addEventListener = windowEvents.addEventListener.bind(windowEvents);
window.dispatchEvent = windowEvents.dispatchEvent.bind(windowEvents);
globalThis.document = Object.assign(new EventTarget(), {
  hidden: false, activeElement: null, getElementById: $,
  createElement: (tag) => new Node(tag), createDocumentFragment: () => new Node('#fragment'), querySelector: () => null,
});
setMaxListeners(0, document);
const saved = new Map();
globalThis.localStorage = {
  getItem: (k) => saved.get(k) ?? null, setItem: (k, v) => saved.set(k, v), removeItem: (k) => saved.delete(k),
  key: (i) => [...saved.keys()][i], get length() { return saved.size; },
};

const { store, localDate } = await import('../src/store.js');
const { api } = await import('../src/api.js');
const voice = await import('../src/voice-analysis.js');
const { ChatMicrophone, Microphone, belongsTo, joinText } = await import('../src/voice.js');
const exercises = await import('../src/exercises.js');
const assessments = await import('../src/assessments.js');
const { checkText } = await import('../src/crisis.js');
const { clearAlert } = await import('../src/alerts.js');
const library = JSON.parse(fs.readFileSync(new URL('../src/wellness-library.json', import.meta.url), 'utf8')).exercises;

const settle = async () => { for (let i = 0; i < 20; i++) await Promise.resolve(); };

// A clock that only moves when a test says so.
const clock = { now: 0, timers: new Map(), id: 0 };
const realTimers = { setTimeout, clearTimeout, setInterval, clearInterval, now: performance.now.bind(performance) };
const addTimer = (run, ms, every) => { clock.timers.set(++clock.id, { run, at: clock.now + Math.max(ms, 0), every }); return clock.id; };
function stopClock() {
  clock.now = 1000;
  clock.timers.clear();
  globalThis.setTimeout = (run, ms = 0) => addTimer(run, ms);
  globalThis.setInterval = (run, ms) => addTimer(run, ms, ms);
  globalThis.clearTimeout = globalThis.clearInterval = (id) => clock.timers.delete(id);
  performance.now = () => clock.now;
}
function advance(ms) {
  const end = clock.now + ms;
  for (;;) {
    const [id, timer] = [...clock.timers].sort((a, b) => a[1].at - b[1].at)[0] ?? [];
    if (!timer || timer.at > end) break;
    clock.now = timer.at;
    if (timer.every) timer.at += timer.every; else clock.timers.delete(id);
    timer.run();
  }
  clock.now = end;
}

beforeEach(() => {
  saved.clear();
  document.hidden = false;
  stopClock();
});
test.after(() => {
  Object.assign(globalThis, { setTimeout: realTimers.setTimeout, clearTimeout: realTimers.clearTimeout, setInterval: realTimers.setInterval, clearInterval: realTimers.clearInterval });
  performance.now = realTimers.now;
});

// ---------- Voice measurements ----------

const RATE = 48000;
const tone = (hz, seconds, size = 0.3, rate = RATE) => Float32Array.from({ length: seconds * rate }, (_, i) => size * Math.sin((2 * Math.PI * hz * i) / rate));
// Like a voice: a low note with weaker notes above it
const buzz = (hz, seconds) => Float32Array.from({ length: seconds * RATE }, (_, i) =>
  [1, 0.8, 0.6, 0.5, 0.4].reduce((sum, size, n) => sum + 0.1 * size * Math.sin((2 * Math.PI * hz * (n + 1) * i) / RATE), 0));
let seed = 1;
const random = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647 - 0.5; };
const noise = (seconds, size) => Float32Array.from({ length: seconds * RATE }, () => 2 * size * random());
const joined = (...parts) => {
  const out = new Float32Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const part of parts) { out.set(part, at); at += part.length; }
  return out;
};
const measure = (...parts) => voice.analyseRecording([joined(...parts)], RATE);

test('the pitch of a tone is measured, for low and high voices and any sample rate', () => {
  for (const hz of [70, 85, 120, 165, 210, 300, 390]) {
    for (const sound of [tone(hz, 1), buzz(hz, 1)]) {
      const { pitch_mean_hz } = measure(sound);
      assert.ok(Math.abs(pitch_mean_hz - hz) < hz * 0.02, `${hz} Hz was read as ${pitch_mean_hz}`);
    }
  }
  for (const rate of [8000, 16000, 22050, 44100, 96000]) {
    const { pitch_mean_hz } = voice.analyseRecording([tone(200, 1, 0.3, rate)], rate);
    assert.ok(Math.abs(pitch_mean_hz - 200) < 4, `${rate}: ${pitch_mean_hz}`);
  }
});

test('nothing is made up for silence, noise, or a recording that is too short', () => {
  const quiet = measure(new Float32Array(3 * RATE));
  assert.deepEqual(quiet, { pitch_mean_hz: null, pitch_variability: null, energy_rms: null, pause_ratio: null, duration_seconds: 3 });
  assert.equal(measure(noise(3, 0.0005)).energy_rms, null);
  const hiss = measure(noise(3, 0.2));
  assert.deepEqual([hiss.pitch_mean_hz, hiss.pitch_variability, hiss.pause_ratio], [null, null, null]);
  assert.equal(measure(tone(200, 0.2)).pitch_mean_hz, null);
  assert.equal(measure(new Float32Array(0)).pitch_mean_hz, null);
  assert.equal(voice.summarise([], 0).energy_rms, null);
  for (const hz of [30, 45, 500, 1000, 3000]) assert.equal(measure(tone(hz, 1)).pitch_mean_hz, null, `${hz} Hz is not a speaking voice`);
  for (const result of [quiet, hiss]) {
    assert.match(voice.impression(result), /Too little could be measured/);
    assert.equal(voice.chatSentence(result), null);
  }
  assert.equal(voice.describeNumbers(quiet).pitch, 'Not measured');
});

test('pauses are judged against the level of the recording itself', () => {
  const hush = (seconds) => noise(seconds, 0.001);
  assert.ok(Math.abs(measure(buzz(120, 1), hush(1), buzz(120, 1)).pause_ratio - 1 / 3) < 0.05);
  // the same recording, 20 times quieter
  const quieter = joined(buzz(120, 1), hush(1), buzz(120, 1)).map((s) => s / 20);
  assert.ok(Math.abs(voice.analyseRecording([quieter], RATE).pause_ratio - 1 / 3) < 0.05);
  assert.equal(measure(hush(2), buzz(120, 2), hush(2)).pause_ratio, 0, 'waiting before and after is not a pause');
  assert.equal(measure(buzz(120, 2)).pause_ratio, 0);
});

test('loudness is the real level, also with two channels', () => {
  assert.ok(Math.abs(measure(tone(200, 1, 0.5)).energy_rms - 0.354) < 0.005);
  assert.ok(Math.abs(voice.analyseRecording([tone(200, 1, 0.5), tone(200, 1, 0.5)], RATE).energy_rms - 0.354) < 0.005);
});

test('a calm high voice is not called tense, and a flat one needs long pauses too', () => {
  assert.match(voice.impression(measure(buzz(210, 3))), /fairly steady\. This is a rough guess\.$/);
  assert.match(voice.impression(measure(buzz(120, 1), noise(1.5, 0.001), buzz(120, 1))), /flat, with long pauses/);
  assert.match(voice.impression(measure(buzz(110, 1), buzz(170, 1))), /up and down/);
});

test('a minute of sound takes well under two seconds, and progress is reported', () => {
  const steps = [];
  const minute = buzz(150, 60);
  const started = realTimers.now();
  voice.analyseRecording([minute], RATE, (p) => steps.push(p));
  assert.ok(realTimers.now() - started < 2000);
  assert.ok(steps.length > 3 && steps.at(-1) === 1 && steps.every((p, i) => p >= (steps[i - 1] ?? 0)));
});

test('the worker sends progress and then the result', async () => {
  const sent = [];
  globalThis.self = { postMessage: (message) => sent.push(message) };
  await import('../src/voice-worker.js');
  self.onmessage({ data: { channels: [tone(200, 20, 0.3, 16000)], sampleRate: 16000 } });
  assert.ok(sent.length > 1 && sent[0].progress >= 0);
  assert.equal(sent.at(-1).result.duration_seconds, 20);
});

test('the speaking rate counts only from the first to the last word', () => {
  assert.equal(voice.speakingRate([{ at: 12000, words: 1 }, { at: 14000, words: 6 }, { at: 16000, words: 11 }]), 150);
  assert.equal(voice.speakingRate([]), null);
  assert.equal(voice.speakingRate([{ at: 0, words: 12 }]), null, 'one step says nothing about speed');
  assert.equal(voice.speakingRate([{ at: 0, words: 1 }, { at: 500, words: 9 }]), null);
});

test('the sentences for the chat never sound like an emergency', () => {
  for (const [mean, sd, pauses] of [[120, 5, 0.5], [120, 60, 0.1], [200, 25, 0.1]]) {
    const sentence = voice.chatSentence({ pitch_mean_hz: mean, pitch_variability: sd, pause_ratio: pauses, energy_rms: 0.1, duration_seconds: 9 });
    assert.equal(checkText(sentence).level, 'SAFE');
  }
});

// ---------- Speaking into the chat box ----------

let tracks;
let recognisers;
let askMicrophone;

class FakeRecognition {
  constructor() { recognisers.push(this); }
  start() { this.on = true; this.onstart(); }
  stop() { this.stopped = true; }
  abort() { this.on = false; }
  hear(...phrases) { this.onresult({ results: phrases.map((transcript) => [{ transcript }]) }); }
  end() { this.on = false; this.onend(); }
}
class FakeAudioContext {
  sampleRate = RATE;
  state = 'running';
  resume() { return Promise.resolve(); }
  close() { this.state = 'closed'; return Promise.resolve(); }
  createMediaStreamSource() { return { connect() {} }; }
  createAnalyser() { return { fftSize: 0, getFloatTimeDomainData: (out) => out.set(tone(230, 0.2).subarray(0, out.length)) }; }
}
function fakeTrack() {
  const track = Object.assign(new EventTarget(), { live: true, stop() { track.live = false; } });
  tracks.push(track);
  return { getTracks: () => [track] };
}
function newMicrophone({ asked = true } = {}) {
  tracks = [];
  recognisers = [];
  askMicrophone = async () => fakeTrack();
  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { userAgent: 'Desktop', mediaDevices: { getUserMedia: (c) => askMicrophone(c) } } });
  globalThis.AudioContext = FakeAudioContext;
  globalThis.SpeechRecognition = FakeRecognition;
  if (asked) store.set('speechNoticeAccepted', true);
  const parts = { input: new Node('textarea'), button: new Node('button'), status: new Node('p') };
  return Object.assign(new ChatMicrophone(parts), { type(text) { parts.input.value = text; parts.input.dispatchEvent(new Event('input')); } });
}
const liveTracks = () => tracks.filter((t) => t.live).length;

test('spoken words are added to what was typed, measured, and handed over once', async () => {
  const mic = newMicrophone();
  mic.type('I want to say:');
  mic.button.click();
  await settle();
  assert.equal(mic.button.getAttribute('aria-pressed'), 'true');
  advance(1000);
  recognisers[0].hear('today was');
  advance(4000);
  recognisers[0].hear('today was hard but I got', 'through all of it');
  assert.equal(mic.input.value, 'I want to say: today was hard but I got through all of it');
  mic.button.click();
  assert.equal(liveTracks(), 0, 'released at once');
  recognisers[0].end();
  assert.equal(mic.button.getAttribute('aria-pressed'), 'false');
  const result = mic.takeResult(mic.input.value);
  assert.ok(Math.abs(result.pitch_mean_hz - 230) < 3, 'the live sound is really measured');
  assert.equal(result.speaking_rate_wpm, 120);
  assert.equal(result.transcript, 'today was hard but I got through all of it');
  assert.equal(mic.takeResult(mic.input.value), null, 'only once');
});

test('silence, a refusal or a missing microphone leaves the draft alone and measures nothing', async () => {
  const mic = newMicrophone();
  mic.type('I have not decided whether to share this');
  mic.button.click();
  await settle();
  recognisers[0].end();
  assert.match(mic.status.textContent, /No words were recognised/);
  for (const [name, text] of [['NotAllowedError', /blocked/], ['NotFoundError', /No microphone/]]) {
    askMicrophone = async () => { throw Object.assign(new Error(), { name }); };
    mic.button.click();
    await settle();
    assert.match(mic.status.textContent, text);
    assert.equal(mic.button.getAttribute('aria-pressed'), 'false');
  }
  assert.equal(recognisers.length, 1, 'speech recognition does not start without a microphone');
  assert.equal(mic.input.value, 'I have not decided whether to share this');
  assert.equal(mic.takeResult(mic.input.value), null);
});

test('clicking twice while the browser is still asking leaves no microphone on', async () => {
  const mic = newMicrophone();
  const answers = [];
  askMicrophone = () => new Promise((resolve) => answers.push(resolve));
  mic.button.click();
  mic.button.click();
  mic.button.click();
  await settle();
  answers.forEach((resolve) => resolve(fakeTrack()));
  await settle();
  assert.equal(tracks.length, 2);
  assert.equal(liveTracks(), 1);
  mic.stop();
  assert.equal(liveTracks(), 0);
});

test('the microphone is released when the view changes, the page is hidden, or it is unplugged', async () => {
  for (const leave of [
    () => window.dispatchEvent(new CustomEvent('mindcare:view', { detail: { view: 'safetyView' } })),
    () => { document.hidden = true; document.dispatchEvent(new Event('visibilitychange')); document.hidden = false; },
    () => tracks[0].dispatchEvent(new Event('ended')),
  ]) {
    const mic = newMicrophone();
    mic.button.click();
    await settle();
    assert.equal(liveTracks(), 1);
    leave();
    assert.equal(liveTracks(), 0);
    assert.ok(recognisers[0].stopped);
    advance(4000); // no last words arrive
    assert.equal(mic.recording, false);
  }
});

test('only one microphone is open at a time', async () => {
  newMicrophone();
  let lost = 0;
  const first = new Microphone({ onLost: () => { lost += 1; } });
  const second = new Microphone();
  await first.open();
  await second.open();
  assert.deepEqual([lost, liveTracks()], [1, 1]);
  second.close();
  assert.equal(liveTracks(), 0);
});

test('measurements are dropped when the box is cleared or something else is sent', async () => {
  const speak = async (mic) => {
    mic.button.click();
    await settle();
    recognisers.at(-1).hear('my exams went badly this week');
    recognisers.at(-1).end();
  };
  let mic = newMicrophone();
  await speak(mic);
  mic.type('');
  mic.type('my exams went badly this week');
  assert.equal(mic.takeResult(mic.input.value), null);
  mic = newMicrophone();
  await speak(mic);
  assert.equal(mic.takeResult('hello there'), null);
  mic = newMicrophone();
  await speak(mic);
  const corrected = mic.takeResult('My exam went badly this week');
  assert.equal(corrected.transcript, null, 'deleted words stay private');
});

test('typing while speaking keeps both, and sending in the middle ends the recording', async () => {
  const mic = newMicrophone();
  mic.button.click();
  await settle();
  recognisers[0].hear('I feel');
  mic.type('I feel (typed)');
  recognisers[0].hear('I feel tired');
  assert.equal(mic.input.value, 'I feel (typed) tired');
  mic.takeResult(mic.input.value);
  mic.input.value = '';
  assert.equal(liveTracks(), 0);
  recognisers[0].hear('I feel tired today');
  assert.equal(mic.input.value, '', 'late words do not come back');
});

test('the first use asks before anything is switched on, and the answer is remembered', async () => {
  const mic = newMicrophone({ asked: false });
  mic.button.click();
  await settle();
  assert.match($('confirmText').textContent, /may send the sound/);
  assert.equal(tracks.length, 0);
  $('confirmNo').onclick();
  await settle();
  assert.deepEqual([tracks.length, mic.recording], [0, false]);
  mic.button.click();
  await settle();
  $('confirmYes').onclick();
  await settle();
  assert.equal(tracks.length, 1);
  assert.equal(store.get('speechNoticeAccepted'), true);
  mic.takeResult('');
});

test('without speech recognition the app says so and does not open the microphone', () => {
  const mic = newMicrophone();
  globalThis.SpeechRecognition = undefined;
  mic.button.click();
  assert.match(mic.status.textContent, /cannot turn speech into text/);
  assert.deepEqual([tracks.length, mic.recording], [0, false]);
});

test('text helpers for speaking', () => {
  assert.equal(joinText('', 'hello'), 'hello');
  assert.equal(joinText('a', 'b'), 'a b');
  assert.equal(joinText('a\n', 'b'), 'a\nb');
  assert.ok(belongsTo('मुझे नींद नहीं आती', 'मुझे नींद नहीं आती है'));
  assert.ok(!belongsTo('', 'anything'));
});

// ---------- Exercises ----------

const byId = (id) => library.find((e) => e.id === id);

test('every breathing step lasts exactly as long as the library says', () => {
  for (const { breathing } of library.filter((e) => e.breathing)) {
    const changes = [];
    let finishedAt = null;
    const timer = new exercises.BreathTimer(breathing, {
      onSecond: ({ cycle, index, secondsLeft }) => {
        assert.ok(secondsLeft >= 1);
        if (changes.at(-1)?.key !== `${cycle}/${index}`) changes.push({ key: `${cycle}/${index}`, at: clock.now });
      },
      onFinished: () => { finishedAt = clock.now; },
    });
    timer.start();
    const began = clock.now;
    advance(3600 * 1000);
    const lengths = changes.map((c, i) => ((changes[i + 1]?.at ?? finishedAt) - c.at) / 1000);
    const expected = Array.from({ length: breathing.cycles }, () => breathing.phases.map((p) => p.seconds)).flat();
    assert.deepEqual(lengths, expected);
    assert.equal((finishedAt - began) / 1000, expected.reduce((a, b) => a + b, 0));
    assert.equal(timer.running, false);
  }
});

test('starting again leaves no second timer, and stopping early is not finishing', () => {
  let finished = 0;
  const seen = [];
  const timer = new exercises.BreathTimer(byId('box_breathing').breathing, { onSecond: (p) => seen.push(p.secondsLeft), onFinished: () => { finished += 1; } });
  timer.start();
  timer.start();
  advance(2400);
  assert.deepEqual(seen.slice(1), [4, 3, 2]);
  assert.equal(clock.timers.size, 1);
  timer.stop();
  timer.start();
  assert.equal(clock.timers.size, 1);
  timer.stop();
  advance(3600 * 1000);
  assert.deepEqual([finished, clock.timers.size], [0, 0]);
});

const find = (root, text) => root.all.find((n) => n.tagName === 'BUTTON' && n.textContent.includes(text));
const ORIGINAL_API = { ...api };
let pageReady = false;

function openPage() {
  Object.assign(api, ORIGINAL_API, { library: async () => ({ exercises: library }) });
  if (pageReady) return;
  pageReady = true;
  const tabs = ['ALL', 'BREATHWORK', 'SOMATIC', 'JOURNALING'].map((category) => {
    const tab = new Node('button');
    tab.dataset.category = category;
    tab.textContent = category;
    return tab;
  });
  $('libraryTabs').append(...tabs);
  const rating = ['VERY_HELPFUL', 'NOT_HELPFUL'].map((value) => {
    const radio = new Node('input');
    Object.assign(radio, { name: 'helpfulness', value });
    return radio;
  });
  $('exerciseFeedback').append(...rating);
  const row = new Node();
  row.append($('breathingStart'), $('breathingStop'));
  new Node().append(row);
  exercises.initExercises();
  assessments.initAssessments();
}

test('the breathing dialog: Stop, Start, a finished practice, and closing in the last step', () => {
  openPage();
  exercises.openBreathing();
  $('breathingStart').click();
  assert.equal($('breathingLabel').textContent, 'Breathe in');
  assert.match($('breathingOrb').className, /is-inhale/);
  advance(400);
  $('breathingStop').click();
  $('breathingStart').click();
  advance(120 * 1000 - 100);
  document.dispatchEvent(Object.assign(new Event('keydown'), { key: 'Escape' }));
  advance(60 * 1000);
  assert.deepEqual([store.get('breathDays'), clock.timers.size], [null, 0], 'closing early does not count');
  exercises.openBreathing();
  $('breathingStart').click();
  advance(120 * 1000);
  assert.match($('breathingLabel').textContent, /Finished/);
  $('breathingStart').click();
  advance(120 * 1000);
  assert.deepEqual(store.get('breathDays'), [localDate()], 'twice on one day is one day');
});

test('days in a row', () => {
  assert.equal(exercises.daysInARow([], '2026-12-24'), 0);
  assert.equal(exercises.daysInARow(['2026-12-24', '2026-12-24'], '2026-12-24'), 1);
  assert.equal(exercises.daysInARow(['2026-12-30', '2026-12-31', '2027-01-01'], '2027-01-02'), 3);
  assert.equal(exercises.daysInARow(['2026-12-20', '2026-12-21'], '2026-12-24'), 0);
});

test('the exercise dialog follows the data of the exercise, whatever its id', () => {
  openPage();
  exercises.openExercise({ ...byId('vagus_478'), id: 'renamed' });
  find($('exerciseBody'), 'Start').click();
  const label = () => $('exerciseBody').all.find((n) => n.getAttribute('aria-live')).textContent;
  assert.equal(label(), 'Breathe in');
  advance(4000);
  assert.equal(label(), 'Hold gently');
  advance(7000);
  assert.equal(label(), 'Breathe out slowly');
  exercises.openExercise('sensory_54321');
  assert.equal(clock.timers.size, 0, 'opening another exercise stops the first');
  assert.equal($('exerciseTitle').textContent, byId('sensory_54321').title);
});

test('feedback: only after finishing, nothing chosen, and the truth about what it does', async () => {
  openPage();
  store.set('consent', true);
  const sent = [];
  api.feedback = async (body) => { sent.push(body); return { saved: true, alert: null }; };
  const form = $('exerciseFeedback');
  exercises.openExercise('sensory_54321');
  assert.equal(form.hidden, true);
  find($('exerciseBody'), 'I have finished').click();
  assert.equal(form.hidden, false);
  form.dispatchEvent(new Event('submit'));
  await settle();
  assert.match($('exerciseFeedbackMessage').textContent, /choose one/);
  form.children[1].checked = true;
  form.dispatchEvent(new Event('submit'));
  await settle();
  assert.deepEqual(sent, [{ exercise_id: 'sensory_54321', helpfulness: 'NOT_HELPFUL', feedback_notes: null }]);
  assert.match($('exerciseFeedbackMessage').textContent, /only when nothing else fits/);
  exercises.openExercise('box_breathing');
  assert.ok(form.children.every((radio) => !radio.checked));
});

test('an exercise from a chat reply shows its own steps', () => {
  openPage();
  exercises.openExercise({ id: 'thought_record', title: 'Look at a thought', framework: 'CBT', steps: ['One', 'Two'], reflection_prompt: 'What now?', caution: null });
  assert.equal($('exerciseTitle').textContent, 'Look at a thought');
  assert.match($('exerciseBody').textContent, /OneTwo.*What now\?/);
  assert.equal($('exerciseBody').all.some((n) => n.className.startsWith('orb')), false);
});

test('writing exercises: saved through the server, or kept in the box and said so', async () => {
  openPage();
  store.set('consent', true);
  const write = async (text) => {
    exercises.openExercise('worry_container');
    const box = $('exerciseBody').all.find((n) => n.tagName === 'TEXTAREA');
    box.value = text;
    box.dispatchEvent(new Event('input'));
    find($('exerciseBody'), 'Save').click();
    await settle();
    return box;
  };
  api.addJournal = async () => { throw new Error('The server is off.'); };
  assert.equal((await write('My viva is tomorrow')).value, 'My viva is tomorrow');
  assert.match($('exerciseBody').textContent, /This was not saved\. The server is off\./);
  exercises.openExercise('worry_container');
  assert.equal($('exerciseBody').all.find((n) => n.tagName === 'TEXTAREA').value, 'My viva is tomorrow', 'closing does not lose it');

  api.addJournal = async (entry) => ({ entry, alert: null });
  assert.equal((await write('My viva is tomorrow')).value, '');
  assert.match($('exerciseBody').textContent, /Dashboard page, under "My notes"/);

  store.set('consent', false);
  api.addJournal = async () => assert.fail('sent without consent');
  $('alertBanner').hidden = true;
  await write('I want to kill myself');
  assert.equal($('alertBanner').hidden, false, 'help is shown without consent and without a server');
  assert.match($('exerciseBody').textContent, /not agreed/);
});

test('library: search, tab counts and the suggestion without a server', () => {
  openPage();
  assert.equal(exercises.filterExercises(library, 'ALL', '').length, library.length);
  assert.deepEqual(exercises.filterExercises(library, 'BREATHWORK', '4-7-8').map((e) => e.id), ['vagus_478']);
  assert.equal(exercises.filterExercises(library, 'ALL', 'zebra').length, 0);
  const counts = $('libraryTabs').children.map((tab) => Number(/\((\d+)\)/.exec(tab.textContent)[1]));
  assert.equal(counts[0], library.length);
  assert.equal(counts[1] + counts[2] + counts[3], library.length);
  for (const need of ['ACUTE_PANIC', 'LOW_ENERGY', 'WORK_STRESS', 'RACING_THOUGHTS_SLEEP', 'QUICK_RESET']) {
    const { recommended_activity: e, reason } = exercises.suggestLocally(library, need, 5, null);
    assert.equal(e.target_need, need);
    assert.ok(e.duration_mins <= 5 && reason.includes('meant for'));
  }
  assert.match(exercises.suggestLocally(library, 'WORK_STRESS', 2, null).reason, /did not find a good match/);
});

// ---------- Questionnaires ----------

const answersWith = (length, total) => Array.from({ length }, () => { const a = Math.min(3, total); total -= a; return a; });

test('the scores fall into the official ranges', () => {
  const label = (type, total) => assessments.scoreQuestionnaire(type, answersWith(type === 'phq9' ? 9 : 7, total)).severity_label;
  assert.deepEqual([0, 4, 5, 9, 10, 14, 15, 19, 20, 27].map((n) => label('phq9', n)),
    ['Minimal', 'Minimal', 'Mild', 'Mild', 'Moderate', 'Moderate', 'Moderately severe', 'Moderately severe', 'Severe', 'Severe']);
  assert.deepEqual([0, 4, 5, 9, 10, 14, 15, 21].map((n) => label('gad7', n)),
    ['Minimal', 'Minimal', 'Mild', 'Mild', 'Moderate', 'Moderate', 'Severe', 'Severe']);
});

test('a missing answer is never counted as "Not at all"', () => {
  for (const bad of [[], Array(8).fill(0), [...Array(8).fill(0), null], [...Array(8).fill(0), 4], Array(9)]) {
    assert.throws(() => assessments.scoreQuestionnaire('phq9', bad), RangeError);
  }
});

test('the wording is the official one', () => {
  const { phq9, gad7 } = assessments.QUESTIONNAIRES;
  assert.deepEqual([phq9.questions.length, gad7.questions.length], [9, 7]);
  assert.match(phq9.questions[7], /moving around a lot more than usual/);
  assert.match(phq9.questions[8], /better off dead or of hurting yourself/);
  assert.deepEqual(assessments.ANSWERS, ['Not at all', 'Several days', 'More than half the days', 'Nearly every day']);
});

const radios = (i) => $('questionnaireForm').querySelectorAll(`input[name="question${i}"]`);
const answer = (i, value) => { radios(i).forEach((r) => { r.checked = false; }); radios(i)[value].checked = true; radios(i)[value].dispatchEvent(new Event('change')); };
const send = async () => { $('questionnaireForm').dispatchEvent(new Event('submit')); await settle(); };

test('the buttons next to the chat open the questionnaires and the breathing guide', () => {
  openPage();
  for (const [button, dialog] of [['phq9Take', 'questionnaireModal'], ['gad7Take', 'questionnaireModal'], ['openBreathing', 'breathingModal']]) {
    $(dialog).hidden = true;
    $(button).click();
    assert.equal($(dialog).hidden, false, button);
  }
});

test('the form starts empty, groups each question, and wants every answer', async () => {
  openPage();
  api.questionnaire = async () => assert.fail('sent an unfinished form');
  store.set('consent', true);
  assessments.openQuestionnaire('phq9');
  assert.match($('questionnaireIntro').textContent, /^Over the last 2 weeks, how often have you been bothered/);
  assert.ok($('questionnaireForm').all.every((n) => !n.checked));
  assert.ok($('questionnaireForm').children.every((n) => n.tagName === 'FIELDSET' && n.children[0].tagName === 'LEGEND'));
  for (const i of [0, 1, 2]) answer(i, 0);
  assert.match($('questionnaireProgress').textContent, /^3 of 9/);
  await send();
  assert.match($('questionnaireMessage').textContent, /4, 5, 6, 7, 8, 9/);
});

test('question 9 above 0 shows help at once, without a server or consent', async () => {
  openPage();
  api.questionnaire = async () => assert.fail('sent without consent');
  for (const value of [1, 2, 3]) {
    saved.clear();
    clearAlert();
    assessments.openQuestionnaire('phq9');
    for (let i = 0; i < 8; i++) answer(i, 0);
    answer(8, value);
    assert.match($('questionnaireForm').textContent, /14416/, 'helplines appear under the question');
    await send();
    assert.equal($('alertModal').hidden, false);
    assert.match($('questionnaireResult').textContent, new RegExp(`${value} out of 27: Minimal`));
    assert.match($('questionnaireResult').textContent, /not a diagnosis.*was not saved/);
  }
  assessments.openQuestionnaire('phq9');
  answer(8, 2);
  answer(8, 0);
  assert.doesNotMatch($('questionnaireForm').textContent, /14416/);
});

test('a late answer is reported for the questionnaire it belongs to', async () => {
  openPage();
  store.set('consent', true);
  const results = [];
  window.addEventListener('mindcare:questionnaire', (event) => results.push(event.detail.result.questionnaire));
  let reply;
  api.questionnaire = (type, answers) => new Promise((resolve) => { reply = () => resolve({ ...assessments.scoreQuestionnaire(type, answers), alert: null }); });
  assessments.openQuestionnaire('phq9');
  for (let i = 0; i < 9; i++) answer(i, i < 6 ? 3 : 0);
  await send();
  assessments.openQuestionnaire('gad7');
  reply();
  await settle();
  assert.deepEqual(results, ['PHQ-9']);
  assert.equal($('questionnaireResult').textContent, '', 'the GAD-7 form stays as it is');
  assert.match($('questionnaireTitle').textContent, /GAD-7/);
});

test('a failed save still gives the result and says it was not saved', async () => {
  openPage();
  store.set('consent', true);
  api.questionnaire = async () => { throw new Error('The server is off.'); };
  assessments.openQuestionnaire('gad7');
  for (let i = 0; i < 7; i++) answer(i, 1);
  await send();
  assert.match($('questionnaireResult').textContent, /7 out of 21: Mild.*was not saved\. The server is off\./);
});
