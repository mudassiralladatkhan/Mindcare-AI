// Measures how a recording sounds: loudness, pauses and pitch. No page and no microphone needed, so it can be tested.
//
// Whatever cannot be measured is null. It is never replaced by a typical value.

export const MAX_SECONDS = 600;
export const FRAME_SECONDS = 0.06; // long enough for several waves of a very low voice
const STEP_SECONDS = 0.05;

const LOWEST_HZ = 60;
const HIGHEST_HZ = 400;
const PITCH_CONFIDENCE = 0.7;  // how closely the sound has to repeat itself (1 = exactly) to count as a tone
const AUDIBLE = 0.002;         // below this level a recording is only the hiss of the microphone
const MIN_VOICED_FRAMES = 8;   // about 0.4 seconds of voice

const mean = (numbers) => numbers.reduce((sum, n) => sum + n, 0) / numbers.length;
const round = (number, digits) => (number === null ? null : Number(number.toFixed(digits)));
const portion = (sorted, share) => sorted[Math.round((sorted.length - 1) * share)];

function loudness(samples) {
  let sum = 0;
  for (const s of samples) sum += s * s;
  return samples.length ? Math.sqrt(sum / samples.length) : 0;
}

// Keeps every n-th sample, as the average of its neighbours, down to 8-16 kHz. That is plenty for pitch and much faster.
// The average level is taken away too, because some microphones add a constant offset.
function shrink(samples, sampleRate) {
  const factor = Math.max(1, Math.floor(sampleRate / 8000));
  const out = new Float32Array(Math.floor(samples.length / factor));
  let total = 0;
  for (let i = 0; i < out.length; i++) {
    let sum = 0;
    for (let j = 0; j < factor; j++) sum += samples[i * factor + j];
    out[i] = sum / factor;
    total += out[i];
  }
  const offset = out.length ? total / out.length : 0;
  for (let i = 0; i < out.length; i++) out[i] -= offset;
  return { samples: out, sampleRate: sampleRate / factor };
}

// The pitch of one short piece of sound in Hz, or null when it has no clear tone between 60 and 400 Hz.
// It compares the sound with itself, moved by one step at a time. A tone matches again after exactly one wave.
export function findPitch(input, inputRate) {
  const { samples, sampleRate } = shrink(input, inputRate);
  const longest = Math.ceil(sampleRate / LOWEST_HZ) + 1;
  if (samples.length < longest * 2) return null;

  const last = samples.length - 1;
  let power = 0; // of the two overlapping parts together
  for (const s of samples) power += 2 * s * s;
  const match = [1];
  for (let lag = 1; lag <= longest; lag++) {
    power -= samples[lag - 1] ** 2 + samples[last - lag + 1] ** 2;
    let product = 0;
    for (let i = 0; i + lag <= last; i++) product += samples[i] * samples[i + lag];
    match.push(power > 0 ? (2 * product) / power : 0);
  }

  // Every sound matches itself when it is hardly moved at all, so only look after the match has once been negative.
  const peaks = [];
  for (let lag = match.findIndex((m) => m < 0); lag > 0 && lag < longest; lag++) {
    if (match[lag] >= PITCH_CONFIDENCE && match[lag] >= match[lag - 1] && match[lag] > match[lag + 1]) peaks.push(lag);
  }
  if (!peaks.length) return null;
  // Two waves match as well as one does, so take the first peak that is about as good as the best.
  const best = Math.max(...peaks.map((lag) => match[lag]));
  const lag = peaks.find((p) => match[p] >= best * 0.9);
  // The true peak usually lies between two steps.
  const [left, top, right] = [match[lag - 1], match[lag], match[lag + 1]];
  const pitch = sampleRate / (lag + (left - right) / (2 * (left - 2 * top + right)));
  return pitch >= LOWEST_HZ && pitch <= HIGHEST_HZ ? pitch : null;
}

export function measureFrame(samples, sampleRate) {
  const level = loudness(samples);
  return { level, pitch: level >= AUDIBLE ? findPitch(samples, sampleRate) : null };
}

// Puts the measurements of all frames together. The names are the ones the server uses.
export function summarise(frames, seconds) {
  const result = {
    pitch_mean_hz: null, pitch_variability: null, energy_rms: null, pause_ratio: null, duration_seconds: round(seconds, 1),
  };
  const levels = frames.map((f) => f.level).sort((a, b) => a - b);
  if (!levels.length || portion(levels, 0.95) < AUDIBLE) return result; // silence

  // What counts as quiet depends on the recording itself, because microphones and rooms differ a lot.
  const floor = portion(levels, 0.05);
  const loud = portion(levels, 0.95);
  const quietBelow = loud > floor * 4 ? floor + (loud - floor) * 0.07 : 0;
  const isQuiet = (f) => f.level < quietBelow;
  const sounding = frames.filter((f) => !isQuiet(f));
  result.energy_rms = round(Math.sqrt(mean(sounding.map((f) => f.level ** 2))), 3);

  const pitches = sounding.map((f) => f.pitch).filter((p) => p !== null).sort((a, b) => a - b);
  const middle = portion(pitches, 0.5);
  const voiced = pitches.filter((p) => p > middle * 0.6 && p < middle * 1.6); // leaves out single wrong readings
  if (voiced.length < MIN_VOICED_FRAMES) return result; // no voice was heard, so there are no pauses in speech either

  const average = mean(voiced);
  result.pitch_mean_hz = round(average, 1);
  result.pitch_variability = round(Math.sqrt(mean(voiced.map((p) => (p - average) ** 2))), 1);
  // The silence before the first and after the last sound is waiting, not pausing.
  const spoken = frames.slice(frames.indexOf(sounding[0]), frames.lastIndexOf(sounding.at(-1)) + 1);
  result.pause_ratio = round(spoken.filter(isQuiet).length / spoken.length, 2);
  return result;
}

// Measures a whole recording. channels: one Float32Array for each channel. onProgress gets a number from 0 to 1.
export function analyseRecording(channels, sampleRate, onProgress = () => {}) {
  const length = channels[0]?.length ?? 0;
  const size = Math.round(sampleRate * FRAME_SECONDS);
  const step = Math.round(sampleRate * STEP_SECONDS);
  const frames = [];
  const frame = new Float32Array(size);
  for (let start = 0; start + size <= length; start += step) {
    for (let i = 0; i < size; i++) {
      let sum = 0;
      for (const channel of channels) sum += channel[start + i];
      frame[i] = sum / channels.length;
    }
    frames.push(measureFrame(frame, sampleRate));
    if (frames.length % 200 === 0) onProgress(start / length);
  }
  onProgress(1);
  return summarise(frames, length / sampleRate);
}

// Words a minute, from the first to the last recognised word. steps: [{ at: milliseconds, words: words so far }].
// The time before the first step is unknown, so the words of that step cannot be counted either.
export function speakingRate(steps) {
  const first = steps[0];
  const last = steps.at(-1);
  if (!first) return null;
  const seconds = (last.at - first.at) / 1000;
  const words = last.words - first.words;
  if (seconds < 2 || words < 5) return null;
  return Math.round((words / seconds) * 60);
}

// A careful description. It only looks at how the voice moves, compared with its own height: a high or a low voice, or a
// loud or a quiet one, says nothing about how someone feels.
function howItSounded(result) {
  if (!result || result.pitch_mean_hz === null) return null;
  const movement = result.pitch_variability / result.pitch_mean_hz;
  if (movement <= 0.08 && result.pause_ratio >= 0.35) return 'quite flat, with long pauses';
  if (movement >= 0.2) return 'lively, going up and down a lot';
  return 'fairly steady';
}

export function impression(result) {
  const sound = howItSounded(result);
  return sound ? `Your voice sounded ${sound}. This is a rough guess.` : 'Too little could be measured to say how your voice sounded.';
}

// The sentence for the chat box, or null when there is nothing true to say.
export function chatSentence(result) {
  const sound = howItSounded(result);
  return sound ? `I did a voice check-in. The app's rough guess is that my voice sounded ${sound}.` : null;
}

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

export function formatDuration(seconds) {
  const whole = Math.max(0, Math.round(seconds));
  if (whole < 60) return plural(whole, 'second');
  const rest = whole % 60;
  return plural(Math.floor(whole / 60), 'minute') + (rest ? ` ${plural(rest, 'second')}` : '');
}

// The measurements as people read them.
export function describeNumbers(result) {
  const show = (value, text) => (value === null ? 'Not measured' : text(value));
  return {
    pitch: show(result.pitch_mean_hz, (v) => `About ${Math.round(v)} Hz`),
    variation: show(result.pitch_variability, (v) => `About ${Math.round(v)} Hz up and down`),
    pauses: show(result.pause_ratio, (v) => `About ${Math.round(v * 100)}% of the time`),
    loudness: show(result.energy_rms, (v) => `${Math.round(20 * Math.log10(v))} dB (0 dB is the loudest possible)`),
    duration: show(result.duration_seconds, formatDuration),
  };
}
