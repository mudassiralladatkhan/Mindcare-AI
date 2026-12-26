// "My mood" screen: the daily check-in form, the numbers and charts made from real entries, patterns, journal and printing.
import { checkBeforeSending, showAlert } from './alerts.js';
import { api, pendingMoodLogs } from './api.js';
import { addLineChart, dayNumber, dayText } from './charts.js';
import { buildAlert } from './crisis.js';
import { localDate, store } from './store.js';
import { $, el, formatDate, formatText, setHidden, toast } from './ui.js';

const MOST_LOGS = 366;
const DAYS_SHOWN = 30;
const DAYS_TO_COMPARE = 4; // the server compares two groups of days and needs at least two days in each
const NOTHING_YET = '–';
const LOADING = 'Loading…';
const NOT_LOADED = 'This could not be loaded. Please try again in a moment.';
const NOT_STARTED = 'This starts after you agree to the data notice on the chat page.';

// ---------- Words used everywhere ----------

/** The one place that turns a mood score into words. */
export function moodLabel(score) {
  if (typeof score !== 'number' || !Number.isFinite(score)) return '';
  if (score <= 2) return 'very low';
  if (score <= 4) return 'low';
  if (score <= 6) return 'in between';
  if (score <= 8) return 'good';
  return 'very good';
}

export const STATE_NAMES = {
  VENTRAL_VAGAL: 'Calm and connected',
  SYMPATHETIC: 'Alert or on edge',
  DORSAL_VAGAL: 'Shut down or numb',
};

/** 7.5 -> "7.5 hours", 1 -> "1 hour", nothing -> "–" */
export function hoursText(hours) {
  if (hours === null || hours === undefined) return NOTHING_YET;
  return `${Math.round(hours * 10) / 10} ${hours === 1 ? 'hour' : 'hours'}`;
}

// ---------- Calculations ----------

/** Newest day first, and the latest entry of a day first. */
export function newestFirst(logs) {
  return [...logs].sort((a, b) => b.log_date.localeCompare(a.log_date) || new Date(b.created_at) - new Date(a.created_at));
}

/** Days in a row with an entry, up to today or yesterday. Several entries on one day count once. */
export function streakDays(logs, today) {
  const days = new Set(logs.map((log) => dayNumber(log.log_date)));
  let day = dayNumber(today);
  if (!days.has(day)) day -= 1;
  let count = 0;
  while (days.has(day - count)) count += 1;
  return count;
}

export function recentLogs(logs, today, days = DAYS_SHOWN) {
  return logs.filter((log) => dayNumber(today) - dayNumber(log.log_date) < days);
}

/** Only entries with a sleep value count; 0 hours is one. Returns null when there are none. */
export function averageSleep(logs) {
  const hours = logs.map((log) => log.sleep_hours).filter((h) => typeof h === 'number');
  return hours.length ? { hours: hours.reduce((sum, h) => sum + h, 0) / hours.length, entries: hours.length } : null;
}

/** One row per day for the charts: the average mood, and the last sleep figure given. Expects the newest entry first. */
export function byDay(logs) {
  const days = new Map();
  for (const log of logs) days.set(log.log_date, [...(days.get(log.log_date) ?? []), log]);
  return [...days].map(([date, entries]) => ({
    date,
    mood: entries.reduce((sum, e) => sum + e.mood_score, 0) / entries.length,
    sleep: entries.find((e) => typeof e.sleep_hours === 'number')?.sleep_hours ?? null,
  }));
}

/** Turns what was filled in into an entry, with null for everything that was not answered. */
export function readMoodForm({ mood, sleepHours, sleepQuality, stressLevel, activities, note }, date) {
  if (mood === null) return { problem: 'Please choose how you feel first. Everything else is optional.', field: 'mood' };
  const sleep = sleepHours.trim() === '' ? null : Number(sleepHours);
  if (sleep !== null && !(sleep >= 0 && sleep <= 24)) return { problem: 'Hours of sleep must be a number from 0 to 24.', field: 'sleep' };
  return {
    log: {
      log_date: date,
      mood_score: Number(mood),
      sleep_hours: sleep,
      sleep_quality: sleepQuality || null,
      stress_level: stressLevel ? Number(stressLevel) : null,
      activities,
      reflection_note: note.trim() || null,
    },
  };
}

/** What to say when there is no pattern to show yet. */
export function patternHint(dayCount) {
  const missing = DAYS_TO_COMPARE - dayCount;
  if (missing > 0) {
    return `Patterns need entries on at least ${DAYS_TO_COMPARE} different days. You have ${dayCount}, so ${missing} more `
      + `${missing === 1 ? 'is' : 'are'} needed.`;
  }
  return 'There is nothing to compare yet. A pattern needs at least 2 days with 7 or more hours of sleep and 2 with less, '
    + 'or at least 2 days with exercise and 2 without.';
}

// ---------- What is on the screen ----------

const parts = { logs: null, patterns: null, journal: null }; // null until loaded
const failed = { logs: false, patterns: false, journal: false };
let loadNumber = 0;

const allLogs = () => newestFirst([...pendingMoodLogs(), ...(parts.logs ?? [])]);

function hint(part, whenEmpty) {
  if (parts[part]) return whenEmpty;
  if (!api.signedIn()) return NOT_STARTED;
  return failed[part] ? NOT_LOADED : LOADING;
}

async function load() {
  const thisLoad = ++loadNumber;
  if (api.signedIn()) {
    const requests = {
      logs: api.moodLogs(MOST_LOGS).then((answer) => answer.logs),
      patterns: api.moodPatterns(),
      journal: api.journal().then((answer) => answer.entries),
    };
    await Promise.all(Object.entries(requests).map(async ([part, request]) => {
      try {
        const value = await request;
        if (thisLoad !== loadNumber) return; // a newer load has started, or everything was erased
        parts[part] = value;
        failed[part] = false;
      } catch {
        if (thisLoad === loadNumber) failed[part] = true;
      }
    }));
  }
  if (thisLoad === loadNumber) render();
}

function forget() {
  loadNumber += 1;
  for (const part of Object.keys(parts)) {
    parts[part] = null;
    failed[part] = false;
  }
  render();
}

function render() {
  const logs = allLogs();
  $('printReport').replaceChildren(); // an older summary must not be printed after something has changed
  renderNumbers(logs);
  renderCharts(logs);
  renderPatterns(logs);
  renderJournal();
  renderTable(logs);
}

function renderNumbers(logs) {
  const today = localDate();
  const recent = recentLogs(logs, today);
  const show = (id, value, note) => {
    $(id).textContent = value;
    $(`${id}Note`).textContent = note;
  };

  const latest = logs[0];
  if (latest) {
    show('kpiMood', `${latest.mood_score} / 10`, latest.log_date === today ? `Today: ${moodLabel(latest.mood_score)}`
      : `On ${formatDate(latest.log_date)}: ${moodLabel(latest.mood_score)}. No entry for today yet.`);
  } else show('kpiMood', NOTHING_YET, hint('logs', 'Add your first entry below and it will show here.'));

  const sleep = averageSleep(recent);
  if (parts.logs && sleep) {
    show('kpiSleep', hoursText(sleep.hours),
      `Average of ${sleep.entries} ${sleep.entries === 1 ? 'entry' : 'entries'} with sleep hours, last ${DAYS_SHOWN} days`);
  } else show('kpiSleep', NOTHING_YET, hint('logs', 'Shows once you add how long you slept.'));

  const streak = streakDays(logs, today);
  if (parts.logs && streak) show('kpiStreak', `${streak} ${streak === 1 ? 'day' : 'days'}`, 'Days in a row with a mood entry');
  else show('kpiStreak', NOTHING_YET, hint('logs', logs.length ? 'An entry today starts a new row of days.' : 'Counts days in a row with a mood entry.'));

  const state = parts.patterns?.dominant_state;
  if (state) {
    $('kpiState').dataset.state = state.state ?? '';
    show('kpiState', STATE_NAMES[state.state] ?? 'Not known yet',
      `${state.percent}% of ${state.messages} chat replies that showed a sign. An estimate from your words, not a measurement.`);
  } else {
    $('kpiState').dataset.state = '';
    show('kpiState', NOTHING_YET, hint('patterns', 'Shows after you have used the chat. It is an estimate from your words, not a measurement.'));
  }

  $('checkinTodayDateBadge').textContent = `Today · ${formatDate(today)}`;
}

function renderCharts(logs) {
  const today = localDate();
  const days = byDay(recentLogs(logs, today));
  const moodChart = $('sleepMoodChart');
  moodChart.replaceChildren();
  if (days.length) {
    const dates = days.map((d) => d.date);
    // At least a week, so that one entry does not look like a whole history.
    const range = { from: [...dates, dayText(dayNumber(today) - 6)].sort()[0], to: [...dates, today].sort().at(-1) };
    addLineChart(moodChart, {
      ...range, name: 'Mood, 1 to 10', points: days.map((d) => ({ date: d.date, value: d.mood })),
      min: 1, max: 10, ticks: [1, 5, 10], format: (v) => `${Math.round(v * 10) / 10} out of 10`,
    });
    const sleepMax = Math.max(12, ...days.map((d) => d.sleep ?? 0));
    const sleepStep = sleepMax <= 12 ? 6 : Math.ceil(sleepMax / 2);
    const sleepTicks = [0, sleepStep, sleepStep * 2];
    addLineChart(moodChart, {
      ...range, name: 'Sleep, in hours', points: days.map((d) => ({ date: d.date, value: d.sleep })), series: 'series-b',
      min: 0, max: sleepTicks[2], ticks: sleepTicks, format: hoursText,
    });
    moodChart.append(el('p', { class: 'small muted' }, 'Days without an entry are left empty. Two entries on one day are shown as their average mood.'));
  } else {
    moodChart.append(el('p', { class: 'empty' }, hint('logs', logs.length
      ? `You have no entries from the last ${DAYS_SHOWN} days. Your older ones are in the table below.`
      : 'Your mood and your hours of sleep will appear here, day by day, after your first entry.')));
  }

  const toneChart = $('sentimentChart');
  toneChart.replaceChildren();
  const tone = (parts.patterns?.daily_sentiment ?? []).map((d) => ({ date: d.date, value: d.average }));
  if (tone.some((d) => d.value !== null)) {
    addLineChart(toneChart, {
      name: 'Tone, from −1 (negative words) to 1 (positive words)', points: tone, min: -1, max: 1, ticks: [-1, 0, 1],
      format: (v) => `${v} (${v > 0.05 ? 'more positive' : v < -0.05 ? 'more negative' : 'neutral'} words)`,
    });
  } else {
    toneChart.append(el('p', { class: 'empty' }, hint('patterns', 'The tone of your chat messages will appear here, day by day, after you have used the chat.')));
  }
}

function renderPatterns(logs) {
  const insights = parts.patterns?.insights ?? [];
  $('patternList').replaceChildren(...(insights.length
    ? insights.map((text) => el('li', { class: 'note note-info' }, text))
    : [el('li', { class: 'empty' }, hint('patterns', patternHint(byDay(logs).length)))]));
}

function renderJournal() {
  const entries = parts.journal ?? [];
  $('journalList').replaceChildren(...entries.map((entry) => el('li', { class: 'list-item' },
    el('strong', {}, entry.title),
    el('p', { class: 'small muted' }, `${formatDate(entry.created_at)}, ${entry.kind === 'pattern' ? 'something you noticed' : 'from an exercise'}`),
    formatText(entry.text))));
  setHidden($('journalList'), !entries.length);
  setHidden($('journalEmpty'), entries.length > 0);
  $('journalEmpty').textContent = hint('journal', 'Nothing here yet. What you write in an exercise or notice about yourself will be listed here.');
}

/** The cells of one entry, for the screen and for paper. */
function logCells(log) {
  const onlyHere = !log.log_id; // the server gives every entry a log_id
  const sleep = [log.sleep_hours === null ? null : hoursText(log.sleep_hours), log.sleep_quality];
  return [
    el('td', {}, formatDate(log.log_date), onlyHere ? el('span', { class: 'pill pill-info' }, 'On this device only') : null),
    el('td', {}, `${log.mood_score} / 10, ${moodLabel(log.mood_score)}`),
    el('td', {}, sleep.filter(Boolean).join(', ') || NOTHING_YET),
    el('td', {}, log.stress_level === null ? NOTHING_YET : `${log.stress_level} / 5`),
    el('td', {}, log.activities.join(', ') || NOTHING_YET),
    el('td', {}, log.reflection_note ? formatText(log.reflection_note) : NOTHING_YET),
  ];
}

function renderTable(logs) {
  const days = byDay(logs).length;
  $('logsTableBody').replaceChildren(...logs.map((log) => el('tr', {}, ...logCells(log))));
  $('logsCount').textContent = logs.length
    ? `${logs.length} ${logs.length === 1 ? 'entry' : 'entries'} on ${days} ${days === 1 ? 'day' : 'days'}` : '';
  setHidden($('logsEmpty'), logs.length > 0 && !failed.logs);
  $('logsEmpty').textContent = failed.logs && logs.length
    ? 'The latest entries on the server could not be loaded, so this list may be incomplete.'
    : hint('logs', 'No entries yet. Your first one will appear here.');
}

// ---------- The daily check-in ----------

function setMoodChosen(chosen) {
  const slider = $('formMood');
  slider.dataset.chosen = chosen;
  const text = chosen ? `${slider.value} / 10, ${moodLabel(Number(slider.value))}` : 'Not chosen yet';
  $('formMoodValue').textContent = text;
  slider.setAttribute('aria-valuetext', text);
}

function filledIn(form) {
  const chosen = (name) => [...form.querySelectorAll(`input[name="${name}"]:checked`)].map((input) => input.value);
  return {
    mood: $('formMood').dataset.chosen === 'true' ? $('formMood').value : null,
    // A number box reports unreadable text as empty, which must not count as "not answered".
    sleepHours: $('formSleepHours').validity?.badInput ? 'unreadable' : $('formSleepHours').value,
    sleepQuality: chosen('sleepQuality')[0],
    stressLevel: chosen('stressLevel')[0],
    activities: chosen('activities'),
    note: $('formNote').value,
  };
}

function say(id, kind, ...content) {
  $(id).className = `note note-${kind}`;
  $(id).replaceChildren(...content);
  setHidden($(id), false);
}

/** Runs the safety check before anything is sent. Returns a gentle message to show with the answer, as a list of 0 or 1. */
function checkFirst(text, mood = null) {
  const found = checkBeforeSending(text, { mood });
  return found.level === 'CHECK_IN' ? [formatText(buildAlert(found).message)] : [];
}

const mayStore = () => api.signedIn() && store.get('consent') === true;

async function saveMood(event) {
  event.preventDefault(); // otherwise Enter would reload the page
  if ($('formSave').disabled) return;
  const { log, problem, field } = readMoodForm(filledIn($('moodForm')), localDate());
  if (problem) {
    say('formMessage', 'warn', problem);
    $(field === 'mood' ? 'formMood' : 'formSleepHours').focus();
    return;
  }

  const gentleNote = checkFirst(log.reflection_note ?? '', log.mood_score);
  if (!mayStore()) {
    say('formMessage', 'warn', 'Not saved. We only store entries after you agree to the data notice on the chat page or in Settings.', ...gentleNote);
    return;
  }

  $('formSave').disabled = true;
  say('formMessage', 'info', 'Saving…');
  let answer;
  try {
    answer = await api.saveMoodLog(log);
  } catch (error) {
    answer = { log: null, note: error.message };
  }
  $('formSave').disabled = false;
  showAlert(answer.alert); // does not open a second dialog when the browser has already found the same

  if (!answer.log && !answer.queued) {
    say('formMessage', 'bad', `Not saved. ${answer.note ?? ''} What you filled in is still here, so you can try again.`, ...gentleNote);
    return;
  }
  if (answer.log) say('formMessage', 'info', 'Saved on the server.', ...gentleNote);
  else if (answer.kept) {
    say('formMessage', 'warn', 'We can\'t reach the server right now. The entry is saved on this device only, and will be sent when the server is '
      + 'back and this page is open.', ...gentleNote);
  } else {
    say('formMessage', 'warn', 'We can\'t reach the server right now, and this browser does not let us store the entry. It will be sent if the '
      + 'server comes back while this page stays open. If you close the page, it is lost.', ...gentleNote);
  }
  $('moodForm').reset();
  setMoodChosen(false);
  render();
  if (answer.log) window.dispatchEvent(new CustomEvent('mindcare:mood-saved', { detail: { log: answer.log } }));
}

// ---------- Something the person noticed ----------

async function savePattern(event) {
  event.preventDefault();
  const input = $('patternInput');
  const text = input.value.trim();
  if (!text || $('patternSave').disabled) return;
  const gentleNote = checkFirst(text);
  if (!mayStore()) {
    say('patternMessage', 'warn', 'Not saved. We only store notes after you agree to the data notice on the chat page or in Settings.', ...gentleNote);
    return;
  }
  $('patternSave').disabled = true;
  try {
    const { entry, alert, note } = await api.addJournal({ kind: 'pattern', title: 'Something I noticed', text });
    showAlert(alert);
    if (!entry) throw new Error(note);
    if (parts.journal) parts.journal = [entry, ...parts.journal];
    input.value = '';
    say('patternMessage', 'info', 'Saved. You can find it under "My notes".', ...gentleNote);
    renderJournal();
  } catch (error) {
    say('patternMessage', 'bad', `Not saved. ${error.message} Your text is still here, so you can try again.`, ...gentleNote);
  } finally {
    $('patternSave').disabled = false;
  }
}

// ---------- Printing ----------

function questionnaireLine(name, result) {
  if (!result) return `${name}: not filled in yet`;
  return `${name}: ${result.total_score} out of ${result.max_score} (${result.severity_label.toLowerCase()}), `
    + `filled in on ${formatDate(result.taken_at)}`;
}

/** questionnaires: the latest results, or null when they could not be loaded. */
export function buildPrintReport(logs, questionnaires, today) {
  const sleep = averageSleep(logs);
  const mood = logs.reduce((sum, log) => sum + log.mood_score, 0) / logs.length;
  const headings = ['Date', 'Mood', 'Sleep', 'Stress', 'Activities', 'Note'];
  return [
    el('h1', {}, 'My mood summary'),
    el('p', {}, `Printed on ${formatDate(today)}. This summary is self-reported and is not a medical document.`),
    el('h2', {}, 'Mood entries'),
    ...(logs.length ? [
      el('p', {}, `${logs.length} ${logs.length === 1 ? 'entry' : 'entries'} from ${formatDate(logs.at(-1).log_date)} to `
        + `${formatDate(logs[0].log_date)}. Average mood: ${Math.round(mood * 10) / 10} out of 10. `
        + (sleep ? `Average sleep: ${hoursText(sleep.hours)}, from ${sleep.entries} ${sleep.entries === 1 ? 'entry' : 'entries'} with sleep hours.`
          : 'No sleep hours were given.')),
      el('table', { class: 'table' },
        el('thead', {}, el('tr', {}, ...headings.map((text) => el('th', { scope: 'col' }, text)))),
        el('tbody', {}, ...logs.map((log) => el('tr', {}, ...logCells(log))))),
    ] : [el('p', {}, 'No mood entries yet.')]),
    el('h2', {}, 'Questionnaires'),
    ...(questionnaires ? [
      el('p', {}, questionnaireLine('PHQ-9 (low mood)', questionnaires.phq9)),
      el('p', {}, questionnaireLine('GAD-7 (worry)', questionnaires.gad7)),
      el('p', {}, 'These are the latest results. Questionnaires give a rough picture; only a professional can say what it means.'),
    ] : [el('p', {}, 'The questionnaire results could not be loaded, so they are missing here.')]),
  ];
}

async function printSummary() {
  if (!api.signedIn()) {
    toast('There is nothing to print yet.');
    return;
  }
  const [questionnaires] = await Promise.all([api.latestQuestionnaires().catch(() => null), load()]);
  if (!parts.logs) {
    toast('Your entries could not be loaded, so nothing was printed. Please try again in a moment.', 'error');
    return;
  }
  const logs = allLogs();
  if (!logs.length && questionnaires && !questionnaires.phq9 && !questionnaires.gad7) {
    toast('There is nothing to print yet. Add a mood entry first.');
    return;
  }
  $('printReport').replaceChildren(...buildPrintReport(logs, questionnaires, localDate()));
  window.print();
}

/** On paper this screen is only the summary, so printing from the browser's own menu needs an explanation. */
function explainPrinting() {
  if ($('printReport').childNodes.length) return;
  $('printReport').replaceChildren(el('p', {}, 'To print your mood summary, close this window and press "Print my summary" on the page.'));
}

// ---------- Start ----------

export function initDashboard() {
  const slider = $('formMood');
  // Clicking the slider where it already stands is a choice too, but changes nothing, so the press itself counts.
  // A click event does not: the browser also sends one when somebody clicks the words next to the slider.
  for (const type of ['input', 'pointerdown']) slider.addEventListener(type, () => setMoodChosen(true));
  slider.addEventListener('keydown', (event) => {
    if (event.key !== ' ') return;
    event.preventDefault();
    setMoodChosen(true);
  });
  setMoodChosen(false);

  $('moodForm').noValidate = true; // our own messages are calmer than the browser's
  $('moodForm').addEventListener('submit', saveMood);
  $('patternForm').addEventListener('submit', savePattern);
  $('patternChipsRow').addEventListener('click', (event) => {
    const chip = event.target?.closest?.('.dash-pattern-chip');
    if (!chip) return;
    const text = chip.getAttribute('data-pattern');
    if (!text) return;
    const input = $('patternInput');
    input.value = text;
    input.focus();
  });
  $('dashPrint').addEventListener('click', printSummary);

  const isOpen = () => !$('dashboardView').hidden;
  const refresh = () => {
    render();
    if (isOpen()) load();
  };
  window.addEventListener('mindcare:view', (event) => { if (event.detail.view === 'dashboardView') refresh(); });
  // main.js sends entries that wait on this device, and says so with mindcare:mood-saved.
  for (const type of ['mindcare:session', 'mindcare:online', 'mindcare:mood-saved']) window.addEventListener(type, refresh);
  window.addEventListener('mindcare:signed-out', forget);
  window.addEventListener('mindcare:erased', () => {
    forget();
    for (const id of ['moodForm', 'patternForm']) $(id).reset();
    for (const id of ['formMessage', 'patternMessage']) setHidden($(id), true);
    setMoodChosen(false);
  });
  window.addEventListener('beforeprint', () => { if (isOpen()) explainPrinting(); });
  window.addEventListener('resize', () => { if (isOpen()) renderCharts(allLogs()); }); // the charts are drawn to fit
  render();
}
