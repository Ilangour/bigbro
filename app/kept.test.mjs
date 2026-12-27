import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { daysOf, sameAccount, stillRecent, tagOf, unchanged, waitingText } from './kept.js';
import * as keptJs from './kept.js';
import { firstText, follows, onSent } from './firstday.js';
import * as logic from './logic.js';
import { leftovers, nearlyFull } from './recording.js';

const { accountId } = logic;

// What load() does with an answer: 'same' stops there, 'read' shows the board that came.
const answer = (state, id, status, etag) => (unchanged(status, etag, tagOf(state, id)) ? 'same' : 'read');

test('the board is read again only when it changed', () => {
  const shown = { id: 'me', etag: '"1"' };
  assert.equal(tagOf(shown, 'me'), '"1"');
  assert.equal(answer(shown, 'me', 304, null), 'same');
  assert.equal(answer(shown, 'me', 200, '"1"'), 'same'); // iOS, from its cache
  assert.equal(answer(shown, 'me', 200, '"2"'), 'read');
  assert.equal(answer(shown, 'me', 200, null), 'read');
  assert.equal(answer(shown, 'me', 404, null), 'read');
  assert.equal(answer(shown, 'me', 404, '"1"'), 'read');
  assert.equal(answer(shown, 'me', 500, '"1"'), 'read');
});

test('an older PC, or a board that could not be saved, has no ETag: everything is read', () => {
  for (const etag of [null, undefined, '']) {
    assert.equal(tagOf({ id: 'me', etag }, 'me'), null);
    assert.equal(answer({ id: 'me', etag }, 'me', 200, null), 'read');
  }
});

test('the ETag of an account is never used for another', () => {
  const shown = { id: 'me', etag: '"1"' };
  assert.equal(tagOf(shown, 'mia'), null);
  assert.equal(answer(shown, 'mia', 200, '"1"'), 'read'); // same ETag by chance
  assert.equal(tagOf({ id: null }, 'mia'), null);
});

test('parts are kept as long as they can be erased', () => {
  const now = Date.now(), min = 60000, part = (name, ago) => ({ name, startMs: now - (ago + 15) * min, endMs: now - ago * min });
  const a = part('a', 2), b = part('b', 14);
  assert.deepEqual(stillRecent([part('old', 16), b, a], now), [b, a]);
  for (const broken of [null, {}, 'x', [null, 3, {}, { name: 'a' }, { name: 'a', endMs: now }]]) assert.deepEqual(stillRecent(broken, now), []);
});

test('the days of a part, past midnight too', () => {
  const at = (d, h, m) => new Date(2026, 11, d, h, m).getTime();
  assert.deepEqual(daysOf([{ startMs: at(26, 9, 0), endMs: at(26, 9, 15) }]), ['2026-12-26']);
  assert.deepEqual(daysOf([{ startMs: at(26, 23, 50), endMs: at(27, 0, 5) }, { startMs: at(27, 0, 5), endMs: at(27, 0, 9) }]), ['2026-12-26', '2026-12-27']);
  assert.deepEqual(daysOf([]), []);
});

const zoe = { url: 'http://pc-bureau.exemple.ts.net:8090/zoe/', user: 'zoe', password: 'made-up' };
const at = (url, more) => ({ ...zoe, url, ...more });

test('the same account at another address: same user, password and folder', () => {
  for (const url of ['http://pc-bureau-1.exemple.ts.net:8090/zoe/', 'http://pc-bureau.exemple.ts.net:9000/zoe/', 'https://pc-bureau.exemple.ts.net/zoe/', zoe.url]) assert.ok(sameAccount(zoe, at(url)), url);
  for (const other of [at(zoe.url, { user: 'mia' }), at(zoe.url, { password: 'other' }), at('http://pc-bureau-1.exemple.ts.net:8090/mia/'), at('http://pc-bureau-1.exemple.ts.net:8090/')]) assert.ok(!sameAccount(zoe, other), JSON.stringify(other));
  const alone = { url: 'http://pc-a:8090/', user: 'bigbro', password: 'made-up' }; // the login of every PC of one person
  assert.ok(sameAccount(alone, { ...alone, url: 'http://pc-b:8090/' }));
  assert.ok(!sameAccount(alone, { ...alone, url: 'http://pc-b:8090/', password: 'other' }));
});

test('what stays in the account that is left, in words', () => {
  const says = (parts, erasures, decisions) => waitingText({ parts, erasures, decisions });
  assert.equal(says(0, 0, 0), '');
  assert.equal(says(1, 0, 0), '1 partie attend dans l’ancien compte. Elle partira quand tu le relieras à nouveau.');
  assert.equal(says(3, 0, 0), '3 parties attendent dans l’ancien compte. Elles partiront quand tu le relieras à nouveau.');
  assert.equal(says(0, 1, 0), '1 demande d’effacement attend dans l’ancien compte. Elle partira quand tu le relieras à nouveau.');
  assert.equal(says(0, 0, 1), '1 modification de ton tableau attend dans l’ancien compte. Elle partira quand tu le relieras à nouveau.');
  assert.equal(says(0, 0, 2), '2 modifications de ton tableau attendent dans l’ancien compte. Elles partiront quand tu le relieras à nouveau.');
  assert.equal(says(1, 2, 0), '1 partie et 2 demandes d’effacement attendent dans l’ancien compte. Elles partiront quand tu le relieras à nouveau.');
  assert.equal(says(2, 1, 1), '2 parties, 1 demande d’effacement et 1 modification de ton tableau attendent dans l’ancien compte. Elles partiront quand tu le relieras à nouveau.');
});

// The real account.js on a disk in memory: path -> text. `left`: moves before the app is killed.
function accounts(disk, S = {}) {
  class Node {
    constructor(...p) { this.path = p.map((x) => x.path ?? x).join('/'); }
    get name() { return this.path.split('/').at(-1); }
    delete() { for (const k of [...disk.keys()]) if (k === this.path || k.startsWith(`${this.path}/`)) disk.delete(k); }
  }
  class File extends Node {
    get exists() { return disk.has(this.path); }
    moveSync(to) {
      if (S.left-- === 0) throw new Error('killed');
      assert.ok(this.exists && !to.exists, `${this.path} -> ${to.path}`);
      disk.set(to.path, disk.get(this.path)); disk.delete(this.path);
    }
  }
  class Directory extends Node {
    create() {}
    list() {
      const inside = [...disk.keys()].filter((k) => k.startsWith(`${this.path}/`)).map((k) => k.slice(this.path.length + 1).split('/'));
      return [...new Set(inside.map(([n, more]) => (more ? `${n}/` : n)))].map((n) => (n.endsWith('/') ? new Directory(this, n.slice(0, -1)) : new File(this, n)));
    }
  }
  const code = readFileSync(new URL('./account.js', import.meta.url), 'utf8').replace(/^import .*$/gm, '').replace(/^export /gm, '');
  return new Function('File', 'Directory', 'Paths', 'accountId', `${code}\nreturn { follow, waitingIn };`)(File, Directory, { document: 'doc', cache: 'cache' }, accountId);
}

const next = at('http://pc-bureau-1.exemple.ts.net:8090/zoe/');
const OLD = `doc/accounts/${accountId(zoe)}`, NEW = `doc/accounts/${accountId(next)}`;
const KEPT = ['queue/2026-12-26_09-00-00 1.m4a', 'queue/2026-12-26_09-00-00 2.m4a', 'erase/erase-1.json', 'acts/act-a.json', 'acts/act-b.json', 'dashboard.json', 'seen.json', 'recent.json', 'asked'];
const phoneOf = () => new Map([...KEPT.map((k) => [`${OLD}/${k}`, k]), [`cache/accounts/${accountId(zoe)}/api-days.json`, 'words'], ['doc/accounts/mia/queue/x 1.m4a', 'hers']]);

test('the PC was renamed: everything follows, once, wherever the app is killed', () => {
  for (let left = 0; left <= KEPT.length; left++) {
    const disk = phoneOf(), S = { left }, { follow, waitingIn } = accounts(disk, S);
    assert.deepEqual(waitingIn(zoe), { parts: 2, erasures: 1, decisions: 2 });
    if (left < KEPT.length) assert.throws(() => follow(zoe, next), /killed/);
    S.left = Infinity;
    follow(zoe, next);
    assert.deepEqual([...disk].sort(), [...KEPT.map((k) => [`${NEW}/${k}`, k]), ['doc/accounts/mia/queue/x 1.m4a', 'hers']].sort(), `${left}`);
  }
});

test('the PC was renamed: a file already there is never replaced, and the other one is not lost', () => {
  const disk = phoneOf(), { follow } = accounts(disk);
  disk.set(`${NEW}/${KEPT[0]}`, 'already there').set(`${NEW}/dashboard.json`, 'newer').set(`${NEW}/queue/other 1.m4a`, 'other');
  follow(zoe, next); follow(zoe, next);
  assert.equal(disk.get(`${NEW}/${KEPT[0]}`), 'already there');
  assert.equal(disk.get(`${NEW}/dashboard.json`), 'newer');
  assert.equal(disk.get(`${NEW}/queue/other 1.m4a`), 'other');
  assert.equal(disk.get(`${OLD}/${KEPT[0]}`), KEPT[0]);
  for (const k of KEPT.filter((k) => k !== KEPT[0] && k !== 'dashboard.json')) assert.equal(disk.get(`${NEW}/${k}`), k);
});

// --- Changing the pairing: the real App.js (onPaired, usePairing, upload, launch), account.js, logic.js, kept.js and
// checkPc of Guide.js, on a phone in memory. What is written outlives the app: `disk`, `dirs`, `store` (SecureStore).
const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const cut = (src, a, b) => { const i = src.indexOf(a), j = src.indexOf(b, i); assert.ok(i >= 0 && j > i, a); return src.slice(i, j); };
const CODE = [
  read('./account.js').replace(/^import .*$/gm, '').replace(/^export /gm, ''),
  cut(read('./Guide.js'), 'export async function checkPc', 'const Step =').replace('export ', ''),
  cut(read('./App.js'), 'const RETRY_MS', 'export default function App'),
  cut(read('./App.js'), '  const checking = useRef(false);', '  // When the current part began, and now.'),
  cut(read('./App.js'), '  useEffect(() => {\n    refresh();', '  // The clock draws this screen again'),
  // Annuler of the scanner, and Back
  `const cancel = ${/<Scanner .*onCancel=\{(.*)\} \/>;/.exec(read('./App.js'))[1]};`,
  'return { onPaired, cancel, rec, pairingRef, uploading, queued, screen: () => shown };',
].join('\n');
const settle = async () => { for (let i = 0; i < 200; i++) await Promise.resolve(); };
const parents = (path) => path.split('/').map((_, i, all) => all.slice(0, i + 1).join('/'));

// kept: what the last launch left. S.left: writes before the app is killed, nothing it does afterwards counts.
// S.broken(what): this write fails. S.net, S.pc: what an upload and checkPc get. S collects what the person is told.
function launch(kept, S = {}) {
  const { disk, store } = kept, dirs = kept.dirs ??= new Set([...disk.keys()].flatMap((k) => parents(k).slice(0, -1)));
  Object.assign(S, { alerts: [], puts: [], checks: [], scanning: true });
  const step = (what) => {
    if (S.dead || S.left-- === 0) { S.dead = true; throw new Error('killed'); }
    if (S.broken?.(what)) throw new Error('disk');
  };
  class Node {
    constructor(...p) { this.path = p.map((x) => x.path ?? x).join('/'); }
    get name() { return this.path.split('/').at(-1); }
  }
  class File extends Node {
    get exists() { return disk.has(this.path); }
    get size() { return this.exists ? 9 : null; }
    textSync() { return disk.get(this.path); }
    writeSync(x) { assert.ok(!S.dead && dirs.has(parents(this.path).at(-2)), this.path); disk.set(this.path, x); }
    delete() { assert.ok(!S.dead && this.exists, this.path); disk.delete(this.path); }
    moveSync(to) {
      step(`move ${this.name}`);
      assert.ok(this.exists && !to.exists, `${this.path} -> ${to.path}`);
      disk.set(to.path, disk.get(this.path)); disk.delete(this.path);
    }
    async upload(url, { signal }) {
      assert.ok(this.exists);
      S.puts.push(decodeURIComponent(url));
      return { status: await (S.net ? S.net(url, signal) : 201) };
    }
  }
  class Directory extends Node {
    create() { if (!S.dead) parents(this.path).forEach((d) => dirs.add(d)); }
    get exists() { return dirs.has(this.path); }
    delete() {
      step(`delete ${this.name}`);
      for (const all of [disk, dirs]) for (const k of [...all.keys()]) if (k === this.path || k.startsWith(`${this.path}/`)) all.delete(k);
    }
    list() {
      const inside = (all) => [...all.keys()].filter((k) => parents(k).at(-2) === this.path);
      return [...inside(disk).map((k) => new File(k)), ...inside(dirs).map((k) => new Directory(k))];
    }
  }
  const secure = (name, write) => async (key, value) => { step(`${name} ${key}`); await null; write(key, value); step(`${name} ${key}, done`); };
  const effects = [], listens = { addEventListener: () => ({ remove() {} }) };
  const ctx = {
    ...logic, ...keptJs, leftovers, nearlyFull, onSent, follows, firstText, File, Directory, Paths: { document: 'doc', cache: 'cache', availableDiskSpace: 5e9 },
    SecureStore: {
      getItemAsync: async (key) => { if (store.get(key) === 'unreadable') throw new Error('key lost'); return store.get(key) ?? null; },
      setItemAsync: secure('set', (k, v) => store.set(k, v)), deleteItemAsync: secure('delete', (k) => store.delete(k)),
    },
    Platform: { OS: 'ios' }, OPTIONS: {}, AppState: listens, Linking: { ...listens, getInitialURL: async () => null },
    Alert: { alert: (title, text, buttons = []) => S.alerts.push({ title, text, press: (t) => buttons.find((b) => b.text === t).onPress?.() }) },
    fetch: (url, o) => { S.checks.push(o.headers.Authorization); return S.pc(); },
    setTimeout: (...a) => { const timer = setTimeout(...a); timer.unref?.(); return timer; },
    useRef: (v) => ({ current: v }), useCallback: (f) => f, useEffect: (f) => effects.push(f), setInterval: () => 0, clearInterval() {},
    forgetDays() {}, watch() {}, setTab() {}, setTrail() {}, setAi() {}, setGuide: (x) => { S.guide = x; }, setPairing: (p) => { S.paired = p; },
    setScanning: (x) => { S.scanning = typeof x === 'function' ? x(S.scanning) : x; },
  };
  const app = new Function(...Object.keys(ctx), CODE)(...Object.values(ctx));
  const ends = effects.map((f) => f());
  return { ...app, close: () => ends.forEach((f) => f()), stored: () => JSON.parse(store.get('pairing') ?? 'null') };
}
const paired = (p, files = new Map()) => ({ disk: files, store: new Map([['pairing', JSON.stringify(p)]]) });
const fresh = { ...zoe, password: ['new', 'code'].join('-') };
const off = async () => { throw new Error('off'); };

test('a new code of the same account is tried on the PC first: refused, the login that works stays', async () => {
  for (const status of [401, 403]) {
    const S = { pc: async () => ({ status }) }, app = launch(paired(zoe), S);
    await settle();
    app.onPaired(fresh);
    const waiting = S.scanning;
    await settle();
    assert.deepEqual([app.stored(), app.pairingRef.current], [zoe, zoe]);
    assert.deepEqual(S.checks, [logic.basicAuth(fresh.user, fresh.password)]);
    assert.deepEqual([S.alerts.length, S.alerts[0].title, waiting, S.scanning], [1, 'Code refusé', 'checking', true]); // it can scan again
    assert.ok(!S.alerts[0].text.includes(fresh.password));
  }
});

test('a new code the PC accepts replaces the old one, even while recording; the same password asks nothing', async () => {
  for (const status of [404, 200]) {
    const S = { pc: async () => ({ status }) }, app = launch(paired(zoe), S);
    await settle();
    app.rec.current = { prefix: 'x', part: 1 };
    app.onPaired(fresh); await settle();
    assert.deepEqual([app.stored(), app.pairingRef.current, S.alerts.length, S.scanning], [fresh, fresh, 0, false]);
    app.onPaired({ ...fresh }); await settle();
    assert.deepEqual([S.checks.length, S.alerts.length], [1, 0]);
  }
});

test('the PC does not answer, or with an error: the person chooses', async () => {
  for (const pc of [off, async () => ({ status: 502 })]) for (const [choice, after] of [['Garder l’ancien', zoe], ['Utiliser le nouveau', fresh]]) {
    const S = { pc }, app = launch(paired(zoe), S);
    await settle();
    app.onPaired(fresh); await settle();
    assert.deepEqual([S.alerts[0].title, app.stored(), S.scanning], ['PC injoignable', zoe, false]);
    S.alerts[0].press(choice); await settle();
    assert.deepEqual([app.stored(), app.pairingRef.current], [after, after]);
  }
});

test('an answer that comes too late changes nothing: scan cancelled, screen closed, pairing changed, another code read', async () => {
  assert.match(cut(read('./App.js'), 'function Scanner(', '  if (!permission)'), /'hardwareBackPress', \(\) => \{ onCancel\(\); return true; \}/);
  for (const late of [404, 401, null]) for (const meanwhile of ['cancel', 'close', 'pairing', 'code']) {
    const answers = [], S = { pc: () => new Promise((yes, no) => { answers.push(() => (late ? yes({ status: late }) : no(new Error('off')))); }) };
    const phone = launch(paired(zoe), S);
    await settle();
    phone.onPaired(fresh); await settle();
    if (meanwhile === 'cancel') { phone.cancel(); assert.equal(S.scanning, false); }
    if (meanwhile === 'close') phone.close();
    if (meanwhile === 'pairing') phone.pairingRef.current = { ...zoe };
    if (meanwhile === 'code') phone.onPaired({ ...zoe }); // the old one, read again
    await settle();
    answers[0](); await settle();
    assert.deepEqual([phone.stored(), S.alerts.length], [zoe, 0], `${late} ${meanwhile}`);
  }
});

// A phone with everything of KEPT, and a part that was being recorded when the app was killed.
const LOST = '2026-12-26_09-30-00 1.m4a';
const full = (more = []) => { const kept = paired(zoe, new Map([...phoneOf(), [`doc/ExpoAudio/${LOST}`, 'cut']])); more.forEach(([k, v]) => kept.store.set(k, v)); return kept; };
const NOTE = [['moving', JSON.stringify(next)]];
const untouched = ({ disk }) => KEPT.filter((k) => k !== 'recent.json').every((k) => disk.get(`${OLD}/${k}`) === k);
// Every file is at the new address, once, and nothing is left of the move.
const hasMoved = ({ disk, dirs, store }, note) => {
  const files = Object.fromEntries([...disk].filter(([k]) => k !== `${NEW}/recent.json`)); // written again by the app
  const all = [...KEPT.filter((k) => k !== 'recent.json').map((k) => [`${NEW}/${k}`, k]), [`${NEW}/queue/${LOST}`, 'cut'], ['doc/accounts/mia/queue/x 1.m4a', 'hers']];
  assert.deepEqual(files, Object.fromEntries(all), note);
  assert.ok(![...dirs].some((d) => d.startsWith(OLD)), `${note}: the old folder is back`);
  assert.deepEqual([JSON.parse(store.get('pairing')), store.has('moving')], [next, false], note);
};

test('a move to a new address killed at any step is finished by the next launch, without a scan', async () => {
  let left = 0, resumed = 0;
  for (; ; left++) {
    const kept = full(), S = { net: off }, app = launch(kept, S);
    await settle();
    app.onPaired(next); S.left = left; S.alerts[0].press('Continuer'); await settle();
    if (!S.dead) { hasMoved(kept, 'not killed'); break; }
    const noted = kept.store.has('moving') || kept.store.get('pairing') === JSON.stringify(next), T = { net: off };
    const again = launch(kept, T); await settle();
    if (!noted) { assert.ok(untouched(kept), `${left}`); continue; } // before the first write
    resumed++;
    hasMoved(kept, `killed at ${left}`);
    assert.deepEqual([again.pairingRef.current, T.paired, T.alerts.length], [next, next, 0], `${left}`);
  }
  assert.ok(left > KEPT.length + 6 && resumed === left - 1, `${left} ${resumed}`);
});

test('killed again while it finishes, at any step: the launch after that one ends it', async () => {
  for (let left = 0, dead = true; dead; left++) {
    const kept = full(NOTE), S = { net: off, left };
    launch(kept, S); await settle();
    dead = !!S.dead;
    launch(kept, { net: off }); await settle();
    hasMoved(kept, `${left}`);
  }
});

test('the files cannot be moved at launch: it opens with the old address, and tries again the next time', async () => {
  const kept = full(NOTE), S = { net: off, broken: (what) => what === 'move act-a.json' }, app = launch(kept, S);
  await settle();
  assert.deepEqual([app.pairingRef.current, S.paired, kept.store.has('moving'), S.alerts.length], [zoe, zoe, true, 0]);
  launch(kept, { net: off }); await settle();
  hasMoved(kept, 'at last');
});

test("'moving' of another account, unreadable, or already done: nothing moves, the app opens", async () => {
  const notes = ['{"url', 'null', '3', '{}', '', 'unreadable', ...[{ user: zoe.user, password: zoe.password }, at(next.url, { user: 'mia' }), at(next.url, { password: fresh.password }), zoe].map((x) => JSON.stringify(x))];
  for (const text of notes) {
    const kept = full([['moving', text]]), S = { net: off };
    launch(kept, S); await settle();
    assert.ok(untouched(kept), text);
    assert.deepEqual([S.paired, kept.store.has('moving')], [zoe, false], text);
  }
  const alone = { disk: new Map(), store: new Map(NOTE) }, S = {}, app = launch(alone, S); // no pairing at all
  await settle();
  assert.deepEqual([S.guide, app.pairingRef.current, alone.store.size], [true, null, 0]);
});

test('a write of the move fails: the first one, nothing has moved; the others, the next launch does them', async () => {
  for (const [broken, title] of [['set moving', 'Compte inchangé'], ['set pairing'], ['delete moving']]) {
    const kept = full(), S = { net: off }, app = launch(kept, S);
    await settle();
    S.broken = (what) => what === broken;
    app.onPaired(next); S.alerts[0].press('Continuer'); await settle();
    assert.equal(S.alerts[1]?.title, title, broken);
    assert.deepEqual(app.pairingRef.current, title ? zoe : next, broken);
    if (title) { assert.ok(untouched(kept)); continue; }
    launch(kept, { net: off }); await settle();
    hasMoved(kept, broken);
  }
});

test('the files cannot be moved while an upload hangs: it is cancelled, and what waits leaves for the old address at once', async () => {
  let hangs = true;
  const S = { net: (url, signal) => (signal.aborted ? off() : hangs ? new Promise((_, no) => { signal.addEventListener('abort', () => no(new Error('aborted'))); }) : 201) }, app = launch(full(), S);
  await settle();
  S.broken = (what) => what.endsWith('.m4a'); hangs = false;
  app.onPaired(next); S.alerts[0].press('Continuer'); await settle();
  assert.deepEqual([S.alerts[1].title, app.pairingRef.current, app.uploading.current, app.screen().errors], ['Compte inchangé', zoe, null, {}]);
  assert.deepEqual(app.queued(zoe), []);
  assert.ok(!S.puts.some((u) => u.startsWith(next.url)));
});

test('another pairing that succeeds drops a move left behind', async () => {
  const kept = full(), S = { net: off, broken: (what) => what === 'move act-a.json' }, app = launch(kept, S);
  await settle();
  app.onPaired(next); S.alerts[0].press('Continuer'); await settle();
  assert.deepEqual([S.alerts[1].title, kept.store.has('moving'), app.pairingRef.current], ['Compte inchangé', true, zoe]);
  const mia = at('http://pc-b.exemple.ts.net:8090/mia/', { user: 'mia' });
  app.onPaired(mia); S.alerts[2].press('Changer de compte'); await settle();
  assert.deepEqual([app.stored(), kept.store.has('moving')], [mia, false]);
});

test('a recording started while the new address is written down: nothing moves', async () => {
  const kept = full(), S = { net: off }, app = launch(kept, S);
  await settle();
  app.onPaired(next); S.alerts[0].press('Continuer');
  app.rec.current = { prefix: 'x', part: 1 };
  await settle();
  assert.equal(S.alerts[1].title, 'Enregistrement en cours');
  assert.ok(untouched(kept));
  assert.deepEqual([app.pairingRef.current, kept.store.has('moving')], [zoe, false]);
});

const toNew = (url) => url.startsWith(next.url);

test('an upload to the old address that never ends: cancelled by the move, everything leaves for the new one', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  for (const erasure of [false, true]) { // stuck on a part, or on an erasure
    const kept = full();
    if (!erasure) kept.disk.delete(`${OLD}/erase/erase-1.json`);
    const S = { net: (url, signal) => (toNew(url) ? 201 : new Promise((_, no) => { signal?.addEventListener('abort', () => no(new Error('aborted'))); })) };
    const app = launch(kept, S);
    await settle();
    const stuck = app.uploading.current;
    assert.equal(stuck.signal.aborted, false);
    app.onPaired(next); S.alerts[0].press('Continuer'); await settle();
    assert.equal(stuck.signal.aborted, true);
    assert.deepEqual(S.puts.filter(toNew).map((u) => u.slice(next.url.length)).sort(), [...KEPT.slice(0, 2).map((k) => k.slice(6)), LOST, ...(erasure ? ['erase-1.json'] : [])]);
    assert.deepEqual([app.queued(next), app.uploading.current, app.screen().errors, app.screen().sending], [[], null, {}, false]);
    assert.ok(![...kept.dirs].some((d) => d.startsWith(OLD)));
    t.mock.timers.tick(60000);
    assert.ok(!app.screen().notice?.includes('Ferme BigBro'));
  }
});

test('the cancel does nothing: said after 20 s, never while it records, and no longer once the queue is free', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] });
  let free;
  const S = { net: (url) => (toNew(url) ? 201 : new Promise((yes) => { free = () => yes(201); })) }, app = launch(full(), S);
  const told = () => !!app.screen().notice?.includes('Ferme BigBro, puis rouvre-le');
  await settle();
  app.onPaired(next); S.alerts[0].press('Continuer'); await settle();
  t.mock.timers.tick(19000); assert.equal(told(), false);
  app.rec.current = { prefix: 'x', part: 1 };
  for (let i = 0; i < 9; i++) { t.mock.timers.tick(20000); assert.equal(told(), false); }
  app.rec.current = null;
  t.mock.timers.tick(20000); assert.equal(told(), true);
  free(); await settle();
  assert.equal(told(), false);
});

test('an upload that ends after its account moved away leaves no folder; an account only changed keeps its first text', async () => {
  const mia = at('http://pc-b.exemple.ts.net:8090/mia/', { user: 'mia' }), [name] = KEPT.map((k) => k.slice(6));
  for (const [to, button] of [[next, 'Continuer'], [mia, 'Changer de compte']]) {
    let end;
    const kept = paired(zoe, new Map([[`${OLD}/queue/${name}`, 'x']]));
    const S = { net: (url) => (url.startsWith(zoe.url) ? new Promise((yes) => { end = () => yes(201); }) : 201) }, app = launch(kept, S);
    await settle();
    app.onPaired(to); S.alerts[0].press(button); await settle();
    end(); await settle();
    assert.deepEqual(app.pairingRef.current, to);
    if (to === next) assert.ok(![...kept.dirs].some((d) => d.startsWith(OLD)));
    else assert.equal(JSON.parse(kept.disk.get(`${OLD}/first-text.json`)).since, name);
  }
});
