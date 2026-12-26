// The side panel: what the app guessed from the latest real answer, in plain words. It only ever shows what the server sent.
// Unknown stays "Not known yet", and nothing on this page except a new answer or a new questionnaire changes it.
import { api as realApi } from './api.js';
import { helplineById } from './crisis.js';
import { $, el, formatDate, helplineItem, openModal, setHidden } from './ui.js';

const UNKNOWN = 'Not known yet';

// Everyday words, because the app cannot tell whether someone has a condition.
const CONDITIONS = {
  Normal: 'steady',
  Depression: 'low mood',
  Anxiety: 'worry or anxiety',
  Stress: 'stress',
  Bipolar: 'mood swings',
  'Personality Disorder': 'strong emotions',
};
export const plainCondition = (condition) => CONDITIONS[condition] ?? 'not clear yet';

const SOURCES = {
  bert: 'A rough guess by a computer model that was trained on example texts.',
  keyword_rules: 'A rough guess by a computer model that only looks for certain words in your message.',
  mood_checkin: 'A rough guess by a computer model, based on the mood you chose.',
  crisis_rules: 'A rough guess by a computer model, based on the safety check.',
};
export const plainSource = (source) => SOURCES[source] ?? 'A rough guess by a computer model.';

const SEVERITIES = { NONE: 'No sign of strain', MILD: 'A little', MODERATE: 'Quite strong', SEVERE: 'Very strong', CRITICAL: 'Very strong' };

// "No sign of strain" would be a claim. When nothing in the message could be read, it is simply not known.
export function plainSeverity(analysis) {
  const nothingRead = analysis.severity === 'NONE' && analysis.condition === 'Unclear' && !analysis.symptoms?.length
    && (analysis.sentiment_score ?? null) === null;
  return nothingRead ? UNKNOWN : SEVERITIES[analysis.severity] ?? UNKNOWN;
}

const UNCERTAINTY = { LOW: 'Not very unsure', MODERATE: 'Fairly unsure', HIGH: 'Very unsure' };
export const plainUncertainty = (level) => UNCERTAINTY[level] ?? UNKNOWN; // the server decides which level a number belongs to

const INPUTS = { text: 'your words', voice: 'the sound of your voice', mood: 'the mood you chose' };
export const plainInputs = (names) => (names ?? []).map((name) => INPUTS[name] ?? name).join(', ') || 'nothing could be used';

export const percent = (share) => (typeof share === 'number' ? `${Math.round(share * 100)}%` : UNKNOWN);
const outOfHundred = (share) => (typeof share === 'number' ? `${Math.round(share * 100)} out of 100` : UNKNOWN);

export function plainDisagreement(value) {
  if (typeof value !== 'number') return 'Nothing to compare: only one kind of input';
  return `${value < 0.25 ? 'They point the same way' : value < 0.5 ? 'They differ a little' : 'They point different ways'} (${outOfHundred(value)})`;
}

const VOICE_NUMBERS = [
  ['pitch_mean_hz', 'Average pitch', (n) => `${Math.round(n)} Hz`],
  ['pitch_variability', 'How much the pitch moves', (n) => `${Math.round(n)} Hz`],
  ['speaking_rate_wpm', 'Speaking speed', (n) => `${Math.round(n)} words a minute`],
  ['energy_rms', 'Loudness, from 0 to 1', (n) => n.toFixed(2)],
  ['pause_ratio', 'Share of silence', percent],
  ['duration_seconds', 'Length', (n) => `${Math.round(n)} seconds`],
];

// Only the numbers that were really measured: [["Average pitch", "180 Hz"], ...]
export function voiceFacts(voice) {
  return VOICE_NUMBERS.filter(([key]) => typeof voice?.metrics?.[key] === 'number').map(([key, name, show]) => [name, show(voice.metrics[key])]);
}

const HINTS = {
  1: 'The app asks a few questions first, to understand what is going on.',
  2: 'The app asks a little more before it suggests anything.',
  3: 'From here on the app can suggest exercises and ideas. You decide what helps.',
};
const START_HINT = 'This follows your chat as it goes on.';

function capital(text) {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function put(id, text) {
  $(id).textContent = text ?? '';
}

function putNote(id, text) {
  put(id, text);
  setHidden($(id), !text);
}

function putTags(id, names) {
  $(id).replaceChildren(...(names?.length ? names.map((name) => el('span', { class: 'tag' }, name.replaceAll('_', ' '))) : ['None noticed']));
}

function drawStage(number, label, hint) {
  let known = false;
  for (const step of $('stageSteps').querySelectorAll('[data-stage]')) {
    const isIt = Number(step.dataset.stage) === number;
    known ||= isIt;
    if (isIt) step.setAttribute('aria-current', 'step');
    else step.removeAttribute('aria-current');
  }
  putNote('stageLabel', known ? null : label); // the highlighted step already says it
  put('stageHint', hint);
}

function drawSignals(analysis, emptyText) {
  setHidden($('signalsBody'), !analysis);
  setHidden($('signalsEmpty'), Boolean(analysis));
  put('signalsEmpty', emptyText);
  if (!analysis) return;
  put('signalCondition', capital(plainCondition(analysis.condition)));
  put('signalSource', plainSource(analysis.condition_source));
  const confidence = analysis.calibrated_confidence ?? analysis.confidence;
  setHidden($('signalConfidenceRow'), typeof confidence !== 'number');
  if (typeof confidence === 'number') {
    $('signalConfidenceBar').value = confidence;
    put('signalConfidence', percent(confidence));
  }
  put('signalSeverity', plainSeverity(analysis));
  putTags('signalSymptoms', analysis.symptoms);
  putTags('signalWarnings', analysis.warning_signs);
  putNote('signalObservation', analysis.observation);
  putNote('signalAdvice', analysis.advice);
}

function drawState(state) {
  let known = false;
  for (const item of $('stateCard').querySelectorAll('[data-state]')) {
    const isIt = item.dataset.state === state;
    known ||= isIt;
    if (isIt) item.setAttribute('aria-current', 'true');
    else item.removeAttribute('aria-current');
  }
  setHidden($('stateUnknown'), known);
}

function comparison(response) {
  const { comparison: columns, explanation } = response.multimodal_fusion;
  const { text_only: words, voice_only: voice, combined } = columns ?? {};
  const mood = response.multimodal_fusion.inputs_used?.includes('mood');
  const rows = [
    ['Your words alone', words?.condition ? capital(plainCondition(words.condition)) : UNKNOWN, outOfHundred(words?.distress)],
    ['Your voice alone', voice ? capital(voice.description) : 'Not measured', voice ? outOfHundred(voice.distress) : '–'],
    ['The mood you chose', mood ? 'Used' : 'Not given', '–'],
    ['All together', capital(plainCondition(combined?.condition)), outOfHundred(combined?.distress)],
  ];
  const measured = voiceFacts(response.voice_analysis);
  return el('div', { class: 'stack' },
    el('div', { class: 'table-wrap' }, el('table', { class: 'table' },
      el('thead', {}, el('tr', {}, ['', 'Topic, or how it sounded', 'Signs of distress'].map((name) => el('th', { scope: 'col' }, name)))),
      el('tbody', {}, rows.map(([name, ...cells]) => el('tr', {}, el('th', { scope: 'row' }, name), cells.map((cell) => el('td', {}, cell))))))),
    explanation ? el('p', {}, explanation) : null,
    measured.length ? el('div', {}, el('p', { class: 'reply-title' }, 'What was measured in your voice'),
      el('ul', {}, measured.map(([name, value]) => el('li', {}, `${name}: ${value}`)))) : null);
}

function drawCombination(response, emptyText) {
  const fusion = response?.multimodal_fusion;
  setHidden($('combineBody'), !fusion);
  setHidden($('combineEmpty'), Boolean(fusion));
  put('combineEmpty', emptyText);
  $('comparisonBody').replaceChildren(fusion ? comparison(response) : el('p', { class: 'empty' }, emptyText));
  if (!fusion) return;
  put('combineInputs', capital(plainInputs(fusion.inputs_used)));
  put('combineDistress', outOfHundred(fusion.distress));
  put('combineDisagreement', plainDisagreement(fusion.disagreement));
  put('combineUncertainty', plainUncertainty(fusion.uncertainty_level));
  put('combineWeights', capital(Object.entries(fusion.weights ?? {}).map(([name, share]) => `${INPUTS[name] ?? name} ${percent(share)}`).join(', ')) || UNKNOWN);
}

const NOTHING = 'Nothing yet. This fills in after your next message.';

// Draws one answer from the server. Also used for the last answer of a chat that was loaded again.
export function showReply(response) {
  const number = response.stage_number;
  const alarm = response.alert || response.crisis_flag;
  if (alarm || number === 0) { // 0: the messages right after an alert, when the app asks whether the person is safe
    const text = 'Your safety comes first right now, so nothing else is being guessed.';
    drawStage(null, alarm ? 'Safety first' : response.stage_label,
      alarm ? 'Please look at the helplines. The chat goes on when you are ready.' : 'The app first asks how you are after the last alert.');
    drawSignals(null, text);
    drawState(null);
    drawCombination(null, text);
    return;
  }
  drawStage(number, response.stage_label, HINTS[number]);
  drawSignals(response.analysis, NOTHING);
  drawState(response.analysis?.polyvagal_state);
  drawCombination(response, NOTHING);
}

function reset() {
  drawStage(null, '', START_HINT);
  drawSignals(null, NOTHING);
  drawState(null);
  drawCombination(null, NOTHING);
}

// ---------- Questionnaires ----------

function drawQuestionnaire(name, result) {
  put(`${name}Result`, result
    ? `${result.total_score} out of ${result.max_score}: ${result.severity_label}. Answered on ${formatDate(result.taken_at)}.` : 'Not answered yet');
  setHidden($(`${name}Meter`), !result);
  if (!result) return;
  $(`${name}Meter`).max = result.max_score;
  $(`${name}Meter`).value = result.total_score;
}

export function initInsights({ api = realApi } = {}) {
  let request = 0;

  async function loadQuestionnaires() {
    const mine = ++request;
    if (!api.signedIn()) {
      for (const name of ['phq9', 'gad7']) drawQuestionnaire(name, null);
      return;
    }
    const latest = await api.latestQuestionnaires().catch(() => null);
    if (mine !== request) return; // something newer has been shown
    for (const name of ['phq9', 'gad7']) {
      if (latest) drawQuestionnaire(name, latest[name]);
      else {
        drawQuestionnaire(name, null);
        put(`${name}Result`, 'Not known: your last result could not be loaded.');
      }
    }
  }

  $('emergencyList').replaceChildren(...['emergency', 'telemanas', 'vandrevala'].map((id) => helplineItem(helplineById(id))));
  $('openComparison').addEventListener('click', () => openModal('comparisonModal'));

  window.addEventListener('mindcare:reply', (event) => showReply(event.detail.response));
  window.addEventListener('mindcare:questionnaire', (event) => {
    const { result } = event.detail;
    request += 1;
    drawQuestionnaire(result.questionnaire === 'PHQ-9' ? 'phq9' : 'gad7', result);
  });
  window.addEventListener('mindcare:session', (event) => {
    if (event.detail?.reason !== 'restored') reset();
    loadQuestionnaires();
  });
  window.addEventListener('mindcare:online', loadQuestionnaires);
  for (const name of ['mindcare:signed-out', 'mindcare:erased']) {
    window.addEventListener(name, () => {
      reset();
      loadQuestionnaires();
    });
  }

  reset();
  for (const name of ['phq9', 'gad7']) drawQuestionnaire(name, null);
  loadQuestionnaires();
}
