// "Get help now" screen: every helpline with its hours, and whether it is closed at this moment in India.
import { helplines } from './crisis.js';
import { openBreathing, openExercise } from './exercises.js';
import helplineFile from './helplines.json' with { type: 'json' };
import { $, el, helplineItem } from './ui.js';

const WEEK = ['monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday'];
const GROUNDING_EXERCISE = 'sensory_54321';

/** The weekday (0 = Monday) and the hour in India, wherever the person's device thinks it is. */
export function indiaTime(now = new Date()) {
  const parts = new Intl.DateTimeFormat('en-GB', { timeZone: 'Asia/Kolkata', weekday: 'long', hour: 'numeric', hourCycle: 'h23' }).formatToParts(now);
  const read = (type) => parts.find((part) => part.type === type).value;
  return { day: WEEK.indexOf(read('weekday').toLowerCase()), hour: Number(read('hour')) };
}

/** Reads "Monday to Saturday, 8 AM to 9 PM". Returns null for hours written in any other way. */
export function readHours(text) {
  const found = /^(\w+) to (\w+), (\d{1,2}) (AM|PM) to (\d{1,2}) (AM|PM)$/i.exec(text);
  if (!found) return null;
  const [, firstDay, lastDay, opens, opensHalf, closes, closesHalf] = found;
  const hour = (number, half) => (Number(number) % 12) + (half.toUpperCase() === 'PM' ? 12 : 0);
  const hours = {
    firstDay: WEEK.indexOf(firstDay.toLowerCase()), lastDay: WEEK.indexOf(lastDay.toLowerCase()),
    opens: hour(opens, opensHalf), closes: hour(closes, closesHalf) || 24,
  };
  return hours.firstDay >= 0 && hours.lastDay >= hours.firstDay && hours.closes > hours.opens ? hours : null;
}

/** "open", "closed", or "unknown" when the hours are not certain. */
export function openState(helpline, now = new Date()) {
  if (helpline.always_open) return 'open';
  const hours = readHours(helpline.hours);
  if (!hours) return 'unknown';
  const { day, hour } = indiaTime(now);
  return day >= hours.firstDay && day <= hours.lastDay && hour >= hours.opens && hour < hours.closes ? 'open' : 'closed';
}

function stateNote(helpline) {
  if (openState(helpline) !== 'closed') return null;
  return el('p', { class: 'note note-warn' }, 'Closed right now in India. Please call one of the 24-hour numbers instead.');
}

export function initSafety() {
  const states = helplines.map((helpline) => ({ helpline, place: el('div') }));
  $('helplineGrid').replaceChildren(...states.map(({ helpline, place }) => el('div', { class: 'card stack' },
    helplineItem(helpline), el('p', { class: 'small' }, helpline.description), place)));

  // Only the note is replaced, so that a call button keeps the keyboard focus.
  const update = () => states.forEach(({ helpline, place }) => place.replaceChildren(...[stateNote(helpline)].filter(Boolean)));
  update();
  window.setInterval(update, 60000);

  const abroad = helplineFile.international;
  $('internationalHelp').replaceChildren(el('div', { class: 'card stack' },
    el('p', { class: 'helpline-name' }, abroad.name), el('p', { class: 'small' }, abroad.description),
    el('p', {}, el('a', { href: abroad.url, target: '_blank', rel: 'noopener noreferrer' },
      'Open findahelpline.com (a different website, opens in a new tab)'))));

  $('safetyGrounding').addEventListener('click', () => openExercise(GROUNDING_EXERCISE));
  $('safetyBreathing').addEventListener('click', () => openBreathing());
}
