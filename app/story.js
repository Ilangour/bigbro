// A day told in order: what was recorded, what is missing, its discussions, its text. No UI nor native
// module, tested by story.test.mjs (node --test).
// cover: [[from, to, state]] of the PC (rag/app_api.py), states voice, quiet, off, missing, waiting, failed, empty.
import { PART_S, recordingPrefix, spoken } from './logic.js';

// "9:05", "09:05", "09:05:12", "24:00" -> seconds since midnight.
export const seconds = (time) => time.split(':').reduce((s, x, i) => s + Number(x) * [3600, 60, 1][i], 0);
export const clock = (time) => (time.startsWith('24') ? 'minuit' : time.replace(/^(?=\d:)/, '0').slice(0, 5));

const PAUSE_S = 5 * 60, LONG_S = 30 * 60, UNHEARD_S = 10;

// In order, without overlap, from the first to the last hour recorded: nothing is said of the night around.
function recorded(cover) {
  const out = [];
  let at = -1;
  for (const [from, to, state] of cover ?? []) {
    const a = Math.max(at, seconds(from)), b = seconds(to);
    if (b <= a || (!out.length && state === 'off')) continue;
    out.push({ from: a === seconds(from) ? from : out.at(-1).to, to, state, a, b });
    at = b;
  }
  while (out.at(-1)?.state === 'off') out.pop();
  return out;
}

const listed = (words) => (words.length > 3 ? `${words.slice(0, 3).join(', ')} et plus tard`
  : words.length > 1 ? `${words.slice(0, -1).join(', ')} et ${words.at(-1)}` : words[0]);
// The hour of a part that was not read is computed from its number, and several in a row come as one interval.
const around = (list) => `vers ${listed(list.map((x) => clock(x.from)))}`;
const partsIn = (list) => list.reduce((n, x) => n + Math.max(1, Math.round((x.b - x.a) / PART_S)), 0);
const some = (list, one, many) => { const n = partsIn(list); return n > 1 ? `${n} parties ${many}` : `Une partie ${one}`; };
const between = (list) => listed(list.map((x) => `de ${clock(x.from)} à ${clock(x.to)}`));

const SAY = {
  missing: (l) => `${some(l, 'n’est jamais arrivée', 'ne sont jamais arrivées')}, ${around(l)}`,
  failed: (l) => `${some(l, 'n’a pas pu être lue', 'n’ont pas pu être lues')}, ${around(l)}. Le son est gardé sur le PC.`,
  empty: (l) => `${some(l, 'est arrivée vide', 'sont arrivées vides')}, ${around(l)}`,
  waiting: ([x]) => `En cours de lecture, à partir de ${clock(x.from)}`,
  off: (l) => `Rien d’enregistré ${between(l)}`,
  quiet: (l) => `Aucune parole ${between(l)}`,
};
export const isAmber = (state) => ['missing', 'failed', 'empty', 'waiting'].includes(state);
const worth = (x, pause) => x.state !== 'voice' && (isAmber(x.state) || x.b - x.a >= (x.state === 'off' ? pause : LONG_S));

const allWaiting = (list) => list.length > 0 && list.every((x) => x.state === 'waiting' || x.state === 'off');

// One sentence per kind of missing part, the worst first: [{ state, text }]. A calm hour is not missing.
export function missingOf(cover) {
  const list = recorded(cover);
  return ['missing', 'failed', 'empty', 'waiting', 'off'].flatMap((state) => {
    const hit = list.filter((x) => x.state === state && worth(x, LONG_S));
    return hit.length && !(state === 'waiting' && allWaiting(list)) ? [{ state, text: SAY[state](hit) }] : [];
  });
}

// "7 h 45 enregistrées, 3 h 20 de parole"; null when the PC does not say what was recorded.
export function lengths({ recorded_seconds: all, speech_seconds: speech, cover }) {
  const list = recorded(cover), has = (state) => list.some((x) => x.state === state);
  if (allWaiting(list)) return 'En cours de lecture';
  if (!all) return null;
  const long = spoken(all).replace(/ 00$/, '');
  const text = `${long} enregistrée${/^1 (min|h)$/.test(long) ? '' : 's'}`;
  if (speech) return `${text}, ${spoken(speech).replace(/ 00$/, '')} de parole`;
  if (speech === undefined || has('voice') || (list.length && !has('quiet'))) return text; // unread is not silent
  return `${text}, aucune parole${has('waiting') ? ' pour l’instant' : ''}`;
}

// The strip: { from, to, parts: [{ state, size }], hour: { text, at } }, null without a cover. What the PC does not
// say is left empty. hour: the whole hour nearest to the middle, when there is room for it (at: 0 to 1).
export function stripOf(cover) {
  const list = recorded(cover);
  if (!list.length) return null;
  const first = list[0].a, last = list.at(-1).b, parts = [];
  let at = first;
  for (const { a, b, state } of list) {
    if (a > at) parts.push({ state: 'off', size: a - at });
    parts.push({ state, size: b - a });
    at = b;
  }
  const middle = Math.round((first + last) / 7200), pos = (middle * 3600 - first) / (last - first);
  return { from: clock(list[0].from), to: clock(list.at(-1).to), parts, hour: pos > 0.3 && pos < 0.7 ? { text: `${middle} h`, at: pos } : null };
}

// What a screen reader says of the strip and of the sentences under it, in whole sentences.
export function coverLabel(cover) {
  const strip = stripOf(cover);
  const quiet = recorded(cover).filter((x) => x.state === 'quiet' && worth(x));
  return strip && [`Enregistré de ${strip.from} à ${strip.to}`, ...missingOf(cover).map((x) => x.text), ...(quiet.length ? [SAY.quiet(quiet)] : [])]
    .map((t) => t.replace(/\.?$/, '.')).join(' ');
}

// The discussions that began that day, in its order: [{ id, e, p, hours }].
export const talksOf = (board, date) => (board?.projects ?? [])
  .flatMap((p) => (p.episodes ?? []).filter((e) => e.date === date && e.start)
    .map((e) => ({ id: `${p.id}|${e.start}|${e.title}`, e, p, hours: `${clock(e.start)}${e.end ? ` à ${clock(e.end)}` : ''}` })))
  .sort((x, y) => seconds(x.e.start) - seconds(y.e.start));

// What was decided, and what there is to do, since that day: { decided, todo }, lists of { text, source }.
export function bornOn(board, date) {
  const when = (x) => (x.source?.date === date && x.source.time ? seconds(x.source.time) : Infinity);
  const pick = (list, day, text) => (board?.projects ?? []).flatMap((p) => (p[list] ?? []).filter((x) => day(x) === date && !x.lean))
    .sort((a, b) => (when(a) === when(b) ? 0 : when(a) - when(b))).map((x) => ({ text: x[text], source: x.source }));
  return { decided: pick('decisions', (d) => d.date, 'text'), todo: pick('mine', (t) => t.source?.date ?? t.since, 'what') };
}

// The hour the summary of that day stops at, when there is text after it.
export function summedUpTo(board, date, turns) {
  const [day, time] = (board?.updated ?? '').split(/[T ]/);
  return day === date && time && turns.length && turns.at(-1)[0].slice(0, 5) > time.slice(0, 5) ? time.slice(0, 5) : null;
}

// The text with the titles of the discussions at their hour, and what is missing at its place:
// [{ kind: 'turn', i, turn } | { kind: 'talk', talk } | { kind: 'gap', state, text }].
// A gap goes by its middle: hours of the cover are rounded to the minute, words can come just after its start or
// just before its end.
export function rowsOf(turns, { talks = [], cover, unheard } = {}) {
  if (!turns.length) return [];
  const rows = [
    ...recorded(cover).filter((x) => worth(x, PAUSE_S)).map((x) => ({ at: (x.a + x.b) / 2, kind: 'gap', state: x.state, text: SAY[x.state]([x]) })),
    ...talks.map((talk) => ({ at: seconds(talk.e.start), kind: 'talk', talk })),
    ...(unheard ?? []).filter(([, s]) => s >= UNHEARD_S).map(([time, s]) => ({
      at: seconds(time), kind: 'gap', state: 'unheard', text: `On a parlé ici, mais c’était trop loin ou trop bas pour l’écrire (${s < 60 ? `${Math.round(s)} s` : spoken(s)})`,
    })),
    ...turns.map((turn, i) => ({ at: seconds(turn[0]), kind: 'turn', i, turn })),
  ];
  return rows.sort((a, b) => a.at - b.at); // stable: at the same second, the order above
}

// "3 parties attendent sur ce téléphone": names of the parts not sent yet, those that began that day.
export function onPhone(names, date) {
  const n = names.filter((name) => {
    const m = /^(\d{4})-(\d\d)-(\d\d)_(\d\d)-(\d\d)-(\d\d) (\d+)\.m4a$/.exec(name)?.slice(1).map(Number);
    return m && recordingPrefix(new Date(m[0], m[1] - 1, m[2], m[3], m[4], m[5] + (m[6] - 1) * PART_S)).startsWith(date);
  }).length;
  return n ? `${n > 1 ? `${n} parties attendent` : 'Une partie attend'} sur ce téléphone` : null;
}
