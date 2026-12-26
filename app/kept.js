// What this phone keeps, and for how long, decided without UI or native module. Tested by kept.test.mjs.
import { ERASE_MS, recordingPrefix } from './logic.js';

// The ETag to send with a request: the one of the board on screen (`state`, see useDashboard), if it is of this account.
export const tagOf = (state, id) => (state?.id === id && state.etag) || null;

// The PC still has the board we know: nothing to read. iOS may turn the 304 into a 200 taken from its own cache.
export const unchanged = (status, etag, known) => !!known && (status === 304 || (status === 200 && etag === known));

// The finished parts "Effacer les 15 dernières minutes" can still be about. Anything unreadable: none.
export const stillRecent = (list, now) => (Array.isArray(list) ? list : [])
  .filter((x) => typeof x?.name === 'string' && Number.isFinite(x.startMs) && x.endMs > now - ERASE_MS);

// The days these parts touch, "2026-12-26": one can go past midnight.
export const daysOf = (parts) => [...new Set(parts.flatMap((x) => [x.startMs, x.endMs]).map((ms) => recordingPrefix(new Date(ms)).slice(0, 10)))];

// The PC was renamed, or moved to another port: the password is random and stays with the account, so with the same
// login and the same folder it proves the rest. Never on the login alone: "bigbro" is the one of every PC of one person.
const folderOf = (p) => p.url.replace(/^https?:\/\/[^/]+/, '');
export const sameAccount = (a, b) => a.user === b.user && a.password === b.password && folderOf(a) === folderOf(b);

// What a launch finds: the stored pairing, and the text kept under 'moving' while an account goes to its new address
// (usePairing). Returns the pairing to follow, or null: nothing to finish, another account, or unreadable.
export function unfinishedMove(stored, text) {
  try {
    const to = JSON.parse(text);
    return sameAccount(stored, to) && to.url !== stored.url ? to : null;
  } catch { return null; }
}

// What stays behind when the account changes: "2 parties et 1 demande d’effacement attendent dans l’ancien compte. (…)". '' if nothing.
export function waitingText({ parts = 0, erasures = 0, decisions = 0 }) {
  const all = [[parts, 'partie', ''], [erasures, 'demande', ' d’effacement'], [decisions, 'modification', ' de ton tableau']].filter(([n]) => n > 0)
    .map(([n, word, of]) => `${n} ${word}${n > 1 ? 's' : ''}${of}`);
  if (!all.length) return '';
  const many = parts + erasures + decisions > 1;
  return `${all.length > 1 ? `${all.slice(0, -1).join(', ')} et ` : ''}${all.at(-1)} ${many ? 'attendent' : 'attend'} dans l’ancien compte. ${many ? 'Elles partiront' : 'Elle partira'} quand tu le relieras à nouveau.`;
}
