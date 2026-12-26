// The red banner and the dialog with helplines. This is the most important part of the page: it has to work without a
// server, without an agreement, and when nothing else does.
import { buildAlert, checkText, possibleRisk } from './crisis.js';
import { store } from './store.js';
import { $, callButton, closeModal, el, formatText, helplineItem, openModal, setHidden } from './ui.js';

const WORST_FIRST = ['CRITICAL', 'HIGH', 'CHECK_IN', 'SAFE'];
const SAME_MESSAGE_MS = 30000; // a chat answer can take 15 seconds, and a slower one is asked for once more

// The banner stays on the screen, so it says nothing about what the person wrote.
const BANNER_TEXT = {
  overdose: 'Please call now, even if things seem fine. You can call at any hour.',
  medical: 'Please get medical help now. You can call at any hour.',
};
const BANNER_DEFAULT = 'You can call at any hour and talk to a person.';

export const isUrgent = (alert) => alert?.level === 'CRITICAL' || alert?.level === 'HIGH';

let shownByBrowser = null; // what the browser's own check already opened a dialog for: { level, type, at }

function drawBanner(alert) {
  $('alertBannerTitle').textContent = alert.title;
  $('alertBannerText').textContent = BANNER_TEXT[alert.type] ?? BANNER_DEFAULT;
  $('alertBannerActions').replaceChildren(
    ...alert.helplines.slice(0, 3).map((helpline) => callButton(helpline, 'btn btn-danger btn-small')),
    el('button', { class: 'btn btn-secondary btn-small', type: 'button', on: { click: () => openDialog(alert) } }, 'Read more'));
  setHidden($('alertBanner'), false);
}

function openDialog(alert) {
  $('alertModalTitle').textContent = alert.title;
  $('alertModalText').replaceChildren(formatText(alert.message));
  $('alertModalHelplines').replaceChildren(...alert.helplines.map(helplineItem));
  openModal('alertModal');
}

function alreadyShown(alert) {
  const shown = shownByBrowser;
  shownByBrowser = null; // it answers for one reply only
  return shown !== null && Date.now() - shown.at < SAME_MESSAGE_MS && shown.type === alert.type
    && WORST_FIRST.indexOf(alert.level) >= WORST_FIRST.indexOf(shown.level);
}

// inChat: the chat already shows a serious alert as a reply, so there the dialog is only for the most urgent ones.
export function showAlert(alert, { inChat = false } = {}) {
  if (!isUrgent(alert)) return;
  const banner = store.get('alert');
  if (!(banner?.level === 'CRITICAL' && alert.level === 'HIGH')) {
    store.set('alert', alert);
    drawBanner(alert);
  }
  if (!alreadyShown(alert) && (alert.level === 'CRITICAL' || !inChat)) openDialog(alert);
}

export function clearAlert() {
  store.remove('alert');
  shownByBrowser = null;
  setHidden($('alertBanner'), true);
  closeModal('alertModal');
}

// Runs before anything is sent, and shows the alert at once. The server checks again, and its alert for the same message
// does not open a second dialog. A mood of 1 is the lowest there is, and a reason to ask as well.
export function checkBeforeSending(text, { inChat = false, mood = null } = {}) {
  let found = checkText(text);
  if (!found.detected && mood === 1) found = { ...possibleRisk('MOOD'), medical_caution: found.medical_caution };
  shownByBrowser = null;
  if (found.detected) {
    const alert = buildAlert(found);
    showAlert(alert, { inChat });
    if (alert.level === 'CRITICAL' || !inChat) shownByBrowser = { level: alert.level, type: alert.type, at: Date.now() };
  }
  return found;
}

// For a message that gets no answer from the server, so that the next alert is not mistaken for the same one.
export function noAnswerExpected() {
  shownByBrowser = null;
}

export function initAlerts() {
  $('alertBannerDismiss').addEventListener('click', clearAlert);
  window.addEventListener('mindcare:erased', clearAlert);
  const saved = store.get('alert');
  if (isUrgent(saved) && Array.isArray(saved.helplines)) drawBanner(saved);
}
