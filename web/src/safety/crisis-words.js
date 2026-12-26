// The small learned word model behind the crisis check, for the browser. It gives exactly the same scores as
// services/shared/crisis_words.py, which explains how it works. Change both together.

const PART_WORDS = 30;

const CRC_TABLE = Uint32Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let i = 0; i < 8; i++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});
const encoder = new TextEncoder();

function crc32(text) {
  let crc = 0xffffffff;
  for (const byte of encoder.encode(text)) crc = CRC_TABLE[(crc ^ byte) & 0xff] ^ (crc >>> 8);
  return (crc ^ 0xffffffff) >>> 0;
}

const wordsIn = (text) => text.match(/[^\s.,!?;:]+/g) || [];

function pieces(words) {
  const found = new Set();
  for (const n of [1, 2, 3]) for (let i = 0; i + n <= words.length; i++) found.add(`w${words.slice(i, i + n).join(' ')}`);
  for (const word of words) {
    const letters = [...`<${word}>`];
    for (const n of [3, 4, 5]) for (let i = 0; i + n <= letters.length; i++) found.add(`c${letters.slice(i, i + n).join('')}`);
  }
  return found;
}

// The whole message, and for longer ones also each group of neighbouring sentences.
function parts(cleanText) {
  const all = wordsIn(cleanText);
  const result = [all];
  if (all.length <= PART_WORDS) return result;
  let group = [];
  for (const sentence of cleanText.split(/[.!?;]+/)) {
    const next = wordsIn(sentence);
    if (group.length && group.length + next.length > PART_WORDS) {
      result.push(group);
      group = [];
    }
    group = group.concat(next);
    while (group.length > PART_WORDS) {
      result.push(group.slice(0, PART_WORDS));
      group = group.slice(PART_WORDS / 2);
    }
  }
  if (group.length) result.push(group);
  return result;
}

export function createWordModel(data) {
  const weights = Int8Array.from(atob(data.weights), (c) => c.charCodeAt(0));

  function scorePart(words) {
    if (!words.length) return 0;
    const used = new Set();
    for (const piece of pieces(words)) used.add(crc32(piece) % weights.length);
    let sum = 0;
    for (const slot of used) sum += weights[slot];
    const total = (sum * data.scale) / Math.sqrt(used.size) + data.bias;
    return 1 / (1 + Math.exp(-Math.max(-30, Math.min(30, total))));
  }

  const score = (cleanText) => Math.max(...parts(cleanText).map(scorePart));
  return { score, worrying: (cleanText) => score(cleanText) >= data.threshold };
}
