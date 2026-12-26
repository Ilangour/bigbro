// What a search result shows: the sentence that answers, and the words to bring out. No UI nor native
// module, tested by search.test.mjs (node --test). Moments come from rag/app_api.py.
import { speakerName } from './logic.js';
import { seconds } from './story.js';

const WORD = /[0-9A-Za-zÀ-ÖØ-öø-ÿŒœ\u0300-\u036f]+/g;
const fold = (t) => t.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/œ/g, 'oe').replace(/æ/g, 'ae');
const STOP = new Set((
  'a ai as au aux avec avez avons ai ait avait c ca ce ces cet cette combien comme comment d dans de des dit dire donc dont du elle elles en ' +
  'es est et etait ete etre eu fait il ils j je l la le les leur leurs lui m ma mais me mes moi mon n ne ni nos notre nous on ont ou par ' +
  'parle parler pas pendant plus pour pourquoi qu quand que quel quelle quelles quels qui quoi s sa sans se ses si son sont sur t ta te tes ' +
  'toi ton tu un une va vos votre vous y').split(' '));

const singular = (w) => (w.length > 3 ? w.replace(/[sx]$/, '') : w);
// The words of a query worth finding: "Où sont les chaudières ?" -> ["chaudiere"].
export const wordsOf = (query) => [...new Set((query.match(WORD) ?? []).map(fold).filter((w) => !STOP.has(w) && (w.length > 1 || /\d/.test(w))).map(singular))];

// Same word, or one starts with the other ("livrais", "livraison"): 5 letters at least, otherwise "port"
// would light up "porte" and "portable".
const same = (a, b) => a === b || (Math.min(a.length, b.length) >= 5 && (a.startsWith(b) || b.startsWith(a)));
const found = (word, words) => {
  const w = fold(word);
  return STOP.has(w) ? undefined : words.find((x) => same(singular(w), x)); // "mais" is not "mai"
};

// [{ text, hit }], which put end to end give back exactly the text.
export function pieces(text, words) {
  const out = [];
  let at = 0;
  for (const m of text.matchAll(WORD)) {
    if (!found(m[0], words)) continue;
    if (m.index > at) out.push({ text: text.slice(at, m.index), hit: false });
    out.push({ text: m[0], hit: true });
    at = m.index + m[0].length;
  }
  if (at < text.length) out.push({ text: text.slice(at), hit: false });
  return out;
}

// A passage is a date, then "speaker : text" lines.
const linesOf = (text) => text.split('\n').filter((l) => !/^\d{4}-\d\d-\d\d \d\d:\d\d$/.test(l)).map((l) => {
  const m = /^(\S+) : (.*)$/.exec(l);
  return m ? { who: m[1], text: m[2] } : { who: null, text: l };
});

const distinct = (text, words) => new Set((text.match(WORD) ?? []).map((w) => found(w, words)).filter(Boolean)).size;

// The sentence of a moment that holds the most words of the query, from its start to the end of what the
// person was saying: { start, who, text }. In the best passage when several are equal, or when no word is
// there (found by its meaning).
export function bestLine(moment, words) {
  let best = null;
  for (const p of [...moment.passages].sort((a, b) => b.score - a.score)) {
    for (const { who, text } of linesOf(p.text)) {
      let from = 0;
      for (const sentence of text.match(/.+?(?:[.!?…]+\s+|$)/g) ?? []) {
        const n = distinct(sentence, words);
        if (!best || n > best.n) best = { n, start: p.start, who, text: cut(text, from, sentence, words) };
        from += sentence.length;
      }
    }
  }
  return best && { start: best.start, who: best.who, text: best.text };
}

// Automatic text may go on for a minute without a full stop: the first word found must be in the first lines.
function cut(text, from, sentence, words) {
  const first = [...sentence.matchAll(WORD)].find((m) => found(m[0], words))?.index ?? 0;
  if (first < 80) return text.slice(from);
  const space = text.indexOf(' ', from + first - 40);
  return `… ${text.slice(space + 1)}`;
}

// The answer of the PC, or of one that is not up to date: each passage is then a moment.
export const momentsOf = (answer) => answer.moments ?? answer.passages.map((p) => ({ ...p, passages: [p] }));

// Who spoke. names: { label: real name } of the PC, for the names corrected on the dashboard.
export function nameOf(who, me, names) {
  const real = names?.[who] ?? who;
  return speakerName(who === me || (me && real?.toLowerCase() === me) ? me : real, me);
}

// "Toi, Nora, Voix 1": three at most, the voices without a name last.
export function peopleIn(speakers, me, corrected) {
  const rank = (who) => (who === me ? 0 : /^SPEAKER_\d+$/.test(who) ? 2 : 1);
  const names = [...new Set([...speakers].sort((a, b) => rank(a) - rank(b)).map((who) => nameOf(who, me, corrected)))];
  return names.slice(0, 3).join(', ') + (names.length > 3 ? ` et ${names.length - 3} de plus` : '');
}

// Days of a period, among those with speech. "Hier soir" ends in the night: only its first day.
export const daysIn = (days, { since, until }) => {
  const first = since.slice(0, 10), last = since.length > 10 ? first : until;
  return days.filter((d) => d.day >= first && d.day <= last);
};

// "Toi : …" before the sentence, unless the line above already names that person and nobody else. The PC
// leaves the voices without a name ('unknown') out of `speakers`: they must be shown.
export const showsWho = (who, speakers) => !!who && (speakers.length !== 1 || who !== speakers[0]);

// --- The exact sentence, in the text of a day -----------------------------------------------
const FIND_S = 90; // a passage of the search lasts about a minute
const tokens = (text) => [...text.matchAll(WORD)].map((m) => ({ w: fold(m[0]), a: m.index, b: m.index + m[0].length }));

// Where the first sentence of `find` was said, from `from` ("10:04:00") on: [{ i, a, b }], characters a to b of
// turn i, one entry per turn when it was cut. Compared by words: the PC does not cut the passages and the
// day at the same places. Empty when it is not there.
export function locate(turns, from, find) {
  let sentence = '';
  for (const part of (find ?? '').match(/[^]+?(?:[.!?…]+\s+|$)/g) ?? []) {
    sentence += part;
    if (tokens(sentence).length >= 4) break; // "Oui." alone could be anywhere
  }
  const wanted = tokens(sentence).map((x) => x.w), at = seconds(from);
  if (!wanted.length) return [];
  const same = turns.findIndex((t) => seconds(t[0]) === at);
  const first = same >= 0 ? same : Math.max(0, turns.findLastIndex((t) => seconds(t[0]) < at));
  for (const start of new Set([first, Math.max(0, first - 1)])) {
    const words = [];
    let end = start; // it begins before `end`, but its last words may be in the turn after
    while (end < turns.length && seconds(turns[end][0]) <= at + FIND_S) end++;
    for (let i = start; i <= end && i < turns.length; i++) for (const x of tokens(turns[i][2])) words.push({ ...x, i });
    let best = [];
    for (let k = 0; words[k]?.i < end; k++) {
      let n = 0;
      while (n < wanted.length && words[k + n]?.w === wanted[n]) n++;
      if (n > best.length) best = words.slice(k, k + n);
    }
    if (best.length < Math.max(Math.min(4, wanted.length), wanted.length / 2)) continue;
    const spans = new Map();
    for (const { i, a, b } of best) spans.set(i, { i, a: spans.get(i)?.a ?? a, b });
    return [...spans.values()].map((x) => ({ ...x, b: x.b + /^[^\s\p{L}\p{N}]*/u.exec(turns[x.i][2].slice(x.b))[0].length }));
  }
  return [];
}

// --- A question to the AI of the person (dashboard/answer.py) --------------------------------
export const asksSomething = (text) => (text.match(WORD) ?? []).length >= 3;

const MAX_BYTES = 200000;
const bytes = (text) => encodeURIComponent(text).replace(/%../g, 'x').length;
// The file the PC reads. Passages stay in the order of the search; the last ones go if it is too heavy.
export function questionFile(id, question, { me, passages }, now = new Date()) {
  const kept = passages.slice(0, 30).map(({ start, end, text }) => ({ start, end, text }));
  for (;;) {
    const file = JSON.stringify({ id, at: now.toISOString(), question: [...question].slice(0, 200).join(''), me, passages: kept });
    if (bytes(file) <= MAX_BYTES || !kept.length) return file;
    kept.pop();
  }
}

// The answer to that question, from the text of answer.json: { text, sources }, { none } or { error }. null for
// another question, or a file that is not whole yet.
export function answerTo(id, file) {
  let a;
  try { a = JSON.parse(file); } catch { return null; }
  if (!a || a.id !== id) return null;
  if (a.none) return { none: true };
  if (a.error || typeof a.text !== 'string') return { error: a.error ?? 'failed' };
  return { text: a.text, sources: (a.sources ?? []).filter((x) => /^\d{4}-\d\d-\d\d \d\d:\d\d/.test(x.start)).sort((x, y) => x.n - y.n) };
}

// "Lundi [1], chez Nora [2, 3]." -> [{ text }, { n }, ...]. A mark without its source is left out.
export function markedText({ text, sources }) {
  const known = new Set(sources.map((x) => x.n)), out = [];
  let at = 0;
  for (const m of text.matchAll(/\s*\[(\d+(?:\s*,\s*\d+)*)\]/g)) {
    if (m.index > at) out.push({ text: text.slice(at, m.index) });
    for (const n of m[1].split(',').map(Number)) if (known.has(n)) out.push({ n });
    at = m.index + m[0].length;
  }
  if (at < text.length) out.push({ text: text.slice(at) });
  return out;
}

// The PC gives all that the person was saying: the sentence closest to what the mark follows, and the rest.
export function proofOf(answer, source) {
  const parts = markedText(answer);
  const claim = parts.slice(0, Math.max(0, parts.findIndex((x) => x.n === source.n))).findLast((x) => x.text)?.text ?? '';
  return bestLine({ passages: [{ start: source.start, score: 1, text: `${source.who || 'unknown'} : ${source.text}` }] }, wordsOf(claim))?.text ?? source.text;
}
