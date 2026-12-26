// Logic without UI or native module, tested by logic.test.mjs (node --test).

// Length of a part. Must match SPLIT_S in transcriber/transcriber.py: the transcriber dates
// part N as recording start + (N-1) × PART_S.
export const PART_S = 15 * 60;

const pad = (n) => String(n).padStart(2, '0');

// "2026-12-12_09-15-00", local time, the format the transcriber parses.
export function recordingPrefix(date) {
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}_` +
    `${pad(date.getHours())}-${pad(date.getMinutes())}-${pad(date.getSeconds())}`;
}

export const partName = (prefix, part) => `${prefix} ${part}.m4a`;

// Milliseconds until part `part` must end. Aimed at the absolute time start + part × PART_S, so a
// late rotation does not shift the following ones (the transcriber assumes fixed-length parts).
export const msUntilPartEnd = (startMs, part, nowMs) => Math.max(0, startMs + part * PART_S * 1000 - nowMs);

// Pairing link shown as a QR code by infra/compose/pair.sh: the phone camera opens the app with it.
export const PAIR_PREFIX = 'bigbro://pair?c=';
export const pairingLink = (p) => PAIR_PREFIX + encodeURIComponent(JSON.stringify(p));

// Pairing from that link (or its bare JSON).
export function parsePairing(text) {
  let p;
  try { p = JSON.parse(text.startsWith(PAIR_PREFIX) ? decodeURIComponent(text.slice(PAIR_PREFIX.length)) : text); } catch { throw new Error("Ce QR code n'est pas celui de BigBro."); }
  if (typeof p?.url !== 'string' || !/^https?:\/\/[^/]+/.test(p.url) || !p.user || !p.password) {
    throw new Error("Ce QR code n'est pas celui de BigBro.");
  }
  return { url: p.url.endsWith('/') ? p.url : p.url + '/', user: String(p.user), password: String(p.password) };
}

// What the PC answered to a GET of the upload folder (null: no answer at all). It has nothing to show
// there: 404 means the login is accepted.
export function pcState(status) {
  if (status === 404 || status === 200) return { ok: true, text: 'PC joignable.' };
  if (status === 401 || status === 403) return { error: true, text: 'Le PC répond, mais refuse ce code. Scanne le nouveau QR affiché par le PC.' };
  if (status === null) return { error: true, text: 'PC injoignable. Vérifie que le PC est allumé et que Tailscale est activé sur ce téléphone.' };
  return { error: true, text: `Le PC répond, mais avec une erreur (${status}).` };
}

// One account = one address and one login. Used as a folder name: two accounts never share one.
export const accountId = (p) => `${p.user}@${p.url}`.replace(/[^a-zA-Z0-9.-]/g, (c) => `_${c.codePointAt(0).toString(16)}_`);

// How the person recognises it: "Loic, sur eupadev-lab". pair.sh gives a guest an address that ends with their folder.
export function accountName(p) {
  const [, host, path] = /^https?:\/\/([^/:]+)[^/]*\/(.*)$/.exec(p.url);
  const who = path.replace(/\/$/, '');
  return `${who ? who[0].toUpperCase() + who.slice(1) : 'Propriétaire du PC'}, sur ${/^[\d.]+$/.test(host) ? host : host.split('.')[0]}`;
}

// --- What becomes of the audio on the PC (settings.json, applied by expire() in transcriber.py) ---
const TICK_MS = 24 * 36e5;
// An up-to-date PC says itself when each audio leaves (`leaves`, null if it does not): 24 h after it was first seen
// having to. An older one deletes 24 h after the transcription, so at once what is older.
export const givesTime = (audios) => audios.some((a) => 'leaves' in a);

// When the PC deletes this audio: "dans 5 h"; null if it does not.
export function deletedOn(audio, { audio: choice, since, keep }, now = Date.now()) {
  if (choice !== 'delete' || !audio.transcribed || keep.includes(audio.name) || (since && audio.transcribed < Date.parse(since))) return null;
  // `leaves` still null: the choice has just changed and the PC has not answered yet.
  const at = 'leaves' in audio ? audio.leaves ?? now + TICK_MS : audio.transcribed + TICK_MS;
  const hours = Math.ceil((at - now) / 36e5);
  return hours > 0 ? `dans ${hours} h` : 'd’un moment à l’autre';
}

// The same in words, with the reason when it is kept.
export function audioFate(audio, settings, now = Date.now()) {
  const end = deletedOn(audio, settings, now);
  if (settings.audio !== 'delete') return '';
  if (end) return `supprimé ${end}`;
  if (settings.keep.includes(audio.name)) return 'gardé';
  if (audio.empty) return 'gardé, aucun mot écrit';
  return audio.transcribed ? 'gardé, plus ancien que ton choix' : 'gardé, pas de texte';
}

// Those only kept because they are older than the choice.
export const olderAudios = (audios, settings) =>
  audios.filter((a) => settings.since && !deletedOn(a, settings) && deletedOn(a, { ...settings, since: null }));

// Those already there when the person asked for them to leave too (`all`: when; an older app does not write it).
export const leavingWithTheRest = (audios, settings, now = Date.now()) => (settings.since ? []
  : audios.filter((a) => deletedOn(a, settings, now) && a.transcribed < Math.max(Date.parse(settings.all) || 0, now - TICK_MS)));

// The choices, each applied to what the PC has at that moment: another phone may have changed it.
export const NO_CHOICE = { audio: 'keep', since: null, keep: [] };
// "From now on" is after every audio already there, even if the clock of the phone is late.
export const nextAudios = (audios, now = Date.now()) => {
  const since = new Date(Math.max(now, ...audios.map((a) => (a.transcribed ?? 0) + 1))).toISOString();
  return (s) => ({ ...s, audio: 'delete', since, all: null });
};
export const allAudios = (now = Date.now()) => (s) => ({ ...s, audio: 'delete', since: null, all: new Date(now).toISOString() });
export const keepAll = (s) => ({ ...s, audio: 'keep' });
export const keepAudio = (name, on) => (s) => ({ ...s, keep: [...s.keep.filter((n) => n !== name), ...(on ? [name] : [])] });

export const ERASE_MS = 15 * 60 * 1000;
// "Effacer les 15 dernières minutes": every part that holds some of them. Parts are erased whole, so it may
// go back further: `from` is what the person is told. parts: [{ name, startMs, endMs }]
export function partsToErase(parts, nowMs) {
  const hit = parts.filter((p) => p.endMs > nowMs - ERASE_MS);
  return { names: hit.map((p) => p.name), from: hit.length ? Math.min(...hit.map((p) => p.startMs)) : null };
}

export const looksLikeKey = (key) => /^sk-ant-[A-Za-z0-9_-]{20,300}$/.test(key.trim());

export const NO_PC = 'PC injoignable. Vérifie qu’il est allumé et que Tailscale est actif sur ce téléphone.';

export const uploadUrl = (base, name) => base + encodeURIComponent(name);

export const basicAuth = (user, password) => 'Basic ' + btoa(`${user}:${password}`);

// What to do with a PUT answer. Apache mod_dav_fs answers 201 (created) or 204 (replaced) only once it has
// received the whole file (it writes to a temporary file and renames it at the end). It does not force it to the
// disk: transcriber.py does, within seconds. A power cut in between can still lose the part.
export function outcome(status) {
  if (status === 201 || status === 204) return { done: true };
  if (status === 401 || status === 403) return { done: false, stop: true, error: 'Identifiant refusé : rescanne le QR du PC.' };
  return { done: false, stop: false, error: `Le PC a répondu ${status}, nouvel essai plus tard.` };
}

// Sends the files one after the other. send(name) returns the HTTP status or throws (no
// network). Stops at the first refused login: the next ones would be refused too.
// Returns { sent: [names], failed: { name: message }, stopped }.
export async function sendAll(names, send) {
  const sent = [], failed = {};
  for (const name of names) {
    let r;
    try {
      r = outcome(await send(name));
    } catch (e) {
      r = { done: false, stop: false, error: 'PC injoignable (réseau ou Tailscale), nouvel essai plus tard.' };
    }
    if (r.done) { sent.push(name); continue; }
    failed[name] = r.error;
    if (r.stop) return { sent, failed, stopped: true };
  }
  return { sent, failed, stopped: false };
}

// --- Dashboard ---------------------------------------------------------------------------
const MONTHS = ['janv.', 'févr.', 'mars', 'avril', 'mai', 'juin', 'juil.', 'août', 'sept.', 'oct.', 'nov.', 'déc.'];
const DAYS = ['Dimanche', 'Lundi', 'Mardi', 'Mercredi', 'Jeudi', 'Vendredi', 'Samedi'];

// "2026-12-08" -> "8 déc."
export const shortDate = (iso) => { const [, m, d] = iso.split('-').map(Number); return `${d} ${MONTHS[m - 1]}`; };

export function dayLabel(iso, now = new Date()) {
  const [y, m, d] = iso.split('-').map(Number);
  const ago = Math.round((Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()) - Date.UTC(y, m - 1, d)) / 864e5);
  if (ago === 0) return 'Aujourd’hui';
  if (ago === 1) return 'Hier';
  return `${DAYS[new Date(y, m - 1, d).getDay()]} ${shortDate(iso)}`;
}

// Length of speech: "1 h 20", "12 min".
export function spoken(seconds) {
  const m = Math.max(1, Math.round(seconds / 60));
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, '0')}`;
}

// pyannote numbers unknown voices again in each part: "SPEAKER_00" -> "Voix 1".
export function speakerName(who, me) {
  if (!who || who === 'unknown') return 'Voix inconnue';
  if (who === me) return 'Toi';
  const n = /^SPEAKER_(\d+)$/.exec(who);
  return n ? `Voix ${Number(n[1]) + 1}` : capital(who);
}
export const capital = (t) => t && t[0].toUpperCase() + t.slice(1);

// Days from now to a date: negative when it is past, null when it is not a real date.
export function daysTo(iso, now = new Date()) {
  const [, y, m, d] = (/^(\d{4})-(\d\d)-(\d\d)$/.exec(iso) ?? []).map(Number);
  const at = new Date(Date.UTC(y, m - 1, d));
  if (at.getUTCDate() !== d || at.getUTCMonth() !== m - 1) return null;
  return Math.round((at - Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())) / 864e5);
}

// A due date in words: "Demain", "Mardi 29 déc.", "En retard de 2 jours".
export function dueLabel(iso, now = new Date()) {
  const days = daysTo(iso, now);
  if (days < 0) return `En retard de ${-days} jour${days < -1 ? 's' : ''}`;
  return ['Aujourd’hui', 'Demain'][days] ?? dayLabel(iso, now) + farYear(iso, days);
}
// "24/12" typed on 26 December is a year away: the year is then written.
const farYear = (iso, days) => (days > 180 ? ` ${iso.slice(0, 4)}` : '');

const small = (t) => t[0].toLowerCase() + t.slice(1);

const HAS_ITS_WORD = /^(avant|d[’']ici|après|dans|dès|fin|début|courant)(?!\p{L})/iu; // "pour avant la fin du mois" is wrong
const LONG_DUE = 14; // letters that fit beside a task

// The due date of a row: { text, late, spoken }, `spoken` for a screen reader. Null without one.
// `long`: the words of the PC, when they need their own line.
export function dueShort({ due, due_on }, now = new Date()) {
  const days = daysTo(due_on, now);
  if (days === null) {
    if (!due) return null;
    const text = HAS_ITS_WORD.test(due) ? due : `pour ${due}`;
    return { text, late: false, spoken: text, long: text.length > LONG_DUE };
  }
  const [y, m, d] = due_on.split('-').map(Number);
  const text = days < 0 ? `${-days} j de retard` : ['aujourd’hui', 'demain'][days] ?? (days < 7 ? small(DAYS[new Date(y, m - 1, d).getDay()]) : shortDate(due_on) + farYear(due_on, days));
  return { text, late: days < 0, spoken: small(dueLabel(due_on, now)) };
}

// The due dates offered when a task is corrected: [[iso, "Demain"]], a week from today.
export function dueChoices(now = new Date()) {
  return [0, 1, 2, 3, 4, 5, 6].map((n) => {
    const d = new Date(now.getFullYear(), now.getMonth(), now.getDate() + n);
    return [isoDay(d), ['Aujourd’hui', 'Demain'][n] ?? DAYS[d.getDay()]];
  });
}
const isoDay = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

// "12/01" (or 12-1, 12.01.27) -> the next 12 January, "2027-01-12". Null when it is not a date.
export function typedDay(text, now = new Date()) {
  const [, d, m, y] = /^\s*(\d{1,2})[\s/.-]+(\d{1,2})(?:[\s/.-]+(\d{4}|\d\d))?\s*$/.exec(text) ?? [];
  if (!d) return null;
  const day = (year) => { const iso = `${year}-${pad(m)}-${pad(d)}`; return daysTo(iso, now) === null ? null : iso; };
  if (y) return day(y.length === 2 ? `20${y}` : y);
  const next = [0, 1, 2, 3, 4, 5, 6, 7, 8].map((n) => day(now.getFullYear() + n)).find((iso) => iso && daysTo(iso, now) >= 0); // 29/02 can be far
  return next ?? null;
}

// When it was said. Always with the verb, never mistaken for a due date: "dit à 09:12" (today), "dit hier, 17:45", "dit le 18 déc.".
export function saidLabel({ source, since, date }, verb = 'dit', now = new Date()) {
  const day = source?.date ?? since ?? date, at = source?.time?.slice(0, 5), days = daysTo(day, now);
  if (days === null) return null;
  if (days === 0) return `${verb} ${at ? `à ${at}` : 'aujourd’hui'}`;
  if (days === -1) return `${verb} hier${at ? `, ${at}` : ''}`;
  return `${verb} le ${shortDate(day)}`;
}

// The tasks `shown` keeps, by urgency: [{ title, items: [{ t, p, days }] }], empty sections left out. A task
// without a real date, as in all older dashboards, is in "Sans date", in the order of the projects.
export function agenda(projects, shown, now = new Date()) {
  const sections = ['En retard', 'Aujourd’hui', 'Cette semaine', 'Plus tard', 'Sans date'].map((title) => ({ title, items: [] }));
  const sunday = (7 - now.getDay()) % 7;
  for (const p of projects) {
    for (const t of p.mine) {
      if (!shown(p, t)) continue;
      const days = daysTo(t.due_on, now);
      sections[days === null ? 4 : days < 0 ? 0 : days === 0 ? 1 : days <= sunday ? 2 : 3].items.push({ t, p, days });
    }
  }
  sections.forEach((x) => x.items.sort((a, b) => a.days - b.days));
  return sections.filter((x) => x.items.length);
}

// --- "Du nouveau": what the board holds that it did not when the person last said "Tout est vu".
// Compared by text, like the ticks: ids come late in older boards, and start again after an erasure.
// By the AI's words: a task the person corrected is not new.
const entry = (p, x, kind, text, at = '', list = kind.split(' ')[0]) => ({ p, x, kind, text, list: `${p.id}|${list}`, mark: `${p.id}|${list}|${x.was ?? text}${at}` });
// Who an awaited item is expected from. "?": the PC could not tell.
export const awaitedFrom = ({ from }) => (from === '?' ? 'On ne sait pas qui' : from);
const entries = (p) => [
  ...p.mine.map((x) => entry(p, x, 'À faire', x.what)),
  ...p.theirs.map((x) => entry(p, x, x.from === '?' ? awaitedFrom(x) : `Attendu ${/^[aeiouhàâéèêëîïôù]/i.test(x.from) ? 'd’' : 'de '}${x.from}`, x.what, '', 'Attendu')),
  ...p.decisions.map((x) => entry(p, x, x.lean ? 'Pas encore tranché' : 'Décision', x.text)),
  ...(p.done ?? []).filter((x) => x.by === 'ai').map((x) => entry(p, x, 'Fini d’après ce qui a été dit', x.what, x.at)),
  // 'Enlevé,' with its comma: what the boards already seen hold, from the first wording.
  ...(p.refused ?? []).filter((x) => x.by === 'ai').map((x) => entry(p, x, 'Enlevé d’après ce qui a été dit', x.what, x.at, 'Enlevé,')),
];
// The mark of a finished task once put back: the person knows it, it is not news.
export const openMark = (p, x) => entry(p, x, x.from ? 'Attendu' : 'À faire', x.what).mark;

export const snapshot = (board) => ({
  entries: board.projects.flatMap(entries).map(({ mark }) => mark),
  blocked: board.projects.filter((p) => p.health === 'off').map((p) => p.id),
  // The PC only sends the latest finished tasks: an older one that comes back at the end of its list is not news.
  from: Object.fromEntries(board.projects.flatMap((p) => [['done', 'Fini'], ['refused', 'Enlevé,']]
    .filter(([l]) => p.older?.[l] && p[l].length).map(([l, name]) => [`${p.id}|${name}`, p[l].at(-1).at ?? '']))),
});

// [{ p, x, kind, text, mark }], blocked projects first. Nothing without a snapshot: at the first launch all would be new.
export function news(board, seen) {
  if (!seen) return [];
  const old = new Set(seen.entries), blocked = new Set(seen.blocked);
  return [
    ...board.projects.filter((p) => p.health === 'off' && !blocked.has(p.id)).map((p) => entry(p, {}, 'Bloqué', p.blocker || p.state)),
    ...board.projects.flatMap(entries).filter(({ mark, list, x }) => !old.has(mark) && !(x.at < seen.from?.[list])),
  ];
}

// Case and accents ignored; every word must be found somewhere in the project.
export const plain = (t) => t.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
export function matches(project, query) {
  const words = plain(query).split(/\s+/).filter(Boolean);
  const text = words.length ? plain(JSON.stringify(project)) : '';
  return words.every((w) => text.includes(w));
}

// A passage of the search (a date line, then "speaker : text" lines), from the first line that holds a
// word of the query; from its start when it was found by meaning only.
export function excerpt(text, query, me) {
  const lines = text.split('\n').filter((l) => !/^\d{4}-\d\d-\d\d/.test(l));
  const words = plain(query).split(/\s+/).filter((w) => w.length > 2);
  const at = lines.findIndex((l) => words.some((w) => plain(l).includes(w)));
  return lines.slice(Math.max(0, at)).map((l) => {
    const m = /^(\S+) : (.*)$/.exec(l);
    return m ? `${speakerName(m[1], me)} : ${m[2]}` : l;
  }).join('\n');
}

// Discussions of these projects, latest first: [[day, [{ e, p }]]].
export function timeline(projects) {
  const all = projects.flatMap((p) => p.episodes.map((e) => ({ e, p })))
    .sort((a, b) => (b.e.date + b.e.start).localeCompare(a.e.date + a.e.start));
  const days = new Map();
  for (const x of all) days.set(x.e.date, [...(days.get(x.e.date) ?? []), x]);
  return [...days];
}

// Everyone named in the projects, most frequent first. "odile" and "Odile" are one person. "?" and a role
// ("Fournisseur de pneus") are nobody.
export function peopleOf(projects) {
  const people = new Map();
  const get = (name) => {
    const k = name.toLowerCase();
    return people.get(k) ?? people.set(k, { name: capital(name), projects: [], episodes: [], awaited: [] }).get(k);
  };
  for (const p of projects) {
    const link = (name) => { const x = get(name); if (!x.projects.includes(p)) x.projects.push(p); return x; };
    p.people.filter((n) => n !== '?').forEach(link);
    p.theirs.filter((t) => !t.role && t.from !== '?').forEach((t) => link(t.from).awaited.push({ t, p }));
  }
  for (const [, eps] of timeline(projects)) {
    for (const x of eps) new Set(x.e.people.map(get)).forEach((q) => { q.episodes.push(x); if (!q.projects.includes(x.p)) q.projects.push(x.p); });
  }
  return [...people.values()].sort((a, b) => b.episodes.length - a.episodes.length || a.name.localeCompare(b.name));
}
