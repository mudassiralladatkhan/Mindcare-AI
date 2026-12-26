// Dates for charts, and small line charts drawn as SVG. A chart only shows values it was given: a missing day stays a gap.
// Colours come from the classes in style.css.
import { el } from './ui.js';

const SVG = 'http://www.w3.org/2000/svg';
const DAY_MS = 86400000;
const MARGIN = { left: 34, right: 16, top: 12, bottom: 26 };

// ---------- Dates: "YYYY-MM-DD" is always the person's own calendar day ----------

/** The day as a whole number, so that days can be counted and compared. UTC is only used for counting. */
export function dayNumber(dateText) {
  const [, year, month, day] = /^(\d{4})-(\d{2})-(\d{2})/.exec(dateText ?? '') ?? [];
  return year ? Date.UTC(year, month - 1, day) / DAY_MS : NaN;
}

export function dayText(number) {
  return new Date(number * DAY_MS).toISOString().slice(0, 10);
}

/** "3 Dec", or "3 Dec 2026" with the year. */
export function dayLabel(dateText, withYear = false) {
  const number = dayNumber(dateText);
  if (Number.isNaN(number)) return 'Unknown date';
  const options = { day: 'numeric', month: 'short', timeZone: 'UTC', ...(withYear && { year: 'numeric' }) };
  return new Date(number * DAY_MS).toLocaleDateString('en-GB', options);
}

// ---------- Working out what to draw ----------

/** Sorts the points and drops those without a value or a readable date. 0 is a real value. */
export function knownPoints(points) {
  return points
    .map(({ date, value }) => ({ day: dayNumber(date), value }))
    .filter((p) => !Number.isNaN(p.day) && typeof p.value === 'number' && Number.isFinite(p.value))
    .sort((a, b) => a.day - b.day);
}

/** Splits points into runs of days that follow each other. Only points in the same run are joined by a line. */
export function runsOfDays(points) {
  const runs = [];
  for (const point of points) {
    const run = runs.at(-1);
    if (run && point.day - run.at(-1).day <= 1) run.push(point);
    else runs.push([point]);
  }
  return runs;
}

/** At most `most` dates for the axis, spread evenly, always with the first and the last day. */
export function axisDays(from, to, most) {
  const steps = Math.min(most - 1, to - from);
  if (steps < 1) return [from];
  return Array.from({ length: steps + 1 }, (_, i) => Math.round(from + ((to - from) * i) / steps));
}

/** One sentence that says what the line shows, for people who cannot see it. */
export function describePoints(name, points, format = String) {
  if (!points.length) return `${name}: nothing to show yet.`;
  const values = points.map((p) => p.value);
  const day = (p) => dayLabel(dayText(p.day));
  const [first, last] = [points[0], points.at(-1)];
  if (points.length === 1) return `${name}: ${format(first.value)} on ${day(first)}.`;
  return `${name}: ${points.length} values from ${day(first)} to ${day(last)}. Lowest ${format(Math.min(...values))}, `
    + `highest ${format(Math.max(...values))}, latest ${format(last.value)}.`;
}

// ---------- Drawing ----------

function svg(tag, attributes = {}, ...children) {
  const node = document.createElementNS(SVG, tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  node.append(...children);
  return node;
}

/** The same values as a table, which also works without seeing the picture. */
function valuesTable(name, points, format) {
  const rows = points.map((p) => el('tr', {}, el('td', {}, dayLabel(dayText(p.day), true)), el('td', {}, format(p.value))));
  return el('details', { class: 'small' },
    el('summary', {}, 'Show these values as a table'),
    el('div', { class: 'table-wrap' }, el('table', { class: 'table' },
      el('caption', { class: 'visually-hidden' }, name),
      el('thead', {}, el('tr', {}, el('th', { scope: 'col' }, 'Date'), el('th', { scope: 'col' }, 'Value'))),
      el('tbody', {}, rows))));
}

/**
 * Adds one chart to the container.
 * points: [{ date, value }], series: "series-a" | "series-b", min and max: ends of the scale, ticks: values with a grid line,
 * from and to: first and last date shown (default: those of the points),
 * daily: false joins all points, for things that are not measured every day, such as a questionnaire.
 */
export function addLineChart(container, { name, points, series = 'series-a', min, max, ticks, format = String, from, to, daily = true }) {
  const known = knownPoints(points);
  const chart = el('div', { class: 'chart' }, el('p', { class: 'chart-legend' }, name));
  container.append(chart);
  if (!known.length) {
    chart.append(el('p', { class: 'empty' }, 'Nothing to show yet.'));
    return;
  }

  const width = Math.max(260, container.clientWidth || 560);
  const height = 180;
  const first = from ? dayNumber(from) : known[0].day;
  const last = to ? dayNumber(to) : known.at(-1).day;
  const right = width - MARGIN.right;
  const bottom = height - MARGIN.bottom;
  const x = (day) => (first === last ? (MARGIN.left + right) / 2 : MARGIN.left + ((day - first) / (last - first)) * (right - MARGIN.left));
  const y = (value) => bottom - ((Math.min(max, Math.max(min, value)) - min) / (max - min)) * (bottom - MARGIN.top);

  const picture = svg('svg', { viewBox: `0 0 ${width} ${height}`, width: '100%', role: 'img', 'aria-label': describePoints(name, known, format) });
  for (const tick of ticks) {
    picture.append(
      svg('line', { class: 'chart-axis', x1: MARGIN.left, x2: right, y1: y(tick), y2: y(tick) }),
      svg('text', { class: 'chart-label', x: MARGIN.left - 6, y: y(tick) + 4, 'text-anchor': 'end' }, String(tick)),
    );
  }
  const days = axisDays(first, last, Math.max(2, Math.floor((right - MARGIN.left) / 80)));
  days.forEach((day, i) => {
    const anchor = days.length === 1 ? 'middle' : i === 0 ? 'start' : i === days.length - 1 ? 'end' : 'middle';
    picture.append(svg('text', { class: 'chart-label', x: x(day), y: height - 6, 'text-anchor': anchor }, dayLabel(dayText(day))));
  });
  for (const run of daily ? runsOfDays(known) : [known]) {
    if (run.length > 1) {
      picture.append(svg('polyline', { class: `chart-line ${series}`, fill: 'none', points: run.map((p) => `${x(p.day)},${y(p.value)}`).join(' ') }));
    }
  }
  for (const p of known) {
    const label = svg('title', {}, `${dayLabel(dayText(p.day), true)}: ${format(p.value)}`);
    // The larger, invisible circle makes the label easy to reach with a mouse or a finger.
    picture.append(svg('g', {}, label,
      svg('circle', { cx: x(p.day), cy: y(p.value), r: 12, fill: 'transparent' }),
      svg('circle', { class: `chart-dot ${series}`, cx: x(p.day), cy: y(p.value), r: 4 })));
  }
  chart.append(picture, valuesTable(name, known, format));
}
