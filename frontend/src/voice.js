// The microphone: opening and releasing it, and speaking into the chat box.
import { store } from './store.js';
import { $, confirmDialog } from './ui.js';
import { FRAME_SECONDS, measureFrame, speakingRate, summarise } from './voice-analysis.js';

const MAX_LETTERS = 5000;
const FRAME_EVERY_MS = 50;
const LAST_WORDS_MS = 3000; // how long to wait for the last words after Stop

const PROBLEMS = {
  refused: 'The microphone is blocked. To use it, allow the microphone for this page in your browser, then try again.',
  missing: 'No microphone was found.',
  busy: 'The microphone could not be opened. Another program may be using it.',
};

export function microphoneProblem(error) {
  if (['NotAllowedError', 'SecurityError'].includes(error?.name)) return PROBLEMS.refused;
  if (['NotFoundError', 'OverconstrainedError'].includes(error?.name)) return PROBLEMS.missing;
  return PROBLEMS.busy;
}

// Calls stop() when this view is left, or when the page is hidden or closed.
export function whenLeaving(view, stop) {
  window.addEventListener('mindcare:view', (event) => { if (event.detail?.view !== view) stop(); });
  window.addEventListener('mindcare:erased', stop);
  window.addEventListener('pagehide', stop);
  document.addEventListener('visibilitychange', () => { if (document.hidden) stop(); });
}

let inUse = null; // the one microphone this page has open, or is waiting for

// One use of the microphone. The sound is measured piece by piece and never kept.
export class Microphone {
  constructor({ onFrame = () => {}, onLost = () => {} } = {}) {
    this.onFrame = onFrame;
    this.onLost = onLost;
    this.frames = [];
    this.closed = false;
  }

  // Resolves to true when it is listening, and to false when it was closed while the browser was still asking.
  async open() {
    if (inUse) inUse.lose();
    inUse = this;
    try {
      if (!navigator.mediaDevices?.getUserMedia) throw new DOMException('Not available', 'NotFoundError');
      // The browser must not change the sound, or the numbers would describe its corrections instead of the voice.
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { autoGainControl: false, noiseSuppression: false, echoCancellation: false },
      });
      this.stream = stream;
      if (this.closed) { this.release(); return false; }
      for (const track of stream.getTracks()) track.addEventListener('ended', () => this.lose());
      this.context = new (window.AudioContext || window.webkitAudioContext)();
      await this.context.resume?.();
      if (this.closed) { this.release(); return false; }
      this.listen();
      return true;
    } catch (error) {
      const wasClosed = this.closed;
      this.close();
      if (wasClosed) return false;
      throw error;
    }
  }

  listen() {
    const { sampleRate } = this.context;
    const analyser = this.context.createAnalyser();
    analyser.fftSize = 2 ** Math.ceil(Math.log2(sampleRate * FRAME_SECONDS));
    this.context.createMediaStreamSource(this.stream).connect(analyser);
    const samples = new Float32Array(analyser.fftSize);
    this.startedAt = performance.now();
    this.timer = setInterval(() => {
      analyser.getFloatTimeDomainData(samples);
      const frame = measureFrame(samples, sampleRate);
      this.frames.push(frame);
      this.onFrame(frame, this.seconds());
    }, FRAME_EVERY_MS);
  }

  seconds() {
    return this.startedAt === undefined ? 0 : ((this.closedAt ?? performance.now()) - this.startedAt) / 1000;
  }

  result() {
    return summarise(this.frames, this.seconds());
  }

  // Forgets what was measured so far, but keeps listening.
  startOver() {
    this.frames = [];
    if (this.startedAt !== undefined) this.startedAt = performance.now();
  }

  release() {
    clearInterval(this.timer);
    this.stream?.getTracks().forEach((track) => track.stop());
    if (this.context && this.context.state !== 'closed') this.context.close().catch(() => {});
  }

  close() {
    if (this.closed) return;
    this.closed = true;
    this.closedAt = performance.now();
    if (inUse === this) inUse = null;
    this.release();
  }

  // Closed by something other than its owner: it was unplugged, blocked, or needed elsewhere.
  lose() {
    if (this.closed) return;
    this.close();
    this.onLost();
  }
}

// ---------- Speaking into the chat box ----------

export function joinText(before, spoken) {
  if (!spoken) return before;
  return before + (before && !/\s$/.test(before) ? ' ' : '') + spoken;
}

// Measurements only describe a message that still contains most of the words that were spoken.
export function belongsTo(spoken, text) {
  const words = (value) => value.toLowerCase().match(/[\p{L}\p{M}\p{N}']+/gu) ?? [];
  const inText = new Set(words(text));
  const said = words(spoken);
  return said.length > 0 && said.filter((word) => inText.has(word)).length >= said.length / 2;
}

const RECOGNITION_PROBLEMS = {
  'not-allowed': PROBLEMS.refused,
  'service-not-allowed': PROBLEMS.refused,
  'audio-capture': PROBLEMS.missing,
  network: 'Speech recognition needs an internet connection and could not reach its service. You can type instead.',
  'language-not-supported': 'Speech recognition is not available for this language. You can type instead.',
};

// How chat.js uses this:
//   const microphone = new ChatMicrophone();        // looks after #chatMic and #chatMicStatus itself, clicks included
//   api.chat({ message, voice: microphone.takeResult(message) });   // ends the recording and forgets the result
// Words go into the box as they are recognised. Nothing here ever sends a message.
export class ChatMicrophone {
  constructor({ input = $('chatInput'), button = $('chatMic'), status = $('chatMicStatus') } = {}) {
    Object.assign(this, { input, button, status, state: 'idle', result: null });
    this.reset();
    button.addEventListener('click', () => this.toggle());
    input.addEventListener('input', () => this.boxChanged());
    whenLeaving('chatView', () => this.stop());
  }

  get recording() {
    return this.state !== 'idle';
  }

  toggle() {
    return this.recording ? this.stop() : this.start();
  }

  show(state, text) {
    this.state = state;
    const on = state === 'starting' || state === 'listening';
    this.button.setAttribute('aria-pressed', String(on));
    this.status.textContent = text;
  }

  async start() {
    if (this.recording) return;
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition) {
      this.show('idle', 'This browser cannot turn speech into text. Please type instead.');
      return;
    }
    this.reset();
    const run = {};
    this.run = run; // anything that belongs to an older run is ignored

    if (!store.get('speechNoticeAccepted')) {
      this.show('asking', '');
      const agreed = await confirmDialog({
        title: 'Before you speak',
        text: 'To turn your speech into text, your browser may send the sound to its own speech service, for example Google or Microsoft. '
          + 'MindCare does not record or store the sound. Your words appear in the message box, and nothing is sent to the chat until you press Send.',
        confirmLabel: 'Use the microphone',
      });
      if (this.run !== run) return;
      if (!agreed) return this.show('idle', 'The microphone was not turned on. You can type instead.');
      store.set('speechNoticeAccepted', true);
    }

    this.show('starting', 'Waiting for the microphone…');
    this.before = this.written = this.input.value;

    // Phones give the microphone to one listener at a time, so there the words come first and nothing is measured.
    const isPhone = /Android|iPhone|iPad|iPod/i.test(navigator.userAgent);
    if (!isPhone && navigator.mediaDevices?.getUserMedia) {
      const microphone = new Microphone({ onLost: () => this.stop() });
      this.microphone = microphone;
      try {
        if (!await microphone.open() || this.run !== run) return;
      } catch (error) {
        if (this.run === run) this.finish(microphoneProblem(error));
        return;
      }
    }
    this.recognise(Recognition, run, isPhone);
  }

  recognise(Recognition, run, isPhone) {
    const recognition = new Recognition();
    this.recognition = recognition;
    recognition.lang = 'en-IN';
    recognition.interimResults = true;
    recognition.continuous = !isPhone; // Android repeats earlier words when this is on
    const mine = (handler) => (event) => { if (this.run === run) handler(event); };
    recognition.onstart = mine(() => { if (this.state === 'starting') this.show('listening', 'Listening. Press the button again to stop.'); });
    recognition.onresult = mine((event) => this.heard(event));
    recognition.onerror = mine((event) => { this.problem = RECOGNITION_PROBLEMS[event.error] ?? this.problem; });
    recognition.onend = mine(() => this.finish());
    try {
      recognition.start();
    } catch {
      this.finish('Speech recognition could not be started. You can type instead.');
    }
  }

  heard(event) {
    if (this.input.value !== this.written) this.boxChanged();
    this.words = Array.from(event.results, (r) => r[0].transcript).join(' ').split(/\s+/).filter(Boolean);
    const count = this.words.length;
    if (count > this.cleared && count !== this.steps.at(-1)?.words) this.steps.push({ at: performance.now(), words: count });
    const text = joinText(this.before, this.words.slice(this.inBox).join(' '));
    this.write(text.slice(0, MAX_LETTERS));
    if (text.length > MAX_LETTERS) {
      this.problem = `The message is full (${MAX_LETTERS} letters), so the last words were left out.`;
      this.stop();
    }
  }

  write(text) {
    if (text === this.input.value) return;
    this.written = text;
    this.input.value = text;
    this.input.dispatchEvent(new Event('input', { bubbles: true })); // lets the box grow
  }

  // Someone typed. What they wrote stays, and words recognised from now on are added to it.
  boxChanged() {
    const { value } = this.input;
    if (!value.trim()) this.result = null;
    if (!this.recording || value === this.written) return;
    this.before = this.written = value;
    this.inBox = this.words.length;
    if (!value.trim()) { // starting over: the words so far are gone, so their measurements go too
      this.cleared = this.words.length;
      this.steps = [];
      this.microphone?.startOver();
    }
  }

  // Ends the recording. The last words may still arrive for a moment.
  stop() {
    if (this.state !== 'starting' && this.state !== 'listening') return;
    this.microphone?.close();
    if (!this.recognition) return this.finish('The microphone is off.');
    this.show('stopping', 'Finishing…');
    this.recognition.stop();
    const { run } = this;
    setTimeout(() => { if (this.run === run) this.finish(); }, LAST_WORDS_MS);
  }

  finish(message = this.problem) {
    const spoken = this.words.slice(this.cleared).join(' ');
    if (spoken) this.result = { spoken, numbers: { ...this.microphone?.result(), speaking_rate_wpm: speakingRate(this.steps) } };
    this.reset();
    this.show('idle', message || (spoken
      ? 'The microphone is off. Read your message, then press Send when you are ready.'
      : 'No words were recognised, so nothing was added.'));
  }

  // Releases the microphone and forgets this recording, but not its finished result.
  reset() {
    this.run = null;
    this.microphone?.close();
    this.recognition?.abort();
    Object.assign(this, {
      microphone: null, recognition: null, problem: null,
      words: [],      // every word recognised in this recording
      inBox: 0,       // how many of them are already part of this.before
      cleared: 0,     // how many of them the person has deleted by emptying the box
      steps: [],      // when the words came, for the speaking rate
      before: '',     // the text the new words are added to
      written: '',    // what this class last put into the box
    });
  }

  // The voice measurements that belong to a message that is being sent, or null. Afterwards they are forgotten.
  takeResult(message) {
    if (this.recording) this.finish('The microphone is off.');
    const { result } = this;
    this.result = null;
    if (!result || !belongsTo(result.spoken, message)) return null;
    const { spoken, numbers } = result;
    if (Object.values(numbers).every((n) => n === null || n === undefined)) return null;
    // Words the person corrected or deleted before sending are theirs to keep.
    return { ...numbers, transcript: message.includes(spoken) ? spoken : null };
  }
}
