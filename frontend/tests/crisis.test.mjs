// Runs the shared example messages through the browser version of the crisis rules. Start with: npm test
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import { createCrisisChecker } from '../src/crisis-engine.js';
import { createWordModel } from '../src/crisis-words.js';

const read = (path) => JSON.parse(fs.readFileSync(new URL(path, import.meta.url), 'utf8'));
const checker = createCrisisChecker(read('../src/crisis-rules.json'), read('../src/helplines.json'), createWordModel(read('../src/crisis-words.json')));
const { cases } = read('../../tests/crisis_cases.json');

test('the browser gives the expected result for every example message', () => {
  const wrong = cases.filter((c) => {
    const r = checker.checkText(c.text);
    return r.level !== c.level || (c.category && r.category !== c.category) || (c.kind && r.kind !== c.kind);
  }).map((c) => `${c.text} -> ${JSON.stringify(checker.checkText(c.text))}`);
  assert.deepEqual(wrong, []);
});

test('every alert has a message and at least one helpline', () => {
  for (const c of cases.filter((x) => x.level !== 'SAFE')) {
    const alert = checker.buildAlert(checker.checkText(c.text));
    assert.ok(alert.message.length > 40 && alert.helplines.length > 0, c.text);
  }
  assert.equal(checker.buildAlert(checker.checkText('hello')), null);
});

test('odd input never breaks the check', () => {
  for (const odd of [null, undefined, '', '   ', 42, {}, 'a'.repeat(50000), '\ud83d\ude00', '((((', 'not '.repeat(400)]) assert.equal(checker.checkText(odd).level, 'SAFE');
});

test('phone numbers written by hand in the page are the ones in helplines.json', () => {
  const page = fs.readFileSync(new URL('../index.html', import.meta.url), 'utf8');
  const known = new Set(read('../src/helplines.json').helplines.map((h) => h.tel));
  const linked = [...page.matchAll(/href="tel:([^"]+)"/g)].map((m) => m[1]);
  assert.ok(linked.length > 0);
  assert.deepEqual(linked.filter((tel) => !known.has(tel)), []);
});

test('the word model only ever asks a careful question', () => {
  const always = createCrisisChecker(read('../src/crisis-rules.json'), read('../src/helplines.json'), { worrying: () => true });
  const found = always.checkText('some words the rules do not know');
  assert.deepEqual([found.level, found.kind, found.detected], ['CHECK_IN', 'WORDS', false]);
  assert.equal(always.checkText('I am not suicidal').level, 'SAFE');
});
