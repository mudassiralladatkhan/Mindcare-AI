// "Therapist" screen: sign-in, the people on the server with the most urgent first, and their alerts.
// Sample data is only shown after someone asks for it, and always says that it is invented.
import { api } from './api.js';
import { addLineChart } from './charts.js';
import { STATE_NAMES, moodLabel } from './dashboard.js';
import { plainCondition } from './insights.js';
import { localDate } from './store.js';
import { $, el, formatDate, formatTime, setHidden } from './ui.js';

const RISK = {
  CRITICAL: ['bad', 'Critical'], SEVERE: ['bad', 'Severe'], HIGH: ['bad', 'High'], MODERATE: ['warn', 'Moderate'],
  MILD: ['info', 'Mild'], NONE: ['good', 'No sign found'],
};
const ABOUT = { SELF: 'Themselves', OVERDOSE: 'Overdose or poisoning', THIRD_PARTY: 'Someone else', MEDICAL: 'Medical emergency' };
const SOURCE = {
  chat: 'Chat', voice: 'Spoken message', mood_scale: 'Mood score', daily_note: 'Daily check-in', journal: 'Journal',
  feedback: 'Exercise feedback', phq9: 'PHQ-9 question 9',
};
const TOPIC_NOTE = 'an automatic guess from the last chat';

const when = (value) => `${formatDate(value)}, ${formatTime(value)}`;
// A therapist must see a possible danger as clearly as the server reports it, unlike the person's own side panel.
export function topicText(condition) {
  if (!condition) return 'Not known yet';
  const words = condition === 'Suicidal' ? 'possible thoughts of suicide' : plainCondition(condition);
  return words[0].toUpperCase() + words.slice(1);
}
const riskPill = (level) => el('span', { class: `pill pill-${RISK[level]?.[0] ?? 'info'}` }, RISK[level]?.[1] ?? 'Not known');

let sample = null;   // the invented data while it is shown, otherwise null
let loadNumber = 0;  // answers that arrive after a newer request, or after signing out, are ignored
let detailNumber = 0;

export function phq9Text(phq9) {
  if (!phq9) return 'Not filled in';
  const change = phq9.change_since_first;
  const compared = change === null ? '' : change === 0 ? ', same as the first time'
    : `, ${Math.abs(change)} ${change < 0 ? 'lower' : 'higher'} than the first time`;
  return `${phq9.score} of 27 (${phq9.severity.toLowerCase()}${compared})`;
}

function say(id, kind, text) {
  $(id).className = text ? `note note-${kind}` : '';
  $(id).textContent = text;
}

// ---------- Tables ----------

function wideRow(columns, text) {
  return el('tr', {}, el('td', { colspan: columns, class: 'empty' }, text));
}

function personRow(person) {
  const { last_alert: alert, phq9, gad7 } = person;
  return el('tr', {},
    el('td', {}, el('button', { type: 'button', class: 'btn btn-quiet btn-small', on: { click: (e) => showPerson(person, e.currentTarget) } },
      person.label, el('span', { class: 'visually-hidden' }, ', show details'))),
    el('td', {}, riskPill(person.risk_level)),
    el('td', {}, person.open_alerts ? el('strong', {}, `${person.open_alerts} not seen yet`) : alert ? 'All seen' : 'None',
      alert ? el('p', { class: 'small muted' }, `Last: ${when(alert.created_at)}`) : null),
    el('td', {}, topicText(person.condition)),
    el('td', {}, phq9Text(phq9), phq9?.self_harm_answer ? el('p', {}, el('strong', {}, `Thoughts of self-harm: ${phq9.self_harm_answer} of 3`)) : null),
    el('td', {}, gad7 ? `${gad7.score} of 21 (${gad7.severity.toLowerCase()})` : 'Not filled in'),
    el('td', {}, when(person.last_active)));
}

function eventRow(event) {
  const seen = event.acknowledged_at ? `Seen ${when(event.acknowledged_at)}`
    : el('button', { type: 'button', class: 'btn btn-secondary btn-small', on: { click: (e) => markAsSeen(event, e.currentTarget) } },
      'Mark as seen', el('span', { class: 'visually-hidden' }, `, ${event.label}, ${when(event.created_at)}`));
  return el('tr', {},
    el('td', {}, when(event.created_at)),
    el('td', {}, event.label),
    el('td', {}, riskPill(event.level), el('p', { class: 'small muted' }, `About: ${ABOUT[event.category] ?? 'Not known'}`)),
    el('td', {}, event.trigger_text || 'No words were stored'),
    el('td', {}, SOURCE[event.source] ?? event.source),
    el('td', {}, seen));
}

function showPeople(rows) {
  $('therapistPatients').replaceChildren(...(rows.length ? rows.map(personRow)
    : [wideRow(7, 'Nobody has used the app yet. People appear here after they start.')]));
}

function showEvents(events) {
  $('therapistEvents').replaceChildren(...(events.length ? events.map(eventRow)
    : [wideRow(6, $('therapistOpenOnly').checked ? 'No alerts are waiting.' : 'There have been no alerts.')]));
}

// ---------- Loading ----------

async function load() {
  if (sample) {
    showPeople(sample.patients);
    showEvents(sample.events.filter((event) => !$('therapistOpenOnly').checked || !event.acknowledged_at));
    return;
  }
  const thisLoad = ++loadNumber;
  $('therapistRefresh').disabled = true;
  const [triage, log] = await Promise.allSettled([api.therapist.triage(), api.therapist.crisisLog($('therapistOpenOnly').checked)]);
  if (thisLoad !== loadNumber) return;
  $('therapistRefresh').disabled = false;
  if (!api.therapist.signedIn()) {
    leave('Your sign-in has ended. Please sign in again.');
    return;
  }

  // A failed request must never look like "nobody needs help".
  if (triage.status === 'fulfilled') showPeople(triage.value.patients);
  else $('therapistPatients').replaceChildren(wideRow(7, `The list of people could not be loaded. ${triage.reason.message}`));
  if (log.status === 'fulfilled') showEvents(log.value.events);
  else $('therapistEvents').replaceChildren(wideRow(6, `The alerts could not be loaded. ${log.reason.message}`));
  const failed = [triage, log].some((answer) => answer.status === 'rejected');
  say('therapistNotice', failed ? 'bad' : 'info', failed ? 'Some information is missing below. Do not take this as "nobody needs help".'
    : `Loaded ${when(new Date())}. New alerts appear when you press Refresh.`);
}

async function markAsSeen(event, button) {
  if (sample) {
    event.acknowledged_at = new Date().toISOString();
    sample.patients.find((person) => person.patient_id === event.patient_id).open_alerts -= 1;
  } else {
    button.disabled = true;
    try {
      await api.therapist.acknowledge(event.event_id);
    } catch (error) {
      if (!api.therapist.signedIn()) {
        leave('Your sign-in has ended. The alert was not marked as seen. Please sign in again.');
        return;
      }
      button.disabled = false;
      say('therapistNotice', 'bad', `The alert was not marked as seen. ${error.message}`);
      return;
    }
  }
  await load();
  $('therapistOpenOnly').focus(); // the button that had the focus is gone
}

// ---------- One person ----------

/** What the server knows from day to day, as charts. */
function trendCharts(trend) {
  const box = el('div', { class: 'stack' });
  const daily = (key) => trend.days.map((day) => ({ date: day.date, value: day[key] }));
  // The three daily charts share their dates, so that they can be compared.
  const range = trend.days.length ? { from: trend.days[0].date, to: trend.days.at(-1).date } : {};
  const scores = (list) => list.map((item) => ({ date: localDate(new Date(item.taken_at)), value: item.score }));
  const charts = [
    { name: 'Mood, 1 to 10', points: daily('mood_score'), ...range, min: 1, max: 10, ticks: [1, 5, 10], format: (v) => `${v} out of 10, ${moodLabel(v)}` },
    { name: 'Sleep, in hours', points: daily('sleep_hours'), ...range, series: 'series-b', min: 0, max: 24, ticks: [0, 8, 16, 24] },
    { name: 'Stress, 1 to 5', points: daily('stress_level'), ...range, min: 1, max: 5, ticks: [1, 3, 5] },
    { name: 'PHQ-9 total, 0 to 27', points: scores(trend.phq9), series: 'series-b', min: 0, max: 27, ticks: [0, 10, 20, 27], daily: false },
    { name: 'GAD-7 total, 0 to 21', points: scores(trend.gad7), series: 'series-b', min: 0, max: 21, ticks: [0, 10, 21], daily: false },
  ];
  return { box, draw: () => charts.forEach((chart) => addLineChart(box, chart)) };
}

function personFacts(person, trend) {
  const facts = [
    ['Topic', person.condition ? `${topicText(person.condition)} (${TOPIC_NOTE})` : topicText(null)],
    ['State', STATE_NAMES[person.polyvagal_state] ? `${STATE_NAMES[person.polyvagal_state]} (${TOPIC_NOTE})` : 'Not known yet'],
    ['PHQ-9', person.phq9 ? `${phq9Text(person.phq9)}, on ${formatDate(person.phq9.taken_at)}` : 'Not filled in'],
  ];
  if (trend) {
    facts.push(['Mood check-ins in a row', `${trend.checkin_streak_days} ${trend.checkin_streak_days === 1 ? 'day' : 'days'}`]);
    if (trend.phq9_change !== null) {
      facts.push(['PHQ-9 since the first time', `${trend.phq9_first} then, ${trend.phq9_latest} now`
        + (trend.improved_by_5_or_more ? '. A drop of 5 points or more is usually seen as a real improvement.' : '')]);
    }
  }
  return el('dl', { class: 'facts' }, facts.map(([name, value]) => el('div', {}, el('dt', {}, name), el('dd', {}, value))));
}

function closePerson() {
  detailNumber += 1;
  setHidden($('therapistDetail'), true);
  $('therapistDetail').replaceChildren();
}

async function showPerson(person, opener) {
  const thisDetail = ++detailNumber;
  const box = $('therapistDetail');
  const heading = el('h2', { class: 'card-title', tabindex: '-1' }, person.label);
  const close = el('button', { type: 'button', class: 'btn btn-secondary btn-small', on: { click: () => { closePerson(); opener.focus(); } } }, 'Close details');
  const body = el('div', { class: 'stack' }, el('p', { class: 'muted' }, 'Loading…'));
  box.replaceChildren(heading, el('div', {}, close), body);
  setHidden(box, false);
  heading.focus();

  if (sample) {
    body.replaceChildren(personFacts(person), el('p', { class: 'empty' }, 'Sample data has no day-by-day entries, so there are no charts here.'));
    return;
  }
  try {
    const trend = await api.therapist.trend(person.patient_id);
    if (thisDetail !== detailNumber) return;
    const { box: charts, draw } = trendCharts(trend);
    body.replaceChildren(personFacts(person, trend), charts);
    draw(); // after it is on the page, so that the charts know how wide they can be
  } catch (error) {
    if (thisDetail !== detailNumber) return;
    if (!api.therapist.signedIn()) leave('Your sign-in has ended. Please sign in again.');
    else body.replaceChildren(el('p', { class: 'note note-bad' }, `The details could not be loaded. ${error.message}`));
  }
}

// ---------- Signing in and out ----------

function openBoard() {
  closePerson();
  setHidden($('therapistBoard'), false);
  setHidden($('therapistLogin'), true);
  $('therapistSignOut').textContent = sample ? 'Close sample data' : 'Sign out';
  setHidden($('therapistRefresh'), Boolean(sample));
  $('therapistRefresh').disabled = false;
  if (sample) say('therapistNotice', 'warn', 'Sample data: these people are invented.');
  else say('therapistNotice', 'info', 'Loading…');
  load();
}

function leave(message = '') {
  loadNumber += 1;
  sample = null;
  api.therapist.logout();
  closePerson();
  for (const id of ['therapistPatients', 'therapistEvents']) $(id).replaceChildren();
  $('therapistOpenOnly').checked = false;
  setHidden($('therapistBoard'), true);
  setHidden($('therapistLogin'), false);
  say('therapistLoginMessage', 'info', message);
  checkStatus(message);
}

/** Says beforehand when signing in cannot work. */
async function checkStatus(message = '') {
  try {
    const { sign_in_ready: ready } = await api.therapist.status();
    $('therapistSignIn').disabled = !ready;
    if (!ready) {
      say('therapistLoginMessage', 'warn', 'Therapist sign-in is not set up on this server. The person who runs it has to choose a password '
        + '(THERAPIST_PASSWORD). You can still look at the sample data.');
    } else say('therapistLoginMessage', 'info', message);
  } catch (error) {
    $('therapistSignIn').disabled = false;
    say('therapistLoginMessage', 'bad', `${message} The therapist service did not answer. ${error.message}`.trim());
  }
}

async function signIn(event) {
  event.preventDefault();
  if ($('therapistSignIn').disabled) return;
  const password = $('therapistPassword').value;
  if (!password) {
    say('therapistLoginMessage', 'warn', 'Please type the password.');
    return;
  }
  $('therapistSignIn').disabled = true;
  say('therapistLoginMessage', 'info', 'Signing in…');
  try {
    await api.therapist.login(password);
    say('therapistLoginMessage', 'info', '');
    openBoard();
  } catch (error) {
    say('therapistLoginMessage', 'bad', `You are not signed in. ${error.message}`);
  }
  $('therapistPassword').value = '';
  $('therapistSignIn').disabled = false;
}

async function showSample() {
  $('therapistSample').disabled = true;
  try {
    sample = await api.therapist.sample();
    say('therapistLoginMessage', 'info', '');
    openBoard();
  } catch (error) {
    say('therapistLoginMessage', 'bad', `The sample data could not be loaded. ${error.message}`);
  }
  $('therapistSample').disabled = false;
}

export function initTherapist() {
  $('therapistLogin').addEventListener('submit', signIn);
  $('therapistSample').addEventListener('click', showSample);
  $('therapistSignOut').addEventListener('click', () => leave());
  $('therapistRefresh').addEventListener('click', load);
  $('therapistOpenOnly').addEventListener('change', load);
  window.addEventListener('mindcare:view', (event) => {
    if (event.detail.view !== 'therapistView' || sample) return;
    if (api.therapist.signedIn()) openBoard();
    else checkStatus();
  });
}
