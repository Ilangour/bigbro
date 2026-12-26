// What the person decides: a task done, refused, put back or corrected, a name corrected. Each decision is one small file,
// sent to the PC (see dashboard.py), and applied here on top of the PC's board until that board has heard it.
// Without UI or native module, tested by actions.test.mjs.
import { capital, plain } from './logic.js';

const pad = (n, size = 2) => String(n).padStart(size, '0');

// "2026-12-26T09:12:03.120+01:00": the time this phone shows.
export function localIso(ms) {
  const d = new Date(ms), east = -d.getTimezoneOffset(), off = Math.abs(east);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}` +
    `.${pad(d.getMilliseconds(), 3)}${east < 0 ? '-' : '+'}${pad(Math.floor(off / 60))}:${pad(off % 60)}`;
}

// As the PC counts characters: half an emoji would make it refuse the decision.
const short = (text) => [...text].slice(0, 300).join('');
const LETTERS = 'abcdefghijklmnopqrstuvwxyz0123456789';
const newId = () => Array.from({ length: 16 }, () => LETTERS[Math.floor(Math.random() * LETTERS.length)]).join('');

// The decisions, ready to be written. Each is later than the one before (`last`, its `at`), even if the clock went back.
export function newActs(list, last, now = Date.now()) {
  const from = Math.max(now, last ? Date.parse(last) + 1 : 0);
  return list.map((x, i) => ({ id: newId(), at: localIso(from + i), ...x }));
}

// to: 'done', 'refused' or 'open'. A value, never "the other one": received twice, it says the same thing.
const spot = (q) => (q?.date && q.time ? { date: q.date, time: q.time } : null);
// The task an act is about, by the words of the AI (`was`, once the person has corrected them).
const about = (p, t) => ({ project: p.id, entry: t.id ?? null, text: short(t.was ?? t.what), source: spot(t.source) });
export const stateAct = (p, t, to) => ({
  set: 'state', ...about(p, t), to,
  ...(to === 'open' && t.by === 'ai' ? { seen: t.at } : {}), // what the AI had closed: that is put back, whatever this phone's time (a journey)
});
// The words and the due date (null: none; undefined: as it is) the person gives to a task. Null when nothing changes.
export function editAct(p, t, typed, due_on) {
  const what = short(typed.trim().replace(/\s+/g, ' '));
  const changes = { ...(what && what !== t.what ? { what } : {}), ...(due_on !== undefined && due_on !== (t.due_on ?? t.due ?? null) ? { due_on } : {}) };
  return Object.keys(changes).length ? { set: 'edit', ...about(p, t), ...changes } : null;
}
const reopened = (a) => (a.seen > a.at.slice(0, 19) ? a.seen : a.at.slice(0, 19));
export const nameAct = (from, to) => ({ set: 'name', from, to });

// The ticks of the versions that kept them on the phone only (done.json), for the tasks still open.
export const fromTicks = (done, board) =>
  board.projects.flatMap((p) => p.mine.filter((t) => done[`${p.id}|${t.was ?? t.what}`]).map((t) => stateAct(p, t, 'done')));

const inOrder = (acts) => [...acts].sort((a, b) => Date.parse(a.at) - Date.parse(b.at) || (a.id < b.id ? -1 : 1));
export const unheard = (board, acts) => { const heard = new Set(board?.heard); return acts.filter((a) => !heard.has(a.id)); };
// Oldest first, 200 at a time: the PC only names the last 500 it heard.
export const toSend = (acts, accepted) => inOrder(acts).slice(0, 200).filter((a) => !accepted.has(a.id));

// The words of a task, in any order.
const key = (text) => plain(short(text)).replace(/œ/g, 'oe').split(/[\s,;:.!?'’"«»()/…–—-]+/).filter(Boolean).sort().join(' ');
const later = (t, at) => (t.source ? `${t.source.date}T${t.source.time}` > at.slice(0, 19) : t.since > at.slice(0, 10));
const LISTS = ['mine', 'theirs', 'done', 'refused'];

// As correct() in dashboard.py: another date heard since then wins over the one of the person, never over their words.
function correct(t, a) {
  const { was = t.what, ...task } = t;
  if (a.what) Object.assign(task, { what: a.what }, a.what !== was && { was });
  else if (t.was) task.was = was;
  const same = JSON.stringify(spot(t.source)) === JSON.stringify(a.source);
  if (a.due_on === undefined || (!same && later(t, a.at))) return task;
  const { due, due_on, ...undated } = task;
  return { ...undated, ...(a.due_on && { due_on: a.due_on }) };
}

// Names as the PC already corrected them (`known`), then the decisions it has not heard. Same rules as renamer() in dashboard.py.
function renamer(known, acts) {
  const real = new Map(Object.entries(known).map(([from, to]) => [from.toLowerCase(), { from, to }]));
  const walk = (n) => {
    const seen = new Set();
    while (real.has(n.toLowerCase()) && !seen.has(n.toLowerCase())) { seen.add(n.toLowerCase()); n = real.get(n.toLowerCase()).to; }
    return n;
  };
  for (const { from, to } of acts) {
    const k = from.toLowerCase();
    real.delete(k);
    if (!to) continue;
    if (to.toLowerCase() !== k && walk(to).toLowerCase() === k) real.delete(to.toLowerCase()); // back to an earlier name
    real.set(k, { from, to });
  }
  const names = [...real.values()].map(({ from }) => [from, capital(walk(from))]).filter(([a, b]) => a.toLowerCase() !== b.toLowerCase());
  return { name: (n) => capital(walk(n)), names: Object.fromEntries(names) };
}

// The board to show: the PC's, and what it has not heard yet. An older PC hears nothing: the board stays right all the same.
// `apart`: names separated again, that only the PC can give back to each one.
export function applyActs(board, acts) {
  const left = inOrder(unheard(board, acts));
  const projects = board.projects.map((p) => ({ ...p, ...Object.fromEntries(LISTS.map((l) => [l, [...(p[l] ?? [])]])) }));
  const ids = new Map(projects.flatMap((p) => LISTS.flatMap((l) => p[l])).filter((t) => t.id).map((t) => [t.id, [t.was ?? t.what, t.what].map(short)]));

  for (const a of left.filter((x) => x.set === 'state' || x.set === 'edit')) {
    const byId = a.entry && ids.get(a.entry)?.includes(a.text), words = key(a.text);
    const same = (p, t) => (byId ? t.id === a.entry : p.id === a.project && key(t.was ?? t.what) === words && !later(t, a.at));
    for (const p of projects) {
      // `since`: the finished tasks of older PCs have only a text and a date.
      for (const [l, t] of LISTS.flatMap((x) => p[x].filter((y) => y.since && same(p, y)).map((y) => [x, y]))) {
        if (a.set === 'edit') { p[l] = p[l].map((x) => (x === t ? correct(t, a) : x)); continue; }
        const closed = l === 'done' || l === 'refused';
        if (a.to === 'open' && (!closed || (t.by === 'ai' && reopened(a) < t.at))) continue; // closed again by the AI since then
        const { date, at, by, ...task } = t;
        p[l] = p[l].filter((x) => x !== t);
        if (a.to === 'open') p[t.from ? 'theirs' : 'mine'].unshift(task);
        else p[a.to].unshift({ ...task, date: a.at.slice(0, 10), at: a.at, by: 'you' });
      }
    }
  }

  const renames = left.filter((x) => x.set === 'name');
  const { name, names } = renamer(board.names ?? {}, renames);
  const all = (list) => [...new Map(list.filter((n) => n !== '?').map((n) => [name(n).toLowerCase(), name(n)])).values()];
  for (const p of projects) {
    for (const l of ['theirs', 'done', 'refused']) p[l] = p[l].map((t) => (t.from ? { ...t, from: name(t.from) } : t));
    p.people = all(p.people);
    p.episodes = p.episodes.map((e) => ({ ...e, people: all(e.people) }));
  }
  const last = new Map(renames.map((a) => [a.from.toLowerCase(), a.to]));
  const apart = Object.entries(board.names ?? {}).filter(([n]) => last.get(n.toLowerCase()) === null).map(([heard, was]) => ({ heard, was: capital(was) }));
  return { ...board, projects, names, apart };
}
