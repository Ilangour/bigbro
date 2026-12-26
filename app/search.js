// What a search result shows: the sentence that answers, and the words to bring out. No UI nor native
// module, tested by search.test.mjs (node --test). Moments come from rag/app_api.py.
import { speakerName } from './logic.js';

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

// "Toi, Nora, Voix 1": three at most, the voices without a name last.
export function peopleIn(speakers, me) {
  const rank = (who) => (who === me ? 0 : /^SPEAKER_\d+$/.test(who) ? 2 : 1);
  const names = [...speakers].sort((a, b) => rank(a) - rank(b)).map((who) => speakerName(who, me));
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
