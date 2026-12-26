// What to do with the recorder, decided without UI or native module, tested by recording.test.mjs.
const pad = (n) => String(n).padStart(2, '0');
export const hhmm = (ms) => { const d = new Date(ms); return `${pad(d.getHours())}:${pad(d.getMinutes())}`; };

// A part that ends this long before its planned end was stopped by someone, not by its timer.
export const EARLY_MS = 5000;

// state: 'recording', 'interrupted' (the person did not stop, but the microphone is off) or 'stopped'.
// status: the native event of a finished part, or { isRecording } at a regular check.
// endsAt, now: planned end of the part and current time, on the same clock.
// -> 'next' (save the part, start the next one), 'stopped' (save it, the person pressed Stop in the Android
// notification), 'interrupted' (save it, then retry), 'retry', or null (nothing to do).
export function decide({ state, status, endsAt, now, platform }) {
  if (state === 'interrupted') return status.isFinished ? null : 'retry';
  if (state !== 'recording') return null;
  if (status.hasError) return 'interrupted';
  if (!status.isFinished) return status.isRecording ? null : 'interrupted';
  if (now >= endsAt - EARLY_MS) return 'next';
  return platform === 'android' ? 'stopped' : 'interrupted';
}

// When the microphone went off. The recorder may know how long it recorded: iOS can suspend the app
// during a call, which is then noticed much later.
export const cutAt = (startedMs, recordedMs, nowMs) => (recordedMs > 0 ? Math.min(startedMs + recordedMs, nowMs) : nowMs);

// The clock of the phone and one that never jumps, read together: { wall, steady, offset }. The parts are dated from
// the start of the recording: once the time or the time zone was changed, only a new recording has the right hour.
// On Android the engine (Hermes, React Native 0.88) keeps the time zone it started with: a new one is seen after the app restarts.
export const clockMoved = (then, now) => now.offset !== then.offset
  || Math.abs((now.wall - then.wall) - (now.steady - then.steady)) > 60000;

// Free space of the phone, in bytes, if it is known. A day is about 350 MB, most of it sent on the way.
export const nearlyFull = (bytes) => typeof bytes === 'number' && bytes >= 0 && bytes < 100e6;

export function resumedText(sinceMs, nowMs) {
  const from = hhmm(sinceMs), to = hhmm(nowMs);
  return from === to ? `Coupé à ${from}, reparti tout seul.` : `Coupé de ${from} à ${to}, reparti tout seul.`;
}

// Parts left where they were being recorded because the app was killed. files: [{ name, size }],
// queued: names already waiting, running: the part being recorded.
export const leftovers = (files, queued, running) => files
  .filter((f) => /^\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d \d+\.m4a$/.test(f.name) && f.size > 0 && f.name !== running && !queued.includes(f.name))
  .map((f) => f.name).sort();
