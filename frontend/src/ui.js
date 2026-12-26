// Small building blocks for the page. Text always goes in as text, never as HTML, because it can come from people or servers.

export const $ = (id) => document.getElementById(id);

// el('button', { class: 'btn', type: 'button', on: { click: save } }, 'Save')
// Every property that is not listed below becomes an attribute. Children that are null, undefined or false are left out.
export function el(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props ?? {})) {
    if (value === null || value === undefined) continue;
    if (name === 'class') node.className = value;
    else if (name === 'text') node.textContent = value;
    else if (name === 'dataset') Object.assign(node.dataset, value);
    else if (name === 'on') for (const [event, handler] of Object.entries(value)) node.addEventListener(event, handler);
    else if (typeof value === 'boolean' && !name.startsWith('aria-')) node.toggleAttribute(name, value);
    else node.setAttribute(name, value);
  }
  node.append(...children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}

export function setHidden(node, hidden) {
  if (node) node.hidden = Boolean(hidden);
}

// ---------- Dialogs ----------

const CAN_FOCUS = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex="0"]';
const open = []; // the dialogs that are open, the front one last: { id, modal, onClose, before }
let pressedOn = null;

const front = () => open.at(-1);
const panelOf = (modal) => modal.querySelector('.modal-panel') ?? modal;

function onKeydown(event) {
  const { id, modal } = front();
  if (event.key === 'Escape') {
    event.preventDefault();
    closeModal(id);
  } else if (event.key === 'Tab') {
    keepFocusInside(event, modal);
  }
}

// Only the ends need help. Between them the browser moves the focus itself.
function keepFocusInside(event, modal) {
  const stops = [...modal.querySelectorAll(CAN_FOCUS)].filter((node) => node.getClientRects().length > 0);
  const at = stops.indexOf(document.activeElement);
  const onPanel = document.activeElement === panelOf(modal);
  const leaving = event.shiftKey ? at <= 0 : at === stops.length - 1 || (at === -1 && !onPanel);
  if (!leaving) return;
  event.preventDefault();
  (stops.at(event.shiftKey ? -1 : 0) ?? panelOf(modal)).focus();
}

function onPress(event) {
  pressedOn = event.target;
}

function onClick(event) {
  const { id, modal } = front();
  // Selecting text and letting go outside the dialog also ends in a click there, so the press has to start outside too.
  const outside = event.target === modal && pressedOn === modal;
  if (outside || (modal.contains(event.target) && event.target.closest('[data-close]'))) closeModal(id);
}

export function openModal(id, { onClose } = {}) {
  const modal = $(id);
  if (!modal) return;
  const at = open.findIndex((entry) => entry.id === id);
  // An open dialog that is asked for again just comes to the front.
  const entry = at === -1 ? { id, modal, onClose, before: document.activeElement } : open.splice(at, 1)[0];
  if (onClose) entry.onClose = onClose;
  if (!open.length) {
    document.addEventListener('keydown', onKeydown);
    document.addEventListener('pointerdown', onPress);
    document.addEventListener('click', onClick);
  }
  open.push(entry);
  open.forEach((other, i) => { other.modal.style.zIndex = String(1000 + i); });
  setHidden(modal, false);
  // The dialog as a whole takes the focus, not its first button, so that pressing Enter once too often does nothing.
  panelOf(modal).setAttribute('tabindex', '-1');
  panelOf(modal).focus();
}

export function closeModal(id) {
  const at = open.findIndex((entry) => entry.id === id);
  if (at === -1) return;
  const [{ modal, onClose, before }] = open.splice(at, 1);
  setHidden(modal, true);
  if (!open.length) {
    document.removeEventListener('keydown', onKeydown);
    document.removeEventListener('pointerdown', onPress);
    document.removeEventListener('click', onClick);
    if (before?.isConnected) before.focus();
  } else if (!front().modal.contains(document.activeElement)) {
    // Another dialog was behind this one. It is in front now, so the focus belongs there.
    (front().modal.contains(before) ? before : panelOf(front().modal)).focus();
  }
  onClose?.();
}

// Resolves to true only when the person pressed the confirm button.
export function confirmDialog({ title, text, confirmLabel = 'Yes', danger = false }) {
  closeModal('confirmModal'); // an earlier question that is still open counts as "no"
  return new Promise((resolve) => {
    let answer = false;
    $('confirmTitle').textContent = title;
    $('confirmText').textContent = text;
    $('confirmYes').textContent = confirmLabel;
    $('confirmYes').className = `btn ${danger ? 'btn-danger' : 'btn-primary'}`;
    $('confirmYes').onclick = () => {
      answer = true;
      closeModal('confirmModal');
    };
    $('confirmNo').onclick = () => closeModal('confirmModal');
    openModal('confirmModal', { onClose: () => resolve(answer) });
  });
}

const TOAST_MS = { info: 6000, success: 6000, error: 10000 };

export function toast(text, kind = 'info') {
  const node = el('div', { class: `toast toast-${kind}` }, text);
  $('toasts').append(node);
  setTimeout(() => node.remove(), TOAST_MS[kind]);
}

// ---------- Text ----------

function withBold(line) {
  // "a **b** c" splits into a, b, c: every second part is bold. A lone ** stays as it is.
  return line.split(/\*\*(.+?)\*\*/).map((part, i) => (i % 2 ? el('strong', {}, part) : part)).filter((part) => part !== '');
}

// Paragraphs, line breaks, lists of lines that start with "• ", and **bold**. Everything else stays plain text.
export function formatText(text) {
  const out = document.createDocumentFragment();
  for (const block of String(text ?? '').replace(/\r\n?/g, '\n').split(/\n\s*\n/)) {
    let current = null;
    for (const line of block.split('\n').map((l) => l.trim()).filter(Boolean)) {
      const isItem = line.startsWith('• ');
      if (!current || (current.tagName === 'UL') !== isItem) {
        current = el(isItem ? 'ul' : 'p');
        out.append(current);
      } else if (!isItem) {
        current.append(el('br'));
      }
      if (isItem) current.append(el('li', {}, withBold(line.slice(2).trim())));
      else current.append(...withBold(line));
    }
  }
  return out;
}

const callAddress = (number) => `tel:${String(number).replace(/[^\d+]/g, '')}`;

export function callButton(helpline, className = 'helpline-call') {
  return el('a', { class: className, href: callAddress(helpline.tel ?? helpline.number) }, `Call ${helpline.number}`,
    el('span', { class: 'visually-hidden' }, `, ${helpline.name}`));
}

export function helplineItem(helpline) {
  return el('div', { class: 'helpline' },
    el('div', {},
      el('p', { class: 'helpline-name' }, helpline.name),
      el('p', { class: 'helpline-hours' }, helpline.hours),
      helpline.alternative ? el('p', { class: 'helpline-hours' }, 'Or call ',
        el('a', { href: callAddress(helpline.alternative) }, helpline.alternative)) : null),
    callButton(helpline));
}

// ---------- Dates ----------

function toDate(value) {
  if (value instanceof Date) return value;
  const day = /^(\d{4})-(\d\d)-(\d\d)$/.exec(value);
  // A plain calendar day belongs to the person's own time zone. new Date('2026-12-24') would mean midnight in London.
  return day ? new Date(Number(day[1]), Number(day[2]) - 1, Number(day[3])) : new Date(value);
}

function show(value, options) {
  const date = value ? toDate(value) : null;
  return date && !Number.isNaN(date.getTime()) ? new Intl.DateTimeFormat('en-IN', options).format(date) : '–';
}

export const formatDate = (value) => show(value, { day: 'numeric', month: 'short', year: 'numeric' });
export const formatTime = (value) => show(value, { hour: 'numeric', minute: '2-digit' });
