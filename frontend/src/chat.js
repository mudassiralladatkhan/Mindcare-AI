// The chat: consent, writing, sending, drawing replies, and what happens when no reply comes.
// Nothing here pretends to be a reply. When the server cannot answer, the page says so and keeps what was written.
import { checkBeforeSending, noAnswerExpected, showAlert } from './alerts.js';
import { api as realApi } from './api.js';
import { buildAlert, medicalCautionText } from './crisis.js';
import { openBreathing, openExercise } from './exercises.js';
import { showReply } from './insights.js';
import { showView } from './main.js';
import { store } from './store.js';
import { $, confirmDialog, el, formatText, formatTime, helplineItem, setHidden, toast } from './ui.js';
import { ChatMicrophone } from './voice.js';

const MAX_LETTERS = 5000;
const TALLEST_BOX = 240; // pixels

// ---------- The mood check-in ----------

const EMPTY_MOOD = { score: null, energy: null, concern: null };

// What goes to the server, or null. A number the person did not choose is never made up for them.
export function moodToSend({ score, energy, concern }) {
  return score === null ? null : { mood_score: score, energy_level: energy, primary_concern: concern };
}

// The server stores a mood without words under the same sentence.
export function describeMood(mood) {
  return `Mood check-in: ${mood.mood_score} out of 10${mood.energy_level ? `, ${mood.energy_level.toLowerCase()} energy` : ''}`
    + `${mood.primary_concern ? `. On my mind: ${mood.primary_concern}` : ''}`;
}

function moodSummary(mood) {
  const { score, energy, concern } = mood;
  if (score === null && !energy && !concern) return 'No mood added';
  if (score === null) return 'Not added yet: please also choose a mood from 1 to 10';
  const parts = [`mood ${score} out of 10`, energy && `${energy.toLowerCase()} energy`, concern && `about: ${concern.toLowerCase()}`];
  return `Goes with your next message: ${parts.filter(Boolean).join(', ')}`;
}

// ---------- Drawing ----------

const message = (side, time, ...content) => el('div', { class: `message message-${side}` }, ...content,
  time ? el('p', { class: 'message-time' }, formatTime(time)) : null);

const personMessage = (text, time) => message('user', time, el('div', { class: 'bubble' }, text));

const helplineCard = (alert) => el('div', { class: 'alert-card' },
  el('p', { class: 'reply-title' }, 'You can call now'), alert.helplines.map(helplineItem));

function exerciseCard(exercise) {
  const isBreathing = exercise.id === 'physiological_sigh'; // the quick guide shows only this one
  return el('div', { class: 'exercise-card' },
    el('p', { class: 'reply-title' }, `Something to try: ${exercise.title}`),
    exercise.framework ? el('span', { class: 'tag' }, exercise.framework) : null,
    el('ol', { class: 'exercise-steps' }, (exercise.steps ?? []).map((step) => el('li', {}, step))),
    exercise.caution ? el('p', { class: 'note note-warn' }, exercise.caution) : null,
    exercise.reflection_prompt ? el('p', {}, `Afterwards, you could ask yourself: ${exercise.reflection_prompt}`) : null,
    el('button', { class: 'btn btn-secondary btn-small', type: 'button', on: { click: () => (isBreathing ? openBreathing() : openExercise(exercise)) } },
      isBreathing ? 'Open the breathing guide' : 'Open this exercise'));
}

function videoCard(video) {
  const safe = /^https:\/\//i.test(video.url ?? '');
  return el('div', { class: 'video-card' },
    el('p', { class: 'reply-title' }, 'A video, if you like'),
    safe ? el('a', { href: video.url, target: '_blank', rel: 'noopener noreferrer' }, video.title, ' (opens another website)') : el('p', {}, video.title),
    el('p', { class: 'muted small' }, [video.channel, video.topic].filter(Boolean).join(', ')),
    video.note ? el('p', { class: 'small' }, video.note) : null);
}

// reply is a chat answer from the server. During an alert the helplines are the only thing offered.
export function replyMessage(reply) {
  const plan = reply.treatment_plan ?? {};
  // Without a chat to save it in, the server's own note already says that nothing was saved.
  const lost = reply.saved === false && reply.session_id;
  const calm = !reply.alert && !reply.crisis_flag;
  return message('bot', reply.processed_at,
    el('p', { class: 'reply-title' }, 'MindCare AI, automatic reply'),
    el('div', { class: 'bubble' }, formatText(reply.bot_response)),
    reply.alert ? helplineCard(reply.alert) : null,
    reply.note ? el('div', { class: 'message-note' }, formatText(reply.note)) : null,
    lost ? el('p', { class: 'message-note' }, 'This message and the reply could not be saved, so they will be gone after you reload the page.') : null,
    calm && plan.exercise?.title ? exerciseCard(plan.exercise) : null,
    calm && plan.recommended_video?.title ? videoCard(plan.recommended_video) : null);
}

// What the browser's own check has to say when the server cannot say it. Returns the parts of a message, or nothing.
function localAdvice(found) {
  const alert = buildAlert(found);
  if (found.detected) showReply({ alert }); // the side panel must not go on with older guesses
  const texts = [alert?.message, found.medical_caution ? medicalCautionText : null].filter(Boolean);
  return [
    texts.length ? el('div', { class: 'bubble' }, texts.map(formatText)) : null,
    alert ? helplineCard(alert) : null,
  ].filter(Boolean);
}

// ---------- Words for the box, from other screens ----------

function resizeBox() {
  const box = $('chatInput');
  box.style.height = 'auto';
  box.style.height = `${Math.min(box.scrollHeight, TALLEST_BOX)}px`;
}

// Adds words to the message box and puts the cursor behind them. It never sends anything.
export function putInChat(text) {
  showView('chatView'); // first, because a hidden box cannot grow or take the cursor
  const box = $('chatInput');
  box.value = [box.value.trimEnd(), text].filter(Boolean).join('\n').slice(0, MAX_LETTERS);
  box.dispatchEvent(new Event('input', { bubbles: true }));
  box.focus();
  box.setSelectionRange(box.value.length, box.value.length);
}

// ---------- The conversation ----------

export function initChat({ api = realApi } = {}) {
  const input = $('chatInput');
  const log = $('chatMessages');
  let microphone = null;

  let mood = { ...EMPTY_MOOD };
  let current = null;       // the message that is waiting for its reply
  let restored = false;     // the saved chat has been drawn, or there is none
  let restoring = null;
  let savedCount = 0;       // how many messages of this chat the server has, as far as we know
  let checkedText = null;   // already checked while waiting, so that pressing Enter again does not repeat the alert
  let browserAdvice = null; // the message shown when something was found but nothing could be sent
  let notNow = false;

  const mayChat = () => api.signedIn() && store.get('consent') === true;

  function say(text) {
    $('chatNotice').textContent = text;
  }

  function changed() {
    setHidden($('chatWelcome'), log.childElementCount > 0);
    log.scrollTop = log.scrollHeight;
  }

  function draw(node) {
    log.append(node);
    changed();
    return node;
  }

  function setCurrent(turn) {
    current = turn;
    checkedText = null;
    $('chatSend').disabled = turn !== null;
    setHidden($('typingIndicator'), turn === null);
  }

  function emptyScreen() {
    log.replaceChildren();
    browserAdvice = null;
    savedCount = 0;
    say('');
    changed();
  }

  // ---------- Consent ----------

  function drawConsent() {
    setHidden($('consentCard'), mayChat() || notNow);
  }

  function askForConsent() {
    notNow = false;
    drawConsent();
    $('consentCard').scrollIntoView?.({ block: 'nearest' });
  }

  async function agree() {
    $('consentAgree').disabled = true;
    $('consentMessage').textContent = 'One moment…';
    try {
      const askedAboutAi = !$('consentExternalAiRow').hidden;
      if (api.signedIn()) {
        // The record may be gone on the server. Then a new one is started.
        await api.setConsent(true).catch((error) => (error.status === 401 ? api.start() : Promise.reject(error)));
      } else {
        await api.start();
      }
      if (askedAboutAi) store.set('externalAi', $('consentExternalAi').checked);
      $('consentMessage').textContent = '';
      say(input.value.trim() ? 'Thank you. Your text is still in the box. Press Send when you are ready.' : 'Thank you. You can start writing.');
      input.focus();
    } catch (error) {
      $('consentMessage').textContent = `Nothing was stored. ${error.message} Please try again in a moment.`;
    } finally {
      $('consentAgree').disabled = false;
      drawConsent();
    }
  }

  function later() {
    if (!api.signedIn()) store.set('consent', false);
    notNow = true;
    drawConsent();
    say('You can look around first. Before the chat can answer, it will ask you again.');
  }

  async function askAboutExternalAi() {
    if (mayChat()) return;
    const info = await api.info().catch(() => null);
    setHidden($('consentExternalAiRow'), !info?.external_ai);
  }

  // ---------- The saved chat ----------

  function savedMessage(saved) {
    if (saved.sender === 'patient') return personMessage(saved.content, saved.created_at);
    return replyMessage({ ...saved.details, bot_response: saved.content, processed_at: saved.created_at });
  }

  function restore() {
    if (restored || !api.signedIn()) return Promise.resolve();
    restoring ??= drawSavedChat().finally(() => { restoring = null; });
    return restoring;
  }

  async function drawSavedChat() {
    let session;
    try {
      session = await api.load();
    } catch (error) {
      if (error.status !== 401) say('Your earlier messages could not be loaded. They will appear when the server answers again.');
      return;
    }
    if (restored) return; // a new chat was started in the meantime
    restored = true;
    savedCount = session.messages.length;
    log.setAttribute('aria-busy', 'true'); // old messages are not read out
    log.prepend(...session.messages.map(savedMessage)); // above anything that was written while waiting
    log.removeAttribute('aria-busy');
    say('');
    changed();
    drawConsent();
    const last = session.messages.findLast((m) => m.sender === 'bot' && m.details);
    if (last) showReply({ ...last.details, bot_response: last.content });
    window.dispatchEvent(new CustomEvent('mindcare:session', { detail: { reason: 'restored' } }));
  }

  // The answer to this message, if the server did receive it and only the way back failed.
  async function lateReply(turn) {
    const { messages } = await api.load();
    const [mine, reply] = messages.slice(-2);
    const plain = (text) => text.replace(/\s+/g, ' ').trim();
    if (messages.length <= savedCount || mine?.sender !== 'patient' || reply?.sender !== 'bot' || plain(mine.content) !== plain(turn.shown)) return null;
    savedCount = messages.length - 2;
    return { ...reply.details, bot_response: reply.content, processed_at: reply.created_at, saved: true };
  }

  // ---------- Sending ----------

  function submit() {
    const text = input.value.trim();
    const chosenMood = moodToSend(mood);
    if (current) {
      if (text && text !== checkedText) {
        checkedText = text;
        checkBeforeSending(text, { inChat: true });
      }
      if (text) say('One moment. Your last message is still being answered. What you wrote stays in the box.');
      return;
    }
    if (!text && !chosenMood) {
      say(mood.energy || mood.concern ? 'Please also choose a mood from 1 to 10, or write something.' : 'Please write something first.');
      input.focus();
      return;
    }

    // Always first, before anything is sent and before consent is looked at.
    const found = checkBeforeSending(text, { inChat: true, mood: chosenMood?.mood_score });
    browserAdvice?.remove();
    browserAdvice = null;
    if (!mayChat()) {
      noAnswerExpected();
      const advice = localAdvice(found);
      if (advice.length) browserAdvice = draw(message('bot', null, el('p', { class: 'reply-title' }, 'From the safety check in your browser'), ...advice));
      askForConsent();
      say('Nothing was sent. Please read “Before you start” first. What you wrote is still in the box.');
      return;
    }

    const shown = text || describeMood(chosenMood);
    const turn = { text, shown, found, payload: { message: text, voice: microphone?.takeResult(text) ?? null, mood: chosenMood }, inDoubt: false };
    turn.node = draw(personMessage(shown, new Date()));
    input.value = '';
    resizeBox();
    if (chosenMood) clearMood();
    say('');
    deliver(turn);
  }

  async function deliver(turn) {
    setCurrent(turn);
    let reply = null;
    let problem = null;
    try {
      await restore();
      if (turn.inDoubt) reply = await lateReply(turn); // so that trying again never sends the same message twice
      reply ??= await api.chat(turn.payload);
      restored = true;
    } catch (error) {
      problem = error;
      if (error.timedOut) reply = await lateReply(turn).catch(() => null);
    }

    if (reply?.alert) showAlert(reply.alert, { inChat: true });
    if (current !== turn) return; // a new chat was started, or everything was erased
    if (!reply) await explain(turn, problem);
    if (current !== turn) return;
    const lostFocus = document.activeElement === document.body; // a button that is switched off can lose it
    setCurrent(null);
    if (lostFocus) $('chatSend').focus({ preventScroll: true });

    if (reply) {
      if (reply.saved) savedCount += 2;
      const node = draw(replyMessage(reply));
      // Start at the first words of the reply. The cards below it can be taller than the screen.
      log.scrollTop += (node.getBoundingClientRect?.().top ?? 0) - (log.getBoundingClientRect?.().top ?? 0);
      window.dispatchEvent(new CustomEvent('mindcare:reply', { detail: { response: reply } }));
    }
  }

  async function explain(turn, error) {
    noAnswerExpected();
    // Refused: find out whether the agreement was withdrawn, or the chat was closed somewhere else.
    if (error.status === 403) await api.load().catch(() => {});
    if (!mayChat()) {
      turn.node.remove();
      input.value = [turn.text, input.value].filter(Boolean).join('\n').slice(0, MAX_LETTERS);
      resizeBox();
      changed();
      askForConsent();
      say('Your message was not sent, because this chat needs your agreement first. What you wrote is back in the box.');
      return;
    }
    turn.inDoubt = Boolean(error.offline);
    const reason = error.timedOut ? 'No reply came. The server took too long, and we can\'t tell whether it received your message.'
      : error.offline ? 'Your message was not sent. We can\'t reach the MindCare server right now.'
        : `No reply came. ${error.message ?? ''}`;
    const danger = localAdvice(turn.found);
    const box = message('bot', null, el('div', { class: 'note note-warn' },
      el('p', {}, reason),
      el('p', { class: 'small' }, 'What you wrote is still here, on this page only. If you need someone now, “Get help now” at the top always works.'),
      el('button', { class: 'btn btn-secondary btn-small', type: 'button', on: { click: () => tryAgain(turn, box) } }, 'Try again')), ...danger);
    draw(box);
  }

  function tryAgain(turn, box) {
    if (current) {
      say('One moment. Another message is still being answered.');
      return;
    }
    box.remove();
    draw(turn.node); // it is sent now, so it belongs at the end
    say('');
    deliver(turn);
  }

  // ---------- New chat ----------

  async function startNewChat() {
    if (!mayChat()) {
      askForConsent();
      return;
    }
    if (log.childElementCount && !await confirmDialog({
      title: 'Start a new chat?',
      text: 'This chat will be closed and you will not see it here again. It stays in your stored data until you delete it under Settings.',
      confirmLabel: 'Start a new chat',
    })) return;
    try {
      await api.newChat(); // the screen is emptied by the event below, which also covers the button in Settings
    } catch (error) {
      toast(`No new chat was started. ${error.message}`, 'error');
    }
  }

  function onSession(event) {
    const { reason } = event.detail ?? {};
    if (reason === 'restored') return;
    restored = true;
    if (reason !== 'started') {
      setCurrent(null);
      emptyScreen();
    }
    savedCount = 0;
    drawConsent();
  }

  function onSignedOut() {
    // A message on its way is not forgotten: deliver() puts its text back in the box.
    restored = false;
    emptyScreen();
    notNow = false;
    drawConsent();
    say('Your earlier sign-in is no longer valid, so please start again.');
  }

  function onErased() {
    setCurrent(null);
    input.value = '';
    resizeBox();
    clearMood();
    onSignedOut();
    say('');
  }

  // ---------- Mood ----------

  function drawMood() {
    const { score, energy, concern } = mood;
    $('moodValue').textContent = score === null ? 'Not chosen yet' : `${score} out of 10`;
    if (score === null) $('moodSlider').value = ''; // back to the middle
    for (const [group, value] of [['moodEnergy', energy], ['moodConcern', concern]]) {
      for (const button of $(group).querySelectorAll('[data-value]')) button.setAttribute('aria-pressed', String(button.dataset.value === value));
    }
    $('moodSummary').textContent = moodSummary(mood);
  }

  function setMood(part) {
    mood = { ...mood, ...part };
    drawMood();
  }

  function clearMood() {
    setMood(EMPTY_MOOD);
  }

  function initMood() {
    $('moodToggle').addEventListener('click', () => {
      const opening = $('moodDrawer').hidden;
      setHidden($('moodDrawer'), !opening);
      $('moodToggle').setAttribute('aria-expanded', String(opening));
    });
    const chooseScore = () => setMood({ score: Number($('moodSlider').value) });
    $('moodSlider').addEventListener('input', chooseScore);
    $('moodSlider').addEventListener('pointerup', chooseScore); // choosing the middle does not move the slider
    $('moodSlider').addEventListener('keydown', (event) => { if (event.key === 'Enter' || event.key === ' ') chooseScore(); });
    for (const [group, part] of [['moodEnergy', 'energy'], ['moodConcern', 'concern']]) {
      $(group).addEventListener('click', (event) => {
        const value = event.target.closest('[data-value]')?.dataset.value;
        if (value) setMood({ [part]: mood[part] === value ? null : value }); // pressing it again takes it back
      });
    }
    $('moodClear').addEventListener('click', clearMood);
    drawMood();
  }

  // ---------- Start ----------

  $('chatForm').addEventListener('submit', (event) => {
    event.preventDefault();
    submit();
  });
  input.addEventListener('keydown', (event) => {
    // While a word is being composed (Hindi, Tamil and many others), Enter only confirms that word.
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    if (!event.repeat) submit();
  });
  input.addEventListener('input', () => {
    resizeBox();
    if (input.value.length >= MAX_LETTERS) say(`This is the longest a message can be (${MAX_LETTERS} letters). You can send the rest in another one.`);
  });
  $('consentAgree').addEventListener('click', agree);
  $('consentLater').addEventListener('click', later);
  $('newChat').addEventListener('click', startNewChat);
  window.addEventListener('mindcare:session', onSession);
  window.addEventListener('mindcare:consent', () => { notNow = false; drawConsent(); });
  window.addEventListener('mindcare:signed-out', onSignedOut);
  window.addEventListener('mindcare:erased', onErased);
  window.addEventListener('mindcare:online', () => { restore(); askAboutExternalAi(); });

  try {
    microphone = new ChatMicrophone();
  } catch (error) {
    console.error('The microphone button could not be set up:', error);
    setHidden($('chatMic'), true); // typing still works
  }
  initMood();
  drawConsent();
  changed();
  askAboutExternalAi();
  return restore();
}
