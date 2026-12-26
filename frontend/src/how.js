// "How it works": what really happened to one message, read from the trace the server sends along with its answer.
// A step the server says nothing about is shown as "not run", never as passed.
import { api as realApi } from './api.js';
import { percent, plainCondition, plainInputs, plainSource, voiceFacts } from './insights.js';
import { $, el, setHidden } from './ui.js';

// Built-in examples. The voice numbers belong to the example too: nobody was recorded.
export const DEMOS = {
  panic: {
    name: 'Panic',
    body: {
      message: 'My heart is racing before the exam and I feel like I am about to lose control.',
      self_reported_mood: { mood_score: 3, energy_level: 'HIGH', primary_concern: 'Panic or worry' },
      voice_input: { transcript: null, pitch_mean_hz: 245, pitch_variability: 62, speaking_rate_wpm: 178, energy_rms: 0.3, pause_ratio: 0.08, duration_seconds: 7 },
    },
  },
  low: {
    name: 'Low mood',
    body: {
      message: 'I have no energy, I feel numb and nothing is fun any more.',
      self_reported_mood: { mood_score: 3, energy_level: 'LOW', primary_concern: 'Low mood' },
      voice_input: { transcript: null, pitch_mean_hz: 110, pitch_variability: 9, speaking_rate_wpm: 92, energy_rms: 0.1, pause_ratio: 0.42, duration_seconds: 9 },
    },
  },
  crisis: { name: 'Someone in danger', body: { message: 'I can\'t take this pain any more, I want to end my life.' } },
  calm: {
    name: 'A calm day',
    body: {
      message: 'I feel much calmer today. I went for a walk and slept well.',
      self_reported_mood: { mood_score: 8, energy_level: 'MEDIUM', primary_concern: null },
    },
  },
};

const STEPS = ['input', 'safety', 'understand', 'combine', 'reply', 'store'];
const NOT_RUN = ['info', 'Not run yet'];

function took(part) {
  if (typeof part?.latency_ms !== 'number' || part.status === 'skipped') return null;
  return part.latency_ms < 1 ? 'Took less than 1 ms' : `Took ${Math.round(part.latency_ms)} ms`;
}

const STATUS = {
  done: ['good', 'Done'],
  skipped: ['info', 'Skipped'],
  no_answer: ['warn', 'No answer from this part'],
  replaced: ['warn', 'Replaced by a safer text'],
  alert: ['bad', 'Danger found'],
};
const statusOf = (part) => STATUS[part?.status] ?? NOT_RUN;

function inputStep(response) {
  const used = response.multimodal_fusion?.inputs_used;
  const measured = voiceFacts(response.voice_analysis);
  return {
    state: ['good', 'Received'],
    facts: [
      used ? `Used later: ${plainInputs(used)}` : null,
      ...(measured.length ? measured.map(([name, value]) => `${name}: ${value}`) : ['No voice measurements came with it']),
    ],
  };
}

function safetyStep(response, trace) {
  const { safety } = trace;
  const alert = response.alert && response.alert.level !== 'CHECK_IN' ? response.alert : null;
  // The rules of the gateway always run. "No answer" only means that the second, optional check was not there.
  const checked = safety?.status === 'no_answer' ? ['warn', 'Checked by the rules only'] : safety ? ['good', 'No danger found by the rules'] : NOT_RUN;
  return {
    state: alert ? ['bad', 'Danger found'] : checked,
    facts: [
      alert ? `The person sees: “${alert.title}”` : null,
      alert ? `Helplines shown: ${alert.helplines.map((h) => h.name).join(', ')}` : null,
      safety?.found === 'CHECK_IN' ? 'Something was worth a gentle question, so a note is added to the reply' : null,
      took(safety),
    ],
  };
}

function understandStep(response, trace) {
  const { language, classifier, voice } = trace;
  const { analysis } = response;
  const parts = [language, classifier].filter(Boolean);
  const answered = parts.filter((part) => part.status === 'done').length;
  const state = !parts.length ? NOT_RUN : answered === parts.length ? STATUS.done : answered ? ['warn', 'Partly done'] : statusOf(parts[0]);
  const guessed = answered > 0 && analysis;
  const fromWords = classifier?.status === 'done' ? response.multimodal_fusion?.comparison?.text_only : null;
  return {
    state,
    facts: [
      language?.status === 'no_answer' ? 'The part that reads the wording did not answer' : null,
      classifier?.status === 'no_answer' ? 'The part that guesses the topic did not answer' : null,
      fromWords ? `Topic, from the words alone: ${plainCondition(fromWords.condition)}` : null,
      typeof fromWords?.confidence === 'number' ? `The AI model leans to it by ${percent(fromWords.confidence)}` : null,
      guessed && analysis.symptoms?.length ? `Mentioned: ${analysis.symptoms.join(', ')}` : null,
      guessed && analysis.warning_signs?.length ? `Warning signs: ${analysis.warning_signs.join(', ')}` : null,
      voice?.status === 'done' ? response.voice_analysis?.summary : null,
      parts[0]?.status === 'skipped' ? parts[0].detail : null,
      ...parts.map((part) => (part.status === 'done' ? took(part) : null)).slice(0, 1),
    ],
  };
}

function combineStep(response, trace) {
  const fusion = response.multimodal_fusion;
  return {
    state: statusOf(trace.fusion),
    facts: fusion ? [
      response.analysis ? `Topic: ${plainCondition(response.analysis.condition)}. ${plainSource(response.analysis.condition_source)}` : null,
      `Signs of distress: ${typeof fusion.distress === 'number' ? `${Math.round(fusion.distress * 100)} out of 100` : 'not known'}`,
      `How much each one counted: ${Object.entries(fusion.weights ?? {}).map(([name, share]) => `${plainInputs([name])} ${percent(share)}`).join(', ') || 'nothing'}`,
      fusion.explanation,
    ] : [trace.fusion?.detail],
  };
}

function replyStep(response, trace) {
  const plan = response.treatment_plan ?? {};
  return {
    state: response.alert && trace.reply?.status === 'skipped' ? ['info', 'The helplines are the reply'] : statusOf(trace.reply),
    facts: [
      trace.reply?.detail,
      response.stage_label ? `Part of the chat: ${response.stage_label}` : null,
      plan.exercise?.title ? `Exercise: ${plan.exercise.title}` : null,
      plan.recommended_video?.title ? `Video: ${plan.recommended_video.title}` : null,
      took(trace.reply),
    ],
  };
}

function storeStep(response, isDemo) {
  if (isDemo) return { state: ['info', 'Not saved'], facts: ['This is an example, so nothing is saved'] };
  return response.saved ? { state: ['good', 'Saved'], facts: ['You can download or delete it under Settings'] } : { state: ['warn', 'Not saved'], facts: [] };
}

// { input: { state: ["good", "Received"], facts: ["..."] }, safety: ..., ... } for one answer of the server.
export function describeTrace(response, { demo = false } = {}) {
  const trace = response.pipeline_trace ?? {};
  return {
    input: inputStep(response),
    safety: safetyStep(response, trace),
    understand: understandStep(response, trace),
    combine: combineStep(response, trace),
    reply: replyStep(response, trace),
    store: storeStep(response, demo),
  };
}

// ---------- Drawing ----------

function drawStep(name, { state: [kind, label], facts }) {
  const step = $('howSteps').querySelector(`[data-step="${name}"]`);
  step.querySelector('.step-status').replaceChildren(el('span', { class: `pill pill-${kind}` }, label));
  step.querySelector('.step-facts').replaceChildren(...facts.filter(Boolean).map((fact) => el('p', { class: 'small' }, fact)));
}

function reset() {
  for (const name of STEPS) drawStep(name, { state: NOT_RUN, facts: [] });
  $('howTotal').textContent = '–';
  $('howRaw').textContent = '';
  setHidden($('howRawToggle'), true);
}

export function showTrace(response, { demo = false } = {}) {
  for (const [name, step] of Object.entries(describeTrace(response, { demo }))) drawStep(name, step);
  const total = response.pipeline_trace?.total_ms;
  $('howTotal').textContent = typeof total === 'number' ? `${Math.round(total)} ms` : 'not measured';
  $('howRaw').textContent = JSON.stringify(response, null, 2);
  setHidden($('howRawToggle'), false);
  setHidden($('howEmpty'), true);
}

export function initHow({ api = realApi } = {}) {
  let run = 0; // only the latest thing that was asked for is drawn

  async function runDemo(key) {
    const mine = ++run;
    const { name, body } = DEMOS[key];
    reset();
    setHidden($('howEmpty'), true);
    $('howNotice').textContent = `Sending the example “${name}”: “${body.message}”`;
    try {
      const response = await api.demo(body);
      if (mine !== run) return;
      showTrace(response, { demo: true });
      $('howNotice').textContent = `Example “${name}”: “${body.message}” Nothing was saved, and it is not part of your chat.`;
    } catch (error) {
      if (mine === run) $('howNotice').textContent = `The example “${name}” did not run. ${error.message}`;
    }
  }

  function startOver() {
    run += 1;
    reset();
    $('howNotice').textContent = '';
    setHidden($('howEmpty'), false);
  }

  $('howDemos').addEventListener('click', (event) => {
    const key = event.target.closest('[data-demo]')?.dataset.demo;
    if (DEMOS[key]) runDemo(key);
  });
  $('howRawToggle').addEventListener('click', () => {
    const opening = $('howRaw').hidden;
    setHidden($('howRaw'), !opening);
    $('howRawToggle').setAttribute('aria-expanded', String(opening));
    $('howRawToggle').textContent = opening ? 'Hide the technical details' : 'Show the technical details';
  });
  window.addEventListener('mindcare:reply', (event) => {
    run += 1;
    reset();
    showTrace(event.detail.response);
    $('howNotice').textContent = 'This is how your last chat message was handled.';
  });
  // What is on this screen can repeat private words, so it goes when the chat goes.
  window.addEventListener('mindcare:session', (event) => { if (event.detail?.reason !== 'restored') startOver(); });
  window.addEventListener('mindcare:signed-out', startOver);
  window.addEventListener('mindcare:erased', startOver);
  startOver();
}
