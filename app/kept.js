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
