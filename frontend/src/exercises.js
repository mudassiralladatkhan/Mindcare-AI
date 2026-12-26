// The exercise library, the exercise dialog and the breathing dialog.
import { api } from './api.js';
import { checkBeforeSending, showAlert } from './alerts.js';
import { buildAlert } from './crisis.js';
import { localDate, store } from './store.js';
import { $, closeModal, el, formatText, openModal, setHidden } from './ui.js';
import localLibrary from './wellness-library.json' with { type: 'json' };

const KINDS = { BREATHWORK: 'Breathing', SOMATIC: 'Body and senses', JOURNALING: 'Writing' };
const NEEDS = {
  ACUTE_PANIC: 'moments of panic',
  RACING_THOUGHTS_SLEEP: 'racing thoughts and sleep',
  WORK_STRESS: 'study or work stress',
  LOW_ENERGY: 'low energy',
  QUICK_RESET: 'a quick reset',
};
const DAY_MS = 24 * 60 * 60 * 1000;

// ---------- Calculations, which need no page ----------

const count = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

// Exercises that fit the tab and contain every word of the search.
export function filterExercises(exercises, category, search) {
  const words = search.toLowerCase().split(/\s+/).filter(Boolean);
  return exercises.filter((e) => {
    const text = [e.title, e.description, KINDS[e.category], NEEDS[e.target_need]].join(' ').toLowerCase();
    return (category === 'ALL' || e.category === category) && words.every((word) => text.includes(word));
  });
}

// The suggestion when the server cannot be reached. It uses the server's order of importance, without past ratings.
export function suggestLocally(exercises, need, minutes, kind) {
  const short = exercises.filter((e) => e.duration_mins <= minutes);
  const misses = (e) => (e.target_need !== need) * 4 + (e.target_need !== 'QUICK_RESET') * 2 + Boolean(kind && e.category !== kind);
  const exercise = [...(short.length ? short : exercises)].sort((a, b) => misses(a) - misses(b) || a.duration_mins - b.duration_mins)[0];
  const reason = exercise.target_need === need
    ? `This one is meant for ${NEEDS[need]}.`
    : `We did not find a good match for ${NEEDS[need]}, so here is one for ${NEEDS[exercise.target_need]} instead.`;
  return { recommended_activity: exercise, reason: `${reason} It takes about ${count(exercise.duration_mins, 'minute')}.` };
}

// Days in a row, up to today or yesterday. dates: ["2026-12-24", ...] in any order.
export function daysInARow(dates, today) {
  const dayNumber = (date) => Math.round(Date.parse(`${date}T00:00:00Z`) / DAY_MS);
  const days = new Set(dates.map(dayNumber));
  let day = dayNumber(today);
  if (!days.has(day)) day -= 1;
  let row = 0;
  while (days.has(day - row)) row += 1;
  return row;
}

// Where a breathing exercise is after this many seconds, or null when it is over.
export function breathPosition({ phases, cycles }, seconds) {
  const round = phases.reduce((sum, p) => sum + p.seconds, 0);
  const cycle = Math.floor(seconds / round);
  if (cycle >= cycles) return null;
  let left = seconds - cycle * round;
  const index = phases.findIndex((p) => {
    if (left < p.seconds) return true;
    left -= p.seconds;
    return false;
  });
  return { cycle: cycle + 1, index, phase: phases[index], secondsLeft: phases[index].seconds - left };
}

// Reports the position once a second. It reads the clock instead of counting ticks, so a late timer never adds up.
export class BreathTimer {
  constructor(breathing, { onSecond, onFinished }) {
    Object.assign(this, { breathing, onSecond, onFinished, timer: null });
  }

  get running() {
    return this.timer !== null;
  }

  start() {
    this.stop();
    this.startedAt = performance.now();
    this.tick();
  }

  stop() {
    clearTimeout(this.timer);
    this.timer = null;
  }

  tick() {
    const passed = performance.now() - this.startedAt;
    const second = Math.floor((passed + 20) / 1000); // browsers may fire a timer a moment too early
    const position = breathPosition(this.breathing, second);
    if (!position) {
      this.stop();
      this.onFinished();
      return;
    }
    this.timer = setTimeout(() => this.tick(), (second + 1) * 1000 - passed);
    this.onSecond(position);
  }
}

// ---------- The breathing circle, used in both dialogs ----------

const NOTES = { inhale: 330, hold: 294, exhale: 220, rest: 247 }; // Hz

class SoftTone {
  play(action) {
    const Context = window.AudioContext || window.webkitAudioContext;
    if (!Context) return;
    this.context ??= new Context();
    const now = this.context.currentTime;
    const note = this.context.createOscillator();
    const volume = this.context.createGain();
    note.frequency.value = NOTES[action] ?? NOTES.rest;
    volume.gain.setValueAtTime(0, now);
    volume.gain.linearRampToValueAtTime(0.08, now + 0.1);
    volume.gain.linearRampToValueAtTime(0, now + 0.8);
    note.connect(volume).connect(this.context.destination);
    note.start(now);
    note.stop(now + 0.9);
  }

  close() {
    this.context?.close().catch(() => {});
    this.context = null;
  }
}

class BreathingGuide {
  constructor(parts, breathing, onFinished) {
    Object.assign(this, parts, { breathing, tone: new SoftTone() });
    this.timer = new BreathTimer(breathing, {
      onSecond: (position) => this.show(position),
      onFinished: () => {
        this.rest('Finished. Breathe normally.', `You did all ${breathing.cycles} rounds.`);
        rememberToday();
        onFinished();
      },
    });
    this.startButton.addEventListener('click', () => { if (!this.timer.running) this.timer.start(); });
    this.stopButton.addEventListener('click', () => { if (this.timer.running) this.stop('Stopped. You can start again whenever you like.'); });
    this.stop();
  }

  show({ cycle, index, phase, secondsLeft }) {
    this.count.textContent = secondsLeft;
    this.rounds.textContent = `Round ${cycle} of ${this.breathing.cycles}`;
    if (secondsLeft < phase.seconds && index === this.index) return;
    this.index = index;
    this.label.textContent = phase.label; // read aloud, because the label is a live region
    this.orb.className = `orb is-${phase.action}`;
    this.orb.style.setProperty('--phase', `${phase.seconds}s`);
    if (this.sound.checked) this.tone.play(phase.action);
  }

  rest(label, rounds) {
    this.index = null;
    this.orb.className = 'orb';
    this.label.textContent = label;
    this.count.textContent = '';
    this.rounds.textContent = rounds;
    this.tone.close();
  }

  stop(label = 'Ready when you are') {
    this.timer.stop();
    this.rest(label, count(this.breathing.cycles, 'round'));
  }
}

function rememberToday() {
  const days = store.get('breathDays', []);
  const today = localDate();
  if (!days.includes(today)) store.set('breathDays', [...days, today]);
}

function streakText() {
  const days = daysInARow(store.get('breathDays', []), localDate());
  return days > 1 ? ` You have done a breathing exercise ${days} days in a row.` : '';
}

// ---------- The breathing dialog ----------

let exercises = localLibrary.exercises;
let quickGuide = null;
let afterQuickGuide = null;

export function openBreathing() {
  if (!quickGuide) {
    const exercise = localLibrary.exercises.find((e) => e.breathing && e.target_need === 'ACUTE_PANIC');
    const helped = el('button', { class: 'btn btn-secondary', type: 'button', on: { click: () => {
      closeModal('breathingModal');
      openExercise(exercise);
      offerFeedback();
    } } }, 'Say if this helped');
    const praise = el('p', { role: 'status' });
    afterQuickGuide = el('div', { class: 'stack' }, praise, helped);
    $('breathingStop').parentElement.after(afterQuickGuide);
    quickGuide = new BreathingGuide({
      orb: $('breathingOrb'), label: $('breathingLabel'), count: $('breathingCount'), rounds: $('breathingCycles'),
      startButton: $('breathingStart'), stopButton: $('breathingStop'), sound: $('breathingSound'),
    }, exercise.breathing, () => {
      setHidden(afterQuickGuide, false);
      praise.textContent = `Well done.${streakText()}`;
    });
    $('breathingStart').addEventListener('click', () => setHidden(afterQuickGuide, true));
    $('breathingSound').checked = false;
  }
  setHidden(afterQuickGuide, true);
  quickGuide.stop();
  openModal('breathingModal', { onClose: () => quickGuide.stop() });
}

// ---------- The exercise dialog ----------

let current = null;        // the exercise in the dialog
let currentGuide = null;   // its breathing circle, if it has one
const drafts = new Map();  // text that was not saved yet, by exercise id, until the page is closed

const inLibrary = (exercise) => exercises.some((e) => e.id === exercise.id);

// Accepts an id from the library, a library exercise, or an exercise from a chat reply (with its own steps).
export function openExercise(exerciseOrId) {
  const id = exerciseOrId?.id ?? exerciseOrId;
  const exercise = exercises.find((e) => e.id === id) ?? localLibrary.exercises.find((e) => e.id === id) ?? exerciseOrId;
  if (!exercise?.steps) return;
  leaveExercise();
  current = exercise;

  $('exerciseTitle').textContent = exercise.title;
  $('exerciseMeta').textContent = exercise.category
    ? `${KINDS[exercise.category]}. About ${count(exercise.duration_mins, 'minute')}. For ${NEEDS[exercise.target_need]}.`
    : exercise.framework ?? '';
  $('exerciseCaution').textContent = exercise.caution ?? '';
  setHidden($('exerciseCaution'), !exercise.caution);

  const writes = exercise.category === 'JOURNALING' || exercise.reflection_prompt;
  $('exerciseBody').replaceChildren(
    ...(exercise.description ? [el('p', {}, exercise.description)] : []),
    ...(exercise.breathing ? [breathingPart(exercise.breathing)] : []),
    exercise.category === 'SOMATIC' ? checklist(exercise.steps) : el('ol', { class: 'exercise-steps' }, ...exercise.steps.map((s) => el('li', {}, s))),
    ...(writes ? [writingPart(exercise)] : []),
    ...(exercise.rationale ? [el('p', { class: 'muted small' }, exercise.rationale)] : []),
  );

  $('exerciseFeedback').reset(); // no rating is chosen in advance, and none is left over from another exercise
  $('exerciseFeedbackMessage').textContent = '';
  $('exerciseSend').disabled = false;
  setHidden($('exerciseFeedback'), true);
  openModal('exerciseModal', { onClose: leaveExercise });
}

function leaveExercise() {
  currentGuide?.stop();
  currentGuide = null;
  current = null;
}

// Only after a finished exercise, and only for the ones the server knows.
function offerFeedback() {
  if (!current || !inLibrary(current)) return;
  setHidden($('exerciseFeedback'), false);
}

function breathingPart(breathing) {
  const parts = {
    orb: el('div', { class: 'orb', 'aria-hidden': 'true' }),
    label: el('p', { 'aria-live': 'assertive' }),
    count: el('p', { class: 'kpi', 'aria-hidden': 'true' }),
    rounds: el('p', { class: 'muted' }),
    startButton: el('button', { class: 'btn btn-primary', type: 'button' }, 'Start'),
    stopButton: el('button', { class: 'btn btn-secondary', type: 'button' }, 'Stop'),
    sound: el('input', { type: 'checkbox' }),
  };
  const praise = el('p', { role: 'status' });
  currentGuide = new BreathingGuide(parts, breathing, () => {
    praise.textContent = `Well done.${streakText()}`;
    offerFeedback();
  });
  parts.startButton.addEventListener('click', () => { praise.textContent = ''; });
  return el('div', { class: 'stack' },
    el('div', { class: 'orb-stage' }, parts.orb, el('div', { class: 'orb-words' }, parts.label, parts.count)),
    parts.rounds,
    el('div', { class: 'row' }, parts.startButton, parts.stopButton),
    el('label', {}, parts.sound, ' Play a soft sound for each step'),
    praise);
}

function checklist(steps) {
  const progress = el('p', { class: 'muted small', role: 'status' });
  const boxes = steps.map(() => el('input', { type: 'checkbox' }));
  const update = () => { progress.textContent = `${boxes.filter((b) => b.checked).length} of ${count(steps.length, 'step')} ticked. You can leave out any step.`; };
  boxes.forEach((box) => box.addEventListener('change', update));
  update();
  const done = el('button', { class: 'btn btn-primary', type: 'button', on: { click: () => {
    progress.textContent = 'Well done. Take a moment before you go on.';
    offerFeedback();
  } } }, 'I have finished');
  return el('div', { class: 'stack' },
    el('ol', { class: 'exercise-steps' }, ...steps.map((step, i) => el('li', {}, el('label', {}, boxes[i], ` ${step}`)))),
    progress,
    el('div', {}, done));
}

const NO_CONSENT = 'This was not saved, because you have not agreed to MindCare storing what you write. You can agree on the Chat page or in Settings.';

// The careful extra text that comes with an answer, if there is one.
function careText(answer, found) {
  if (answer?.note) return answer.note;
  const alert = answer ? answer.alert : buildAlert(found);
  return alert?.level === 'CHECK_IN' ? alert.message : null;
}

function writingPart(exercise) {
  const box = el('textarea', { id: 'exerciseText', rows: '6', maxlength: '5000' });
  box.value = drafts.get(exercise.id) ?? '';
  box.addEventListener('input', () => drafts.set(exercise.id, box.value));
  const message = el('div', { role: 'status' });
  const save = el('button', { class: 'btn btn-primary', type: 'button' }, 'Save my notes');
  const say = (text, care) => message.replaceChildren(el('p', {}, text), ...(care ? [el('div', { class: 'note note-info' }, formatText(care))] : []));

  save.addEventListener('click', async () => {
    const text = box.value.trim();
    if (!text) return say('Write something first. A few words are enough.');
    const found = checkBeforeSending(text); // before anything is sent, so that help shows up without a server too
    if (store.get('consent') !== true) return say(`${NO_CONSENT} Your text is still in the box.`, careText(null, found));
    save.disabled = true;
    say('Saving…');
    try {
      const answer = await api.addJournal({ kind: 'exercise', title: exercise.title, text });
      if (answer.alert) showAlert(answer.alert); // does not repeat what the browser has just shown
      if (answer.saved === false) return say('This was not saved. Your text is still in the box.', careText(answer, found));
      if (box.value.trim() === text) { // unless they went on writing meanwhile
        box.value = '';
        drafts.delete(exercise.id);
      }
      say('Saved. You can read it again on the Dashboard page, under "My notes".', careText(answer, found));
      if (current === exercise) offerFeedback();
    } catch (error) {
      say(`This was not saved. ${error.message} Your text is still in the box, so you can try again later.`, careText(null, found));
    } finally {
      save.disabled = false;
    }
  });

  return el('div', { class: 'stack' },
    el('div', { class: 'field' }, el('label', { for: 'exerciseText' }, exercise.reflection_prompt ?? 'Write here'), box),
    el('p', { class: 'muted small' }, 'What you save is stored with your chats. You can read or delete it later.'),
    el('div', {}, save),
    message);
}

// ---------- Feedback ----------

const WHAT_A_RATING_DOES = {
  VERY_HELPFUL: 'When it suits what you ask for, we will suggest this exercise before others.',
  SOMEWHAT_HELPFUL: 'When it suits what you ask for, we will suggest this exercise before ones you have not rated.',
  NEUTRAL: 'This rating does not move the exercise up or down in our suggestions.',
  NOT_HELPFUL: 'From now on we will suggest it only when nothing else fits.',
};

async function sendFeedback(event) {
  event.preventDefault();
  const exercise = current;
  const say = (text, care) => {
    if (current === exercise) $('exerciseFeedbackMessage').replaceChildren(text, ...(care ? [formatText(care)] : []));
  };
  const rating = $('exerciseFeedback').querySelector('input[name="helpfulness"]:checked')?.value;
  if (!exercise) return;
  if (!rating) return say('Please choose one of the answers first.');
  const notes = $('exerciseNotes').value.trim();
  const found = notes ? checkBeforeSending(notes) : null;
  if (store.get('consent') !== true) return say(NO_CONSENT, found && careText(null, found));

  $('exerciseSend').disabled = true;
  say('Sending…');
  try {
    const answer = await api.feedback({ exercise_id: exercise.id, helpfulness: rating, feedback_notes: notes || null });
    if (answer.alert) showAlert(answer.alert);
    if (answer.saved === false) throw new Error(answer.note ?? '');
    say(`Thank you, your rating is saved. ${WHAT_A_RATING_DOES[rating]}`, careText(answer, found));
  } catch (error) {
    say(`Your rating was not saved. ${error.message}`, found && careText(null, found));
    if (current === exercise) $('exerciseSend').disabled = false;
  }
}

// ---------- The library page ----------

function tile(exercise) {
  return el('article', { class: 'card stack exercise-tile' },
    el('h3', { class: 'card-title' }, exercise.title),
    el('div', { class: 'row' },
      el('span', { class: 'tag' }, KINDS[exercise.category]),
      el('span', { class: 'tag' }, count(exercise.duration_mins, 'minute'))),
    el('p', {}, exercise.description),
    el('p', { class: 'muted small' }, `For ${NEEDS[exercise.target_need]}`),
    el('div', {}, el('button', {
      class: 'btn btn-secondary', type: 'button', 'aria-label': `Open: ${exercise.title}`, on: { click: () => openExercise(exercise) },
    }, 'Open')));
}

export function initExercises() {
  const tabs = [...$('libraryTabs').querySelectorAll('[data-category]')];
  const names = new Map(tabs.map((tab) => [tab, tab.textContent.trim()]));
  let category = 'ALL';

  function showLibrary() {
    const search = $('librarySearch').value;
    const shown = filterExercises(exercises, category, search);
    for (const tab of tabs) {
      tab.textContent = `${names.get(tab)} (${filterExercises(exercises, tab.dataset.category, search).length})`;
      tab.setAttribute('aria-pressed', String(tab.dataset.category === category));
    }
    $('libraryCount').textContent = `Showing ${shown.length} of ${count(exercises.length, 'exercise')}`;
    $('libraryGrid').replaceChildren(...(shown.length
      ? shown.map(tile)
      : [el('p', { class: 'empty' }, 'No exercise matches. Try another word, or choose "All".')]));
  }

  async function suggest() {
    const need = $('wellnessNeed').value;
    const minutes = Number($('wellnessTime').value);
    const kind = $('wellnessKind').value || null;
    $('wellnessFind').disabled = true;
    let answer;
    let offline = null;
    try {
      answer = await api.recommend({ expressed_need: need, preferred_time_mins: minutes, category_preference: kind });
    } catch {
      answer = suggestLocally(exercises, need, minutes, kind);
      offline = el('p', { class: 'muted small' }, 'The MindCare server did not answer, so this suggestion does not take your ratings into account.');
    }
    $('wellnessPick').replaceChildren(tile(answer.recommended_activity), el('p', { class: 'note note-info' }, answer.reason), ...(offline ? [offline] : []));
    $('wellnessFind').disabled = false;
  }

  for (const tab of tabs) tab.addEventListener('click', () => { category = tab.dataset.category; showLibrary(); });
  $('librarySearch').addEventListener('input', showLibrary);
  $('wellnessFind').addEventListener('click', suggest);
  $('openBreathing').addEventListener('click', openBreathing);
  $('exerciseFeedback').addEventListener('submit', sendFeedback);
  window.addEventListener('mindcare:erased', () => drafts.clear());

  showLibrary();
  api.library().then((library) => {
    if (!library?.exercises?.length) return;
    exercises = library.exercises;
    showLibrary();
  }).catch(() => {}); // the copy in the page is already shown
}
