// The voice check-in: records a short piece of speech or reads an audio file, and shows what was measured.
// The sound never leaves this device and is not kept.
import { $ } from './ui.js';
import { putInChat } from './chat.js';
import { chatSentence, describeNumbers, formatDuration, impression, MAX_SECONDS } from './voice-analysis.js';
import { Microphone, microphoneProblem, whenLeaving } from './voice.js';

const FILE_RATE = 16000;             // enough for a voice, and much less memory than the original
const MAX_FILE_BYTES = 200 * 1024 * 1024;
const TOO_LONG = 'This recording is longer than 10 minutes. Please choose a shorter one.';
const TOO_SHORT_OR_QUIET = 'No voice could be measured. It may have been too short or too quiet, or there was too much noise.';

// A file that cannot be used, with a message people can read.
class FileProblem extends Error {}

// Reads only the length from the start of the file, so that a very long one is refused before it fills the memory.
// Resolves to null when the browser cannot tell.
function lengthOf(file) {
  return new Promise((resolve) => {
    const audio = new Audio();
    const url = URL.createObjectURL(file);
    const done = (seconds) => {
      clearTimeout(timer);
      URL.revokeObjectURL(url);
      resolve(Number.isFinite(seconds) ? seconds : null);
    };
    const timer = setTimeout(done, 3000);
    audio.preload = 'metadata';
    audio.onloadedmetadata = () => done(audio.duration);
    audio.onerror = () => done();
    audio.src = url;
  });
}

async function decode(file) {
  if (file.size > MAX_FILE_BYTES) throw new FileProblem('This file is larger than 200 MB. Please choose a smaller one.');
  if (await lengthOf(file) > MAX_SECONDS) throw new FileProblem(TOO_LONG);
  let audio;
  try {
    const context = new (window.OfflineAudioContext || window.webkitOfflineAudioContext)(1, 1, FILE_RATE);
    audio = await context.decodeAudioData(await file.arrayBuffer());
  } catch {
    throw new FileProblem('This file could not be read as audio. It may be damaged, or your browser may not support this type.');
  }
  if (audio.duration > MAX_SECONDS) throw new FileProblem(TOO_LONG);
  return audio;
}

export function initVoiceCheckin() {
  const toggle = $('vcToggle');
  const startLabel = toggle.textContent.trim() || 'Start recording';
  let microphone = null; // set while recording, or while waiting for the browser's permission question
  let worker = null;     // set while a file is being measured
  let job = 0;           // counts up with every new recording or file, so that late answers to older ones are ignored
  let result = null;

  const say = (status, message = '') => {
    $('vcStatus').textContent = status;
    $('vcMessage').textContent = message;
  };

  function showResult(newResult) {
    result = newResult;
    const numbers = result ? describeNumbers(result) : {};
    $('vcPitch').textContent = numbers.pitch ?? '–';
    $('vcVariation').textContent = numbers.variation ?? '–';
    $('vcPauses').textContent = numbers.pauses ?? '–';
    $('vcLoudness').textContent = numbers.loudness ?? '–';
    $('vcDuration').textContent = numbers.duration ?? '–';
    $('vcImpression').textContent = result ? impression(result) : 'Not known yet';
    $('vcToChat').disabled = !chatSentence(result);
  }

  function showResultOf(newResult) {
    showResult(newResult);
    say('Finished', chatSentence(newResult) ? '' : TOO_SHORT_OR_QUIET);
  }

  // Leaves everything ready for a new recording or file.
  function startJob() {
    job += 1;
    microphone?.close();
    microphone = null;
    worker?.terminate();
    worker = null;
    showResult(null);
    showLevel(null);
    levels.length = 0;
    draw();
    showRecording(false);
    return job;
  }

  function showRecording(on) {
    toggle.textContent = on ? 'Stop' : startLabel;
  }

  // ---------- The level while recording ----------

  const canvas = $('vcCanvas');
  const levels = [];

  // Loudness is felt in steps of decibels. -60 dB is about silence, 0 dB the loudest a microphone can record.
  const toShare = (level) => (level > 0 ? Math.min(1, Math.max(0, (20 * Math.log10(level) + 60) / 60)) : 0);

  function showLevel(share) {
    if (share === null) $('vcLevel').removeAttribute('value'); // an empty bar would look like a measured 0
    else $('vcLevel').value = share;
  }

  function draw() {
    const pen = canvas.getContext('2d');
    if (!pen) return;
    const { width, height } = canvas;
    pen.clearRect(0, 0, width, height);
    pen.fillStyle = getComputedStyle(canvas).color;
    levels.forEach((share, i) => {
      const tall = Math.max(2, share * height);
      pen.fillRect(i * 4, (height - tall) / 2, 3, tall);
    });
  }

  function onFrame(frame, seconds) {
    const share = toShare(frame.level);
    showLevel(share);
    if (!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
      levels.push(share);
      if (levels.length > canvas.width / 4) levels.shift();
      draw();
    }
    if (seconds >= MAX_SECONDS) {
      stopRecording();
      $('vcMessage').textContent = 'The recording stopped after 10 minutes, which is the longest it can be.';
    }
  }

  // ---------- Recording ----------

  async function startRecording() {
    const mine = startJob();
    microphone = new Microphone({ onFrame, onLost: stopRecording });
    showRecording(true);
    say('Waiting for the microphone…');
    try {
      if (await microphone.open() && job === mine) say('Recording', 'Speak normally for 10 seconds or more, then press Stop.');
    } catch (error) {
      if (job !== mine) return;
      microphone = null;
      showRecording(false);
      say('Not recording', microphoneProblem(error));
    }
  }

  function stopRecording() {
    if (!microphone) return;
    const wasListening = microphone.seconds() > 0;
    microphone.close();
    const measured = microphone.result();
    microphone = null;
    showRecording(false);
    showLevel(null);
    if (wasListening) showResultOf(measured);
    else say('Not recording', 'The recording was stopped before it began.');
  }

  // ---------- Files ----------

  function measureFile(audio, mine) {
    worker = new Worker(new URL('./voice-worker.js', import.meta.url), { type: 'module' });
    worker.onmessage = ({ data }) => {
      if (job !== mine) return;
      if (!data.result) return say(`Measuring… ${Math.round(data.progress * 100)}%`);
      worker.terminate();
      worker = null;
      showResultOf(data.result);
    };
    worker.onerror = () => {
      if (job !== mine) return;
      startJob();
      say('Not measured', 'Something went wrong while measuring this file. Please try again.');
    };
    const channels = Array.from({ length: audio.numberOfChannels }, (_, i) => audio.getChannelData(i).slice());
    worker.postMessage({ channels, sampleRate: audio.sampleRate }, channels.map((c) => c.buffer));
  }

  async function readFile(file) {
    const mine = startJob();
    say('Reading the file…');
    try {
      const audio = await decode(file);
      if (job !== mine) return;
      say('Measuring… 0%', `The recording is ${formatDuration(audio.duration)} long.`);
      measureFile(audio, mine);
    } catch (error) {
      if (job !== mine) return;
      if (!(error instanceof FileProblem)) console.error(error);
      say('Not measured', error instanceof FileProblem ? error.message : 'Something went wrong with this file. Please try again.');
    }
  }

  // ---------- Buttons ----------

  toggle.addEventListener('click', () => (microphone ? stopRecording() : startRecording()));
  $('vcUpload').addEventListener('click', () => $('vcFile').click());
  $('vcFile').addEventListener('change', (event) => {
    const [file] = event.target.files;
    if (file) readFile(file);
    event.target.value = ''; // otherwise choosing the same file again would do nothing
  });
  $('vcToChat').addEventListener('click', () => {
    const sentence = chatSentence(result);
    if (sentence) putInChat(sentence);
  });
  whenLeaving('voiceView', stopRecording);

  function clear() {
    startJob();
    say('Ready');
  }
  window.addEventListener('mindcare:erased', clear);
  clear();
}
