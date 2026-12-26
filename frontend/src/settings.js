// "Settings" screen: consent, microphone test, chat and person ids, downloading and deleting data, and which services are running.
import { api } from './api.js';
import { localDate, store } from './store.js';
import { $, confirmDialog, el, setHidden, toast } from './ui.js';

const CONSENT_ON = 'On: your chats, mood entries, questionnaires and notes are stored on the server, so that the app can answer and '
  + 'show them to you again.';
const CONSENT_OFF = 'Off: nothing new is stored, and the chat and the mood entries do not work. What was stored before stays until you delete '
  + 'it below. The helplines always work.';

const SERVICE_NAMES = {
  gateway: 'Main server',
  database: 'Storage',
  crisis: 'Safety check',
  language: 'Language reading',
  classifier: 'Mood estimate',
  replies: 'Replies and exercises',
  dashboard: 'Therapist page',
};

/** The rows of the service list. info is the answer of the server, or null when it did not answer. */
export function serviceRows(info) {
  return Object.entries(SERVICE_NAMES).map(([key, name]) => {
    if (!info) {
      return key === 'gateway' ? { name, state: 'bad', status: 'Not reachable', detail: '' }
        : { name, state: 'warn', status: 'Not known', detail: 'Only the main server can tell.' };
    }
    const service = info.services[key];
    if (!service) return { name, state: 'warn', status: 'Not known', detail: '' };
    return { name, state: service.online ? 'good' : 'bad', status: service.online ? 'Running' : 'Not reachable', detail: service.detail };
  });
}

export function microphoneProblem(error) {
  if (error.name === 'NotAllowedError') return 'The browser is not allowed to use the microphone. You can allow it in the browser\'s settings for this site.';
  if (error.name === 'NotFoundError') return 'No microphone was found on this device.';
  if (error.name === 'NotReadableError') return 'The microphone is being used by another program.';
  return 'The microphone could not be started.';
}

function say(kind, text) {
  $('settingsMessage').className = `note note-${kind}`;
  $('settingsMessage').textContent = text;
  setHidden($('settingsMessage'), !text);
}

function showStored() {
  const consent = store.get('consent') === true;
  $('settingsConsent').checked = consent;
  $('settingsConsentText').textContent = consent ? CONSENT_ON : CONSENT_OFF;
  $('settingsExternalAi').checked = store.get('externalAi') === true;
  $('settingsPersonId').textContent = store.get('personId') ?? 'None yet';
  $('settingsChatId').textContent = store.get('sessionId') ?? 'None yet';
  $('settingsNewChat').disabled = !api.signedIn();
}

let infoNumber = 0;

async function showServices() {
  const thisCall = ++infoNumber;
  $('serviceStatusRefresh').disabled = true;
  const info = await api.info().catch(() => null);
  if (thisCall !== infoNumber) return;
  $('serviceStatusRefresh').disabled = false;
  $('serviceStatusList').replaceChildren(...serviceRows(info).map((row) => el('li', { class: 'list-item' },
    el('strong', {}, row.name), ' ', el('span', { class: `pill pill-${row.state}` }, row.status),
    row.detail && row.detail !== row.status ? el('span', { class: 'small muted' }, ` ${row.detail}`) : null)));
  setHidden($('settingsExternalAiRow'), !info?.external_ai);
}

// ---------- Consent ----------

async function changeConsent() {
  const box = $('settingsConsent');
  const wanted = box.checked;
  box.disabled = true;
  try {
    if (api.signedIn()) await api.setConsent(wanted);
    else if (wanted) await api.start();
    else store.set('consent', false); // nothing is stored on the server yet
    say('info', wanted ? 'Consent is on.' : 'Consent is off. Nothing new will be stored.');
  } catch (error) {
    say('bad', `Your choice was not changed. ${error.message}`);
  }
  box.disabled = false;
  if (document.activeElement === document.body) box.focus(); // switching it off can lose the keyboard focus
  showStored();
}

// ---------- Microphone ----------

async function testMicrophone() {
  const result = $('settingsMicResult');
  if (!navigator.mediaDevices?.getUserMedia) {
    result.textContent = 'This browser does not offer the microphone here. It needs a secure address (https) or localhost.';
    return;
  }
  result.textContent = 'Your browser may ask for permission…';
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const tracks = stream.getTracks();
    const name = tracks[0]?.label;
    tracks.forEach((track) => track.stop());
    result.textContent = `The microphone can be used${name ? ` (${name})` : ''}. It has been switched off again and nothing was recorded.`;
  } catch (error) {
    result.textContent = microphoneProblem(error);
  }
}

// ---------- Chat, download, delete ----------

async function startNewChat() {
  $('settingsNewChat').disabled = true;
  try {
    await api.newChat();
    say('info', 'A new chat is open. The earlier one is still stored until you delete your data.');
  } catch (error) {
    say('bad', `No new chat was started. ${error.message}`);
  }
  showStored();
}

function download(name, data) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
  const link = el('a', { href: url, download: name });
  document.body.append(link);
  link.click();
  link.remove();
  // Large files are still being written after the click, so the address must not disappear at once.
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}

async function exportData() {
  if (!api.signedIn()) {
    say('info', 'There is nothing stored about you yet, so there is nothing to download.');
    return;
  }
  $('settingsExport').disabled = true;
  say('info', 'Collecting your data…');
  try {
    const data = await api.exportData();
    const waiting = store.get('pendingMoodLogs', []);
    download(`mindcare-my-data-${localDate()}.json`, waiting.length ? { ...data, mood_logs_only_on_this_device: waiting } : data);
    say('info', 'Your data was downloaded as a file. It is private and not protected by a password, so keep it somewhere safe.');
  } catch (error) {
    say('bad', `Nothing was downloaded. ${error.message}`);
  }
  $('settingsExport').disabled = false;
}

export function deleteProblem(error) {
  if (error.timedOut) return 'The server took too long to answer, so we cannot tell whether your data was deleted. Please try again.';
  if (error.offline) return 'The server could not be reached, so nothing was deleted. Your data is still there. Please try again later.';
  if (error.status === 401) return `${error.message} To clear what is kept in this browser, press the button once more.`;
  return `Nothing was deleted. ${error.message}`;
}

async function deleteData() {
  const onServer = api.mayHaveServerData();
  const sure = await confirmDialog({
    title: 'Delete all my data?',
    text: onServer
      ? 'This permanently deletes your chats, mood entries, questionnaires, journal and alerts from the server and from this browser. It cannot '
        + 'be undone. If you want to keep a copy, download your data first.'
      : 'This browser is not connected to any stored record on the server. This clears what is kept in this browser, and it cannot be undone.',
    confirmLabel: 'Delete everything',
    danger: true,
  });
  if (!sure) return;

  $('settingsDelete').disabled = true;
  try {
    if (onServer) await api.deleteData();
  } catch (error) {
    say('bad', deleteProblem(error));
    return;
  } finally {
    $('settingsDelete').disabled = false;
  }
  if (!onServer) {
    store.clear(); // after a deletion on the server, api.deleteData() has done this already
    window.dispatchEvent(new CustomEvent('mindcare:erased'));
  }
  say('info', '');
  showStored();
  document.querySelector('#mainNav [data-view="chatView"]').click(); // back to the start
  toast(onServer ? 'All your data was deleted from the server and from this browser.' : 'This browser was cleared.', 'success');
}

export function initSettings() {
  $('settingsConsent').addEventListener('change', changeConsent);
  $('settingsExternalAi').addEventListener('change', (event) => store.set('externalAi', event.target.checked));
  $('settingsMicTest').addEventListener('click', testMicrophone);
  $('settingsNewChat').addEventListener('click', startNewChat);
  $('settingsExport').addEventListener('click', exportData);
  $('settingsDelete').addEventListener('click', deleteData);
  $('serviceStatusRefresh').addEventListener('click', showServices);
  window.addEventListener('mindcare:view', (event) => {
    if (event.detail.view !== 'settingsView') return;
    say('info', '');
    showStored();
    showServices();
  });
  for (const type of ['mindcare:session', 'mindcare:consent', 'mindcare:signed-out']) window.addEventListener(type, showStored);
  say('info', '');
  showStored();
}
