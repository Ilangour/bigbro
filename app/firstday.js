// The first text of an account, followed until the person opens it. No UI nor native module, tested by firstday.test.mjs.
import { PART_S, recordingPrefix } from './logic.js';
import { seconds } from './story.js';

// When a part began: { day: '2026-12-26', at: seconds since midnight }, from its name, "2026-12-26_10-49-00 2.m4a".
function startOf(part) {
  const [y, m, d, h, min, s, n] = part.match(/\d+/g).map(Number);
  const [day, time] = recordingPrefix(new Date(y, m - 1, d, h, min, s + (n - 1) * PART_S)).split('_');
  return { day, at: seconds(time.replaceAll('-', ':')) };
}

// `answer`: what the PC lists (/api/days). `part`: the last one sent. `before`: what this returned the last time, null at first.
// -> { state, part, day }, state:
//   'writing' the PC has not read everything yet;  'ready' a first text exists, on `day`;
//   'silent' the part was read, nobody spoke;      'seen' there were texts before we looked, or the first one was opened;
//   'unknown' the PC does not say (older, or it could not read the part): nothing is shown, a text may still come.
export function firstText(answer, part, before) {
  const text = answer.days.find((d) => d.speech_seconds > 0);
  if (text) return before ? { state: 'ready', day: text.day } : { state: 'seen' };
  if (!answer.silent_days) return { state: 'unknown', part };
  const { day, at } = startOf(part), cover = answer.silent_days.find((d) => d.day === day)?.cover ?? [];
  if (!cover.length || cover.some(([, , state]) => state === 'waiting')) return { state: 'writing', part };
  const state = cover.find(([from, to]) => seconds(from) <= at && at < seconds(to))?.[2];
  return { state: { quiet: 'silent', failed: 'unknown', empty: 'unknown' }[state] ?? 'writing', part };
}

// Still something to ask the PC about.
export const follows = (first, part) => !!part && !['ready', 'seen'].includes(first?.state) && !(first?.state === 'silent' && first.part === part);
