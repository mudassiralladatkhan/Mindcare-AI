// Starts the page: every feature, the navigation, the status in the header and the regular look at the server.
import { initAlerts, showAlert } from './alerts.js';
import { api, flushPendingMoodLogs, pendingMoodLogs } from './api.js';
import { initAssessments } from './assessments.js';
import { initChat } from './chat.js';
import { initDashboard } from './dashboard.js';
import { initExercises } from './exercises.js';
import { initHow } from './how.js';
import { initInsights } from './insights.js';
import { initSafety } from './safety.js';
import { initSettings } from './settings.js';
import { initTherapist } from './therapist.js';
import { $, openModal, setHidden, toast } from './ui.js';
import { initVoiceCheckin } from './voice-checkin.js';

const HEALTH_CHECK_MS = 15000;

// ---------- Navigation ----------

const views = () => [...document.querySelectorAll('section.view')];

export function showView(name, { focus = true } = {}) {
  const wanted = views().find((view) => view.id === name);
  if (!wanted) return;
  for (const view of views()) setHidden(view, view !== wanted);
  for (const button of $('mainNav').querySelectorAll('[data-view]')) {
    if (button.dataset.view === name) button.setAttribute('aria-current', 'page');
    else button.removeAttribute('aria-current');
  }
  setMenu(false);
  if (focus) {
    window.scrollTo(0, 0);
    wanted.querySelector('h1').focus({ preventScroll: true });
  }
  window.dispatchEvent(new CustomEvent('mindcare:view', { detail: { view: name } }));
}

function setMenu(open) {
  $('menuToggle').setAttribute('aria-expanded', String(open));
}

function initNavigation() {
  document.addEventListener('click', (event) => {
    const button = event.target.closest('[data-view], [data-open]');
    if (button?.dataset.view) showView(button.dataset.view);
    else if (button) openModal(button.dataset.open);
  });
  $('helplinesButton').addEventListener('click', () => showView('safetyView'));
  $('menuToggle').addEventListener('click', () => setMenu($('menuToggle').getAttribute('aria-expanded') !== 'true'));
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || $('menuToggle').getAttribute('aria-expanded') !== 'true') return;
    setMenu(false);
    $('menuToggle').focus();
  });
}

// ---------- Is the server there? ----------

const STATUS = {
  online: ['is-online', 'Connected'],
  degraded: ['is-checking', 'Connected, but nothing can be saved right now'],
  offline: ['is-offline', 'Not connected. The helplines still work'],
};
let status = null;
let checking = false;

function drawStatus(next) {
  const [dot, text] = STATUS[next];
  $('statusDot').classList.remove('is-online', 'is-offline', 'is-checking');
  $('statusDot').classList.add(dot);
  if ($('statusText').textContent !== text) $('statusText').textContent = text; // read out only when it changes
}

async function sendWaitingMoodLogs() {
  if (!pendingMoodLogs().length) return;
  const { sent, alerts, problem } = await flushPendingMoodLogs();
  alerts.forEach((alert) => showAlert(alert));
  if (sent) toast(sent === 1 ? 'A mood entry that was waiting has now been saved.' : `${sent} mood entries that were waiting have now been saved.`, 'success');
  if (problem) toast(`A mood entry that was waiting could not be saved. ${problem}`, 'error');
}

async function checkServer() {
  if (checking) return;
  checking = true;
  let next = 'offline';
  try {
    next = (await api.health()).status === 'healthy' ? 'online' : 'degraded';
  } catch { /* offline */ } finally {
    checking = false;
  }
  const before = status;
  status = next;
  drawStatus(next);
  const reachable = (state) => state === 'online' || state === 'degraded';
  if (before === null || reachable(before) !== reachable(next)) {
    window.dispatchEvent(new CustomEvent(reachable(next) ? 'mindcare:online' : 'mindcare:offline'));
  }
  if (next === 'online') await sendWaitingMoodLogs();
}

function initStatus() {
  checkServer();
  setInterval(checkServer, HEALTH_CHECK_MS);
  window.addEventListener('online', checkServer);
  window.addEventListener('offline', checkServer);
}

// ---------- Start ----------

// The alert and the navigation come first: whatever else fails, the helplines can be reached.
const FEATURES = { initAlerts, initNavigation, initSafety, initInsights, initChat, initHow, initExercises, initAssessments, initDashboard,
  initVoiceCheckin, initSettings, initTherapist, initStatus };

export function startPage(features = FEATURES) {
  for (const [name, start] of Object.entries(features)) {
    try {
      start();
    } catch (error) {
      console.error(`${name} could not start, so that part of the page does not work:`, error);
    }
  }
}

if (typeof document !== 'undefined') startPage();
