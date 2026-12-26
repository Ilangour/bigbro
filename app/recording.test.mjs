import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as logic from './logic.js';
import * as kept from './kept.js';
import * as recording from './recording.js';
import { clockMoved, cutAt, decide, leftovers, nearlyFull, resumedText } from './recording.js';

const at = (o) => decide({ state: 'recording', endsAt: 900000, now: 180000, platform: 'android', ...o });
const finished = { isFinished: true, hasError: false };

test('the end of a part is told by its planned end, even for a part of a few seconds', () => {
  assert.equal(at({ status: finished, now: 900020 }), 'next');
  assert.equal(at({ status: finished, now: 899000 }), 'next');
  assert.equal(at({ status: finished, now: 900000, platform: 'ios' }), 'next');
  assert.equal(at({ status: finished, endsAt: 2000, now: 2010 }), 'next'); // armed for 2 s only
});

test('finished well before: Stop in the Android notification; on iPhone, the system', () => {
  assert.equal(at({ status: finished }), 'stopped');
  assert.equal(at({ status: finished, platform: 'ios' }), 'interrupted');
  assert.equal(at({ status: { ...finished, hasError: true } }), 'interrupted');
  assert.equal(at({ status: { ...finished, hasError: true }, now: 900000 }), 'interrupted');
});

test('checks: microphone off, retry while interrupted, nothing once stopped', () => {
  assert.equal(at({ status: { isRecording: true } }), null);
  assert.equal(at({ status: { isRecording: false } }), 'interrupted');
  assert.equal(at({ state: 'interrupted', status: { isRecording: false } }), 'retry');
  assert.equal(at({ state: 'interrupted', status: finished }), null);
  assert.equal(at({ state: 'stopped', status: { isRecording: false } }), null);
});

test('when the microphone went off, and what the person reads', () => {
  const t = (h, m) => new Date(2026, 11, 25, h, m).getTime();
  assert.equal(cutAt(1000, 0, 9000), 9000);
  assert.equal(cutAt(1000, 5000, 9000), 6000); // noticed late
  assert.equal(cutAt(1000, 50000, 9000), 9000);
  assert.equal(resumedText(t(10, 42), t(10, 47)), 'Coupé de 10:42 à 10:47, reparti tout seul.');
  assert.equal(resumedText(t(9, 5), t(9, 5)), 'Coupé à 09:05, reparti tout seul.');
});

test('recovery takes parts only: not empty, foreign, queued or running files', () => {
  const f = (name, size = 9) => ({ name, size });
  assert.deepEqual(leftovers([
    f('2026-12-25_10-00-00 2.m4a'), f('2026-12-25_10-00-00 1.m4a'), f('2026-12-25_11-00-00 1.m4a', 0),
    f('2026-12-25_11-30-00 1.m4a', null), f('recording-1b2c.m4a'), f('2026-12-25_12-00-00 1.m4a.tmp'),
    f('2026-12-25_13-00-00 1.m4a'), f('2026-12-25_14-00-00 1.m4a'),
  ], ['2026-12-25_13-00-00 1.m4a'], '2026-12-25_14-00-00 1.m4a'), ['2026-12-25_10-00-00 1.m4a', '2026-12-25_10-00-00 2.m4a']);
});

// The real recorder functions of App.js, cut out of the file, with fake native modules.
const src = readFileSync(new URL('./App.js', import.meta.url), 'utf8');
const options = src.slice(src.indexOf('const OPTIONS'), src.indexOf('const RETRY_MS'));
const erasing = src.slice(src.indexOf('// The parts that can still be erased'), src.indexOf('const mmss'));
const body = src.slice(src.indexOf('  // When the current part began, and now.'), src.indexOf('  useEffect(() => {\n    refresh();'));

function phone(t, OS = 'ios') {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: new Date(2026, 11, 25, 10, 0).getTime() });
  const disk = new Map(); // path -> size
  const S = { disk, mic: false, inCall: false, prepares: 0, notices: [], blocked: null, asked: 0, texts: {}, forgotten: [] };
  class File {
    constructor(...p) { this.path = p.join('/'); }
    get exists() { return disk.has(this.path); }
    get size() { return disk.get(this.path) ?? null; }
    async move(to) { assert.ok(!to.exists, 'a queued part is overwritten'); disk.set(to.path, this.size); disk.delete(this.path); }
    delete() { disk.delete(this.path); }
    writeSync(text) { if (S.full) { disk.set(this.path, 0); throw new Error('no space'); } disk.set(this.path, text.length); S.texts[this.path] = text; }
    textSync() { return S.texts[this.path]; }
  }
  const recorder = {
    uri: '',
    get isRecording() { return S.mic; },
    getStatus: () => ({ isRecording: S.mic, durationMillis: 0 }),
    async prepareToRecordAsync(o) {
      S.prepares++;
      assert.equal(o.sampleRate, 16000);
      if (S.prepared) throw new Error('already prepared');
      if (S.inCall) throw new Error('Session activation failed (!int)');
      S.prepared = true;
      recorder.uri = `file://running/${o.fileName}.m4a`;
      disk.set(`running/${o.fileName}.m4a`, 0);
    },
    record: ({ forDuration }) => {
      if (S.refuseRecord) throw new Error('no service');
      S.mic = true; S.forDuration = forDuration; disk.set(recorder.uri.slice(7), 9);
    },
    stop: async () => { S.mic = false; S.prepared = false; },
  };
  S.jump = 0; // what was added to the clock by hand
  const steady = () => Date.now() - S.jump - 5e11;
  const ref = (v) => ({ current: v });
  const ctx = {
    ...logic, ...recording, ...kept, theRecorder: () => recorder, File, Platform: { OS, Version: 36 }, performance: { now: steady },
    readClock: () => ({ wall: Date.now(), steady: steady(), offset: S.offset ?? -60 }),
    AudioQuality: {}, IOSOutputFormat: {}, Alert: { alert: (title, text, buttons) => buttons.at(-1).onPress() },
    WARNED: { exists: true }, NOTIFIED: new File('asked'), queueDir: () => 'queue', accountDir: () => 'folder', accountKey: () => 'a', accountId: () => 'a',
    eraseDir: () => ({ toString: () => 'erase', list: () => [...disk.keys()].filter((k) => k.startsWith('erase/')) }), forgetDays: (_, days) => S.forgotten.push(...days),
    runningFile: (n) => new File('running', n),
    rec: ref(null), pairingRef: ref({}), recent: ref([]), partStartedMs: ref(0), endExpected: ref(false), endsAt: ref(0),
    offSeen: ref(false), checking: ref(false), onStatus: ref(null), chain: ref(Promise.resolve()),
    refresh() {}, upload() {}, setNotice: (n) => S.notices.push(n), shown: { sent: [] }, show: (x) => Object.assign(ctx.shown, x), keepFirst: (_, first) => { ctx.shown.first = first; },
    requestRecordingPermissionsAsync: () => (S.dead ? new Promise(() => {}) : Promise.resolve({ granted: true })), requestNotificationPermissionsAsync: async () => { S.asked++; },
    setAudioModeAsync: async (m) => { S.mode = m.interruptionMode; },
  };
  ctx.serial = (fn) => (ctx.chain.current = ctx.chain.current.then(fn, fn));
  const api = new Function(...Object.keys(ctx), `${options}${erasing}${body}\nreturn { toggleRecording, watch, eraseRecent, readRecent };`)(...Object.values(ctx));
  const settle = async () => { for (let i = 0; i < 60; i++) await Promise.resolve(); };
  return {
    S, ctx,
    tap: async () => { api.toggleRecording(); await settle(); },
    erase: async () => { api.eraseRecent(); await settle(); },
    reopen: () => { ctx.recent.current = []; api.readRecent({}); return ctx.recent.current.map((x) => x.name); }, // the app was closed
    // The regular check, and its second look 300 ms later.
    check: async (n = 1) => { while (n--) { t.mock.timers.tick(4700); api.watch(); await settle(); t.mock.timers.tick(300); await settle(); } },
    look: async () => { api.watch(); await settle(); },
    wait: (ms) => t.mock.timers.tick(ms),
    setClock: (by) => { S.jump += by; t.mock.timers.setTime(Date.now() + by); },
    // The recorder stops by itself: end of the part, Stop in the notification, error.
    finish: async (st) => { S.mic = false; S.prepared = false; ctx.onStatus.current({ ...finished, url: recorder.uri, ...st }); await settle(); },
    queue: () => [...disk.keys()].filter((k) => k.startsWith('queue/')).map((k) => k.slice(6)),
    running: () => [...disk.keys()].filter((k) => k.startsWith('running/')),
    notice: () => S.notices.at(-1),
  };
}

test('a call: 3 failed retries, then a new recording; the part is saved once', async (t) => {
  const p = phone(t);
  await p.tap();
  assert.equal(p.S.mode, 'mixWithOthers');
  p.wait(60000);
  p.S.inCall = true; p.S.mic = false;
  await p.check();
  assert.deepEqual(p.queue(), ['2026-12-25_10-00-00 1.m4a']);
  assert.ok(p.ctx.rec.current.since);
  const before = p.S.prepares;
  await p.check(3);
  assert.equal(p.S.prepares, before + 3);
  p.S.inCall = false;
  await p.check();
  assert.equal(p.S.mic, true);
  assert.equal(p.ctx.rec.current.part, 1);
  assert.equal(p.notice(), 'Coupé à 10:01, reparti tout seul.');
  assert.equal(p.queue().length, 1);
  assert.deepEqual(p.running(), [`running/${p.ctx.rec.current.prefix} 1.m4a`]);
});

test('a call at the 15th minute ends in recording again', async (t) => {
  const p = phone(t);
  await p.tap();
  p.wait(900000); p.S.inCall = true;
  await p.finish();
  assert.ok(p.ctx.rec.current.since);
  await p.check(20);
  p.S.inCall = false;
  await p.check();
  assert.equal(p.S.mic, true);
  assert.equal(p.notice(), 'Coupé de 10:15 à 10:16, reparti tout seul.');
  assert.deepEqual(p.queue(), ['2026-12-25_10-00-00 1.m4a']);
});

test('parts follow each other', async (t) => {
  const p = phone(t, 'android');
  await p.tap();
  assert.equal(p.S.mode, 'doNotMix');
  p.wait(900010); await p.finish();
  assert.equal(p.S.mic, true);
  p.wait(899990); await p.finish();
  assert.deepEqual(p.queue(), ['2026-12-25_10-00-00 1.m4a', '2026-12-25_10-00-00 2.m4a']);
  assert.equal(p.ctx.rec.current.part, 3);
  assert.equal(p.S.asked, 1);
});

test('Stop in the notification stops, even if a check sees the microphone off first', async (t) => {
  const p = phone(t, 'android');
  await p.tap();
  p.wait(180000); p.S.mic = false;
  await p.look(); // the event is still on its way
  const before = p.S.prepares;
  await p.finish();
  await p.check(5);
  assert.equal(p.S.prepares, before);
  assert.equal(p.ctx.rec.current, null);
  assert.equal(p.notice(), 'Arrêté depuis la notification.');
  assert.equal(p.queue().length, 1);
  await p.tap();
  assert.equal(p.S.asked, 1); // not asked again
});

test('an error of the recorder: saved, started again', async (t) => {
  const p = phone(t, 'android');
  await p.tap(); p.wait(60000);
  await p.finish({ hasError: true, url: null });
  assert.equal(p.S.mic, true);
  assert.equal(p.queue().length, 1);
  await p.finish({ hasError: true, url: null }); // at once again: not in a loop
  assert.equal(p.S.mic, false);
  await p.check();
  assert.equal(p.S.mic, true);
});

test('prepared but not started: the next attempt is not refused, no empty file stays', async (t) => {
  const p = phone(t, 'android');
  await p.tap(); p.wait(60000);
  p.S.refuseRecord = true;
  await p.finish({ hasError: true, url: null });
  await p.check(2);
  assert.deepEqual(p.running(), []);
  p.S.refuseRecord = false;
  await p.check();
  assert.equal(p.S.mic, true);
});

test('stopped by the person while interrupted: no retry is left', async (t) => {
  const p = phone(t);
  await p.tap(); p.wait(60000);
  p.S.inCall = true; p.S.mic = false;
  await p.check(2);
  await p.tap();
  assert.equal(p.ctx.rec.current, null);
  p.S.inCall = false;
  const before = p.S.prepares;
  await p.check(10);
  assert.equal(p.S.prepares, before);
  assert.equal(p.S.mic, false);
  assert.equal(p.queue().length, 1);
});

test('erasing: the running part disappears; while interrupted, it does not turn the microphone on', async (t) => {
  const p = phone(t, 'android');
  await p.tap(); p.wait(60000);
  const erased = p.running();
  await p.erase();
  assert.equal(p.S.mic, true);
  assert.equal(p.running().length, 1);
  assert.notDeepEqual(p.running(), erased);
  p.wait(60000); p.S.inCall = true; p.S.mic = false;
  await p.check(2);
  assert.equal(p.queue().length, 1);
  p.S.inCall = false;
  await p.erase();
  assert.deepEqual(p.queue(), []);
  assert.equal(p.S.mic, false);
  assert.equal(p.notice(), 'Effacé ici. Sur le PC dès qu’il répond.'); // the request waits
  assert.deepEqual(p.S.forgotten, ['2026-12-25']);
  await p.check();
  assert.equal(p.S.mic, true);
  p.S.disk.delete([...p.S.disk.keys()].find((k) => k.startsWith('erase/'))); // the PC has it
  await p.erase();
  assert.equal(p.notice(), 'Effacé. L’enregistrement continue.'); // nothing had left the phone
});

test('erasing on a full phone: the request cannot be kept, so nothing is deleted and the recording goes on', async (t) => {
  const p = phone(t, 'android');
  await p.tap(); p.wait(900010); await p.finish(); p.wait(60000);
  const before = [p.queue(), p.running(), p.ctx.rec.current, p.ctx.recent.current];
  p.S.full = true;
  await p.erase();
  assert.deepEqual([p.queue(), p.running(), p.ctx.rec.current, p.ctx.recent.current], before);
  assert.equal(p.S.mic, true);
  assert.ok(![...p.S.disk.keys()].some((k) => k.startsWith('erase/') || k.endsWith('erase.tmp')));
  assert.equal(p.notice(), 'Rien n’a été effacé : ce téléphone n’a pas pu garder ta demande. Libère de la place, puis réessaie.');
  p.S.full = false;
  await p.erase();
  assert.deepEqual(p.queue(), []);
  assert.equal([...p.S.disk.keys()].filter((k) => k.startsWith('erase/')).length, 1);
});

test('a refused login is tried again when the app comes back to the front, not in the background', () => {
  const [, handler] = /AppState\.addEventListener\('change', (\(s\) => \{ if .*\})\);/.exec(src);
  const authRefused = { current: true }, sent = [];
  const change = new Function('authRefused', 'refresh', 'watch', 'upload', `return ${handler}`)(authRefused, () => {}, () => {}, () => sent.push(authRefused.current));
  change('background');
  assert.deepEqual([authRefused.current, sent], [true, []]);
  change('active');
  assert.deepEqual([authRefused.current, sent], [false, [false]]);
});

test('the parts to erase outlive the app, for 15 minutes; never at the cost of a part', async (t) => {
  const p = phone(t, 'android');
  await p.tap();
  p.wait(900010); await p.finish();
  p.wait(120000);
  assert.deepEqual(p.reopen(), ['2026-12-25_10-00-00 1.m4a']);
  p.wait(840000);
  assert.deepEqual(p.reopen(), []);
  p.S.full = true;
  await p.finish();
  assert.equal(p.queue().length, 2);
  assert.equal(p.ctx.recent.current.length, 1); // in memory at least
  p.S.texts['folder/recent.json'] = '[{"na';
  assert.deepEqual(p.reopen(), []);
});

test('erasing touches the parts of this account only', async (t) => {
  const p = phone(t, 'android');
  await p.tap(); p.wait(900010); await p.finish(); await p.tap();
  const [name] = p.queue(), theirs = { ...p.ctx.recent.current[0], account: 'b', queue: 'theirs' };
  p.S.disk.set(`theirs/${name}`, 9);
  p.ctx.recent.current.push(theirs);
  await p.erase();
  assert.deepEqual(p.queue(), []);
  assert.ok(p.S.disk.has(`theirs/${name}`));
  assert.deepEqual(p.ctx.recent.current, [theirs]);
});

test('erasing the parts of a first day: the first text is followed from the first part kept, or not at all', async (t) => {
  const p = phone(t, 'android'), { shown } = p.ctx;
  const part = (n, endMs) => ({ name: `2026-12-25_09-00-00 ${n}.m4a`, account: 'a', queue: 'queue', startMs: 0, endMs });
  const all = [part(1, Date.now() - 20 * 60000), part(2, Date.now())];
  p.ctx.recent.current = all;
  Object.assign(shown, { sent: [all[1].name, all[0].name], first: { state: 'writing', since: all[0].name, part: all[1].name } });
  await p.erase();
  assert.deepEqual(shown.first, { state: 'unknown', since: all[0].name, part: all[0].name });
  p.ctx.recent.current = [part(1, Date.now())];
  await p.erase();
  assert.equal(shown.first, null);
});

test('the app opened again while it records: the part being written is never moved, the others are, once', () => {
  const account = readFileSync(new URL('./account.js', import.meta.url), 'utf8');
  const code = account.slice(account.indexOf('export function recover'), account.indexOf('// Gives the account the parts')).replace('export ', '');
  const disk = new Set(['running/2026-12-25_10-00-00 1.m4a', 'running/2026-12-25_10-00-00 2.m4a']);
  class File {
    constructor(dir, name) { this.path = `${dir.path}/${name}`; this.name = name; this.size = 9; }
    moveSync(to) { disk.delete(this.path); disk.add(to.path); }
  }
  const dir = (path) => ({ path, list: () => [...disk].filter((x) => x.startsWith(`${path}/`)).map((x) => new File({ path }, x.slice(path.length + 1))) });
  const recover = new Function('File', 'recorderDir', 'queueDir', 'partsIn', 'leftovers', `${code}\nreturn recover;`)(
    File, () => dir('running'), () => dir('queue'), (d) => d.list().map((f) => f.name), leftovers);
  assert.equal(recover({}, '2026-12-25_10-00-00 2.m4a'), 1);
  assert.equal(recover({}, '2026-12-25_10-00-00 2.m4a'), 0);
  assert.deepEqual([...disk].sort(), ['queue/2026-12-25_10-00-00 1.m4a', 'running/2026-12-25_10-00-00 2.m4a']);
  assert.equal(recover({}, null), 1); // stopped: nothing is being written
  assert.equal(src.match(/recover\(pairingRef\.current, recordingName\(\)\)/g).length, 2); // both calls say what is being written
});

test('a question left without an answer, its screen closed, does not block the next recording', async (t) => {
  const p = phone(t, 'android');
  p.S.dead = true;
  await p.tap();
  assert.equal(p.S.mic, false);
  p.S.dead = false;
  await p.tap();
  assert.equal(p.S.mic, true);
});

test('the clock was changed: more than a minute, or another time zone; a small correction is not a change', () => {
  const then = { wall: 5000, steady: 100, offset: -60 }, after = (wall, steady, offset = -60) => clockMoved(then, { wall: 5000 + wall, steady: 100 + steady, offset });
  assert.equal(after(900000, 900000), false);
  assert.equal(after(920000, 900000), false);
  assert.equal(after(900000 - 3600000, 900000), true);
  assert.equal(after(900000 + 3600000, 900000), true);
  assert.equal(after(900000, 900000, -120), true);
});

for (const [what, by, offset, prefix] of [['set back 1 h', -3600000, -60, '2026-12-25_09-15-00'], ['forward 1 h', 3600000, -60, '2026-12-25_11-15-00'], ['in another time zone', 0, 0, '2026-12-25_10-15-00']]) {
  test(`the clock is ${what} during a part: then a new recording, of a whole part`, async (t) => {
    const p = phone(t, 'android');
    await p.tap();
    p.wait(600000); p.setClock(by); p.S.offset = offset; p.wait(300000);
    await p.finish();
    assert.equal(p.S.mic, true);
    assert.deepEqual([p.ctx.rec.current.prefix, p.ctx.rec.current.part, p.S.forDuration], [prefix, 1, 900]);
    assert.deepEqual(p.queue(), ['2026-12-25_10-00-00 1.m4a']);
    p.wait(900000); await p.finish(); // then the parts follow each other again
    assert.deepEqual([p.ctx.rec.current.prefix, p.ctx.rec.current.part, p.S.forDuration], [prefix, 2, 900]);
  });
}

test('nearly no room left on the phone: said only when it is known', () => {
  assert.equal(nearlyFull(99e6), true);
  assert.equal(nearlyFull(0), true);
  for (const x of [100e6, 5e9, undefined, null, NaN, '12', -1]) assert.equal(nearlyFull(x), false);
});
