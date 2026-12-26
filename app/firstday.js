// The first text of an account, followed until the person opens it. No UI nor native module, tested by firstday.test.mjs.
import { PART_S, recordingPrefix } from './logic.js';
import { seconds } from './story.js';

// When a part began: { day: '2026-12-26', at: seconds since midnight }, from its name, "2026-12-26_10-49-00 2.m4a".
function startOf(part) {
  const [y, m, d, h, min, s, n] = part.match(/\d+/g).map(Number);
  const [day, time] = recordingPrefix(new Date(y, m - 1, d, h, min, s + (n - 1) * PART_S)).split('_');
  return { day, at: seconds(time.replaceAll('-', ':')) };
}

// What to keep when parts reach the PC, screen open or not. `since`: the oldest part of the first sending, never moved
// afterwards: a text older than it was there before. `part`: the last one sent.
export function onSent(before, since, part) {
  if (['ready', 'seen'].includes(before?.state)) return before;
  return { state: before?.state === 'writing' ? 'writing' : 'unknown', since: before?.since ?? since, part };
}

// `answer`: what the PC lists (/api/days). `part`: the last one sent. `since`: see onSent.
// -> { state, since, part, day }, state:
//   'writing' the PC has not read everything yet;  'ready' a first text exists, on `day`;
//   'silent' the part was read, nobody spoke;      'seen' there were texts before `since`, or the first one was opened;
//   'unknown' the PC does not say (older, or it could not read the part): nothing is shown, a text may still come.
export function firstText(answer, first, now = Date.now()) {
  const next = read(answer, first);
  const [y, m, d, h, min] = first.since.match(/\d+/g).map(Number);
  // A PC that still cannot say after a day: no more questions.
  return next.state === 'unknown' && now - new Date(y, m - 1, d, h, min) > 864e5 ? { state: 'seen' } : next;
}

function read(answer, { since, part }) {
  const texts = answer.days.filter((d) => d.speech_seconds > 0);
  const from = `${since.slice(0, 10)} ${since.slice(11, 16).replace('-', ':')}`; // to the minute, like first_speech
  if (texts.some((d) => `${d.day} ${d.first_speech}` < from)) return { state: 'seen' };
  if (texts.length) return { state: 'ready', since, day: texts.at(-1).day }; // latest day first
  if (!answer.silent_days) return { state: 'unknown', since, part };
  const { day, at } = startOf(part), cover = answer.silent_days.find((d) => d.day === day)?.cover ?? [];
  if (!cover.length || cover.some(([, , state]) => state === 'waiting')) return { state: 'writing', since, part };
  const state = cover.find(([from, to]) => seconds(from) <= at && at < seconds(to))?.[2];
  return { state: { quiet: 'silent', failed: 'unknown', empty: 'unknown' }[state] ?? 'writing', since, part };
}

// Still something to ask the PC about.
export const follows = (first) => !!first?.part && ['writing', 'unknown'].includes(first.state);
