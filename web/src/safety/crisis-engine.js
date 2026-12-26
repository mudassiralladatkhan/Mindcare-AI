// Crisis detection for the web page. It keeps working when the server is off.
//
// This does the same job, step by step, as services/shared/crisis_rules.py. Change both together:
// tests/crisis_cases.json is run against each of them. The rules themselves are data, in crisis-rules.json,
// which is a copy of services/shared/crisis_rules.json.

const MAX_LENGTH = 20000;
const MAX_CONTEXTS = 60; // different matches judged per rule; only a very long and repetitive message has more
const WINDOW = 200; // characters of context read on each side of a match
const PRIORITY = {
  'OVERDOSE/CRITICAL': 0, 'SELF/CRITICAL': 1, 'MEDICAL/CRITICAL': 2, 'THIRD_PARTY/CRITICAL': 3,
  'OVERDOSE/HIGH': 4, 'SELF/HIGH': 5, 'MEDICAL/HIGH': 6, 'THIRD_PARTY/HIGH': 7,
};
const LEVELS = ['CRITICAL', 'HIGH', 'CHECK_IN', 'SAFE'];
const WORD_LISTS = ['deny_before', 'deny_after', 'asked', 'answered_no', 'not_a_denial', 'not_a_denial_after', 'negator',
  'taken_back', 'clause_end', 'sentence_end', 'contrast', 'ambivalent_cue', 'used_to', 'past', 'recovered', 'present',
  'present_verb', 'info', 'personal', 'first_person', 'third_person'];

export function createCrisisChecker(rules, helplineFile, wordModel = null) {
  // {NAME} in a pattern stands for a word list, which may use other lists.
  const expand = (source) => source.replace(/\{([A-Z_]+)\}/g, (_, name) => expand(rules.lists[name]));
  const all = (source) => new RegExp(expand(source), 'g');
  const one = (source) => new RegExp(expand(source));
  const replacements = (list) => list.map(([from, to, needed]) => [all(from), to.replace(/\\(\d)/g, '$$$1'), needed]);
  const clean = replacements(rules.clean);
  const rewrite = replacements(rules.rewrite);
  const letters = new Map(Object.entries(rules.letters));
  const spelling = new Map(Object.entries(rules.spelling).flatMap(([word, variants]) => variants.split(' ').map((v) => [v, word])));
  const phrases = new Map(Object.entries(rules.phrases).flatMap(([phrase, variants]) => variants.map((v) => [v, phrase])));
  const anyPhrase = all(`\\b(?:${[...phrases.keys()].sort((a, b) => b.length - a.length || (a < b ? -1 : 1)).join('|')})\\b`);
  const words = Object.fromEntries(WORD_LISTS.map((name) => [name, one(rules[name])]));
  const everyWord = Object.fromEntries(WORD_LISTS.map((name) => [name, all(rules[name])]));
  const patterns = rules.patterns.map((p) => ({
    ...p,
    regex: all(p.regex),
    unlessBefore: p.unless_before && one(p.unless_before),
    unlessAfter: p.unless_after && one(p.unless_after),
    unless: p.unless && one(p.unless),
    requires: p.requires && one(p.requires),
  }));
  const helplines = Object.fromEntries(helplineFile.helplines.map((h) => [h.id, h]));

  // Lower-case the text, write Hindi in Latin letters, and give every spelling or short form of a word one form.
  function normalise(text) {
    let out = Array.from(String(text ?? '')).slice(0, MAX_LENGTH).join('').normalize('NFKC').toLowerCase();
    out = Array.from(out, (c) => letters.get(c) ?? c).join('');
    for (const [from, to, needed] of clean) if (hasAny(needed, out)) out = out.replace(from, to);
    out = out.replace(/[a-z0-9]+/g, (w) => spelling.get(w) ?? w);
    out = out.replace(/ +/g, ' ').replace(anyPhrase, (v) => phrases.get(v));
    for (const [from, to, needed] of rewrite) if (hasAny(needed, out)) out = out.replace(from, to);
    return out.trim();
  }

  const hasAny = (needed, text) => !needed?.length || needed.some((word) => text.includes(word));

  function lastEnd(name, text) {
    let end = 0;
    for (const m of text.matchAll(everyWord[name])) end = m.index + m[0].length;
    return end;
  }

  // True when the closest person mentioned before the phrase, after the last comma, is not the writer.
  function isAboutSomeoneElse(sentenceStart, matched) {
    if (words.first_person.test(matched)) return false;
    const lead = sentenceStart.slice(sentenceStart.lastIndexOf(',') + 1);
    return lastEnd('third_person', lead) > lastEnd('first_person', lead);
  }

  // True when the writer denies the phrase ("I am not suicidal"), but not for double negatives or "why not".
  function isDenied(before, after) {
    if (words.not_a_denial_after.test(after)) return false;
    if (words.deny_after.test(after) || (words.answered_no.test(after) && words.asked.test(before.slice(-60) + after.slice(0, 1)))) return true;
    const recent = before.slice(-160);
    const found = words.deny_before.exec(recent);
    if (!found || words.not_a_denial.test(recent.slice(-60))) return false;
    const lead = recent.slice(0, found.index);
    return !words.negator.test(lead.slice(lastEnd('clause_end', lead)));
  }

  // True when the phrase describes a time that is over ("I used to", "last year", "I am fine now").
  function isPast(lead, matched, sentence) {
    if (words.present.test(sentence.replace(everyWord.recovered, ' '))) return false;
    if (words.used_to.test(lead.slice(-60))) return true;
    if (words.present_verb.test(lead.slice(-25) + matched)) return false;
    return words.past.test(sentence) || words.recovered.test(sentence);
  }

  function judge(p, text, start, end) {
    const matched = text.slice(start, end);
    const before = text.slice(Math.max(0, start - WINDOW), start);
    const after = text.slice(end, end + WINDOW);
    if (p.unlessBefore?.test(before.slice(-80)) || p.unlessAfter?.test(after.slice(0, 80))) return null;
    const lead = before.slice(lastEnd('sentence_end', before));
    const stop = after.search(words.sentence_end);
    const sentence = lead + matched + (stop === -1 ? after : after.slice(0, stop));
    if (p.unless?.test(sentence)) return null;
    if (p.info && words.info.test(sentence) && !words.personal.test(`${lead}|${matched}`)) return null;

    let hit = { level: p.level, category: p.category, kind: p.kind, matched: matched.trim(), span: [start, end] };
    if (p.other_subject && isAboutSomeoneElse(lead, matched)) {
      hit.category = 'THIRD_PARTY';
      if (p.kind !== 'OVERDOSE') hit = { ...hit, level: 'HIGH', kind: 'THIRD_PARTY_REPORT' };
    }
    const isOther = hit.category === 'THIRD_PARTY';

    if (p.negatable !== false && isDenied(before, after)) {
      const unsure = { ...hit, level: 'HIGH', kind: isOther ? 'THIRD_PARTY_REPORT' : 'AMBIVALENT' };
      if (words.taken_back.test(`${before}|${after}`)) return unsure;
      const contrast = words.contrast.exec(after.slice(0, 220));
      if (!contrast) return { ...hit, level: 'SAFE', kind: 'DENIED' };
      if (words.ambivalent_cue.test(after.slice(contrast.index + contrast[0].length, 220))) return unsure;
      return { ...hit, level: 'CHECK_IN', kind: 'DENIED' };
    }
    if (['CRITICAL', 'HIGH'].includes(hit.level) && p.can_be_past !== false && isPast(lead, matched, sentence)) {
      if (hit.category === 'MEDICAL') return null;
      return { ...hit, level: 'CHECK_IN', kind: isOther ? 'THIRD_PARTY_PAST' : 'PAST' };
    }
    return hit;
  }

  // Every meaning found for one rule. The first full-strength match is enough, and repeats are read once.
  function find(p, text) {
    const hits = [];
    const seen = new Set();
    if (!hasAny(p.needs, text) || (p.requires && !p.requires.test(text))) return hits;
    for (const m of text.matchAll(p.regex)) {
      const start = m.index + 1; // every rule starts with the space before a word
      const end = m.index + m[0].length;
      const context = `${text.slice(Math.max(0, start - WINDOW), start)}|${text.slice(start, end + WINDOW)}`;
      if (seen.has(context)) continue;
      seen.add(context);
      const hit = judge(p, text, start, end);
      if (hit) hits.push(hit);
      if (seen.size >= MAX_CONTEXTS || (hit && p.category !== 'BEREAVEMENT' && hit.level === p.level && hit.category === p.category)) break;
    }
    return hits;
  }

  const result = (r = {}) => {
    const full = { level: 'SAFE', category: null, kind: null, matched: null, denied: false, also_third_party: false, medical_caution: false, ...r };
    return { ...full, detected: full.level === 'CRITICAL' || full.level === 'HIGH' };
  };

  const urgency = (r) => LEVELS.indexOf(r.level) * 100 + (PRIORITY[`${r.category}/${r.level}`] ?? 99);

  function checkText(text) {
    const found = check(text);
    const message = String(text ?? '');
    if (!/[\r\n]/.test(message.trim())) return found;
    // A line break can end a sentence or fall in the middle of one ("I want to kill / myself"). Read it both ways.
    const joined = check(message.replace(/[\r\n]+/g, ' '));
    const worst = urgency(joined) < urgency(found) ? joined : found;
    return { ...worst, medical_caution: found.medical_caution || joined.medical_caution };
  }

  function check(text) {
    const message = ` ${normalise(text)}`;
    if (message === ' ') return result();
    let hits = patterns.flatMap((p) => find(p, message));

    // "My uncle died by suicide" is grief, not a report that he is in danger now.
    const grief = hits.filter((h) => h.category === 'BEREAVEMENT').map((h) => h.span);
    hits = hits.filter((h) => ['BEREAVEMENT', 'MEDICAL'].includes(h.category) || !grief.some(([a, b]) => a < h.span[1] && h.span[0] < b));

    const medical_caution = hits.some((h) => h.kind === 'MEDICAL_CAUTION');
    const denied = hits.some((h) => h.kind === 'DENIED');
    const rank = (h) => PRIORITY[`${h.category}/${h.level}`];
    const urgent = hits.filter((h) => rank(h) !== undefined).sort((a, b) => rank(a) - rank(b));
    if (urgent.length) {
      const { level, category, kind, matched } = urgent[0];
      const also_third_party = category !== 'THIRD_PARTY' && urgent.some((h) => h.category === 'THIRD_PARTY');
      return result({ level, category, kind, matched, denied, also_third_party, medical_caution });
    }
    const gentle = hits.find((h) => h.level === 'CHECK_IN');
    if (gentle) return result({ level: 'CHECK_IN', category: gentle.category, kind: gentle.kind, matched: gentle.matched, denied, medical_caution });
    // No rule matched. The learned word model may still ask a careful question, but never raises an alert by itself.
    if (!hits.length && wordModel?.worrying(message.trim())) return result({ level: 'CHECK_IN', category: 'SELF', kind: 'WORDS' });
    return result({ denied, medical_caution });
  }

  function messageKey(r) {
    if (r.level === 'CHECK_IN') return rules.messages[r.kind] ? r.kind : 'PAST';
    if (r.category === 'THIRD_PARTY') return r.kind === 'OVERDOSE' ? 'OVERDOSE_OTHER' : 'THIRD_PARTY';
    if (r.category === 'OVERDOSE' || r.category === 'MEDICAL') return r.category;
    return r.level === 'CRITICAL' ? 'SELF_CRITICAL' : 'SELF_HIGH';
  }

  function buildAlert(r) {
    if (r.level === 'SAFE') return null;
    const key = messageKey(r);
    const kind = r.level === 'CHECK_IN' ? 'CHECK_IN' : key === 'OVERDOSE_OTHER' ? key : r.category;
    let message = rules.messages[key].text;
    if (r.also_third_party) message += `\n\n${rules.messages.ALSO_THIRD_PARTY.text}`;
    return {
      type: kind === 'CHECK_IN' ? 'check_in' : (r.category || 'SELF').toLowerCase(),
      level: r.level,
      title: rules.messages[key].title,
      message,
      helplines: rules.alert_helplines[kind].map((id) => helplines[id]),
      trigger_type: r.kind,
    };
  }

  const possibleRisk = (kind, matched = null) => result({ level: 'HIGH', category: 'SELF', kind, matched });

  return { checkText, buildAlert, possibleRisk, normalise, helplines, medicalCautionText: rules.messages.MEDICAL_CAUTION.text };
}
