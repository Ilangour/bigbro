import { test } from 'node:test';
import assert from 'node:assert/strict';
import { PART_S, pairingLink, recordingPrefix, partName, msUntilPartEnd, parsePairing, uploadUrl, basicAuth, outcome, sendAll, dayLabel, matches, timeline, peopleOf, pcState, spoken, speakerName, excerpt, looksLikeKey, accountId, accountName, deletedOn, partsToErase } from './logic.js';

test('names match what the transcriber parses', () => {
  const prefix = recordingPrefix(new Date(2026, 11, 2, 9, 5, 7));
  assert.equal(prefix, '2026-12-02_09-05-07');
  assert.equal(partName(prefix, 3), '2026-12-02_09-05-07 3.m4a');
  assert.equal(PART_S, 900);
});

test('a late rotation does not shift the next parts', () => {
  const start = 1_000_000;
  assert.equal(msUntilPartEnd(start, 1, start), 900_000);
  // part 1 rotated 3 s late: part 2 still ends at start + 30 min
  assert.equal(msUntilPartEnd(start, 2, start + 903_000), 897_000);
  assert.equal(msUntilPartEnd(start, 1, start + 999_999), 0);
});

test('pairing', () => {
  assert.deepEqual(parsePairing('{"url":"http://pc.tail1.ts.net:8090","user":"bigbro","password":"x"}'),
    { url: 'http://pc.tail1.ts.net:8090/', user: 'bigbro', password: 'x' });
  const p = { url: 'http://pc.tail1.ts.net:8090/', user: 'bigbro', password: 'a b&c=d' };
  assert.deepEqual(parsePairing(pairingLink(p)), p);
  assert.throws(() => parsePairing('https://example.com'), /pas celui de BigBro/);
  assert.throws(() => parsePairing('bigbro://pair?c=%7Bbad'), /pas celui de BigBro/);
  assert.throws(() => parsePairing('{"url":"ftp://pc","user":"a","password":"b"}'), /pas celui de BigBro/);
});

test('upload request', () => {
  assert.equal(uploadUrl('http://pc:8090/', '2026-12-02_09-05-07 3.m4a'), 'http://pc:8090/2026-12-02_09-05-07%203.m4a');
  assert.equal(basicAuth('bigbro', 'pw'), 'Basic ' + Buffer.from('bigbro:pw').toString('base64'));
});

test('outcome of a PUT', () => {
  assert.equal(outcome(201).done, true);
  assert.equal(outcome(204).done, true);
  assert.equal(outcome(401).stop, true);
  assert.deepEqual([outcome(500).done, outcome(500).stop], [false, false]);
  assert.equal(outcome(200).done, false); // not a WebDAV "created": do not delete the file
});

test('sendAll: retries later on network errors, stops on refused login', async () => {
  const answers = { a: 201, b: 'offline', c: 503, d: 204 };
  const r = await sendAll(['a', 'b', 'c', 'd'], async (n) => {
    if (answers[n] === 'offline') throw new TypeError('Network request failed');
    return answers[n];
  });
  assert.deepEqual(r.sent, ['a', 'd']);
  assert.deepEqual(Object.keys(r.failed), ['b', 'c']);
  assert.equal(r.stopped, false);

  const calls = [];
  const s = await sendAll(['a', 'b', 'c'], async (n) => { calls.push(n); return 401; });
  assert.deepEqual(calls, ['a']);
  assert.equal(s.stopped, true);
});

test('dashboard: dates, search, timeline and people', () => {
  const now = new Date(2026, 11, 24, 8);
  assert.equal(dayLabel('2026-12-24', now), "Aujourd'hui");
  assert.equal(dayLabel('2026-12-23', now), 'Hier');
  assert.equal(dayLabel('2026-12-08', now), 'Mardi 8 déc.');
  const ep = (date, start, people) => ({ date, start, people, title: 'Étude' });
  const p = { id: 'a', people: ['Zoé'], theirs: [{ from: 'Max', what: 'x' }], episodes: [ep('2026-12-08', '09:00', ['Zoé']), ep('2026-12-09', '08:00', ['Léo']), ep('2026-12-09', '10:00', ['Zoé'])] };
  assert.ok(matches(p, 'etude zoe') && matches(p, '') && !matches(p, 'etude absent'));
  assert.deepEqual(timeline([p]).map(([d, l]) => [d, l.map((x) => x.e.start)]), [['2026-12-09', ['10:00', '08:00']], ['2026-12-08', ['09:00']]]);
  const people = peopleOf([p]);
  assert.deepEqual(people.map((x) => [x.name, x.episodes.length, x.awaited.length]), [['Zoé', 2, 0], ['Léo', 1, 0], ['Max', 0, 1]]);
});

test('the PC check tells a wrong login from an unreachable PC', () => {
  assert.ok(pcState(404).ok);
  assert.match(pcState(401).text, /QR/);
  assert.match(pcState(null).text, /Tailscale/);
  assert.ok(pcState(503).error);
});

test('days: length of speech and names of the voices', () => {
  assert.deepEqual([20, 720, 4800, 3600].map(spoken), ['1 min', '12 min', '1 h 20', '1 h 00']);
  assert.deepEqual(['ilan', 'SPEAKER_00', null, 'unknown', 'marie'].map((w) => speakerName(w, 'ilan')), ['Toi', 'Voix 1', 'Voix inconnue', 'Voix inconnue', 'Marie']);
});

test('search: the excerpt starts where the word is', () => {
  const p = '2026-12-15 15:02\nilan : Bonjour.\nSPEAKER_01 : Le quai Élevé.\nilan : Oui.';
  assert.equal(excerpt(p, 'eleve', 'ilan'), 'Voix 2 : Le quai Élevé.\nToi : Oui.');
  assert.equal(excerpt(p, 'autre', 'ilan').split('\n')[0], 'Toi : Bonjour.');
});

test('an API key is recognised before it is sent', () => {
  assert.ok(looksLikeKey(` sk-ant-${'x'.repeat(40)}\n`));
  assert.ok(!looksLikeKey('sk-ant-') && !looksLikeKey('hello') && !looksLikeKey(`sk-ant-${'x'.repeat(30)} rm`));
});

test('accounts: never the same folder, and a name the person recognises', () => {
  const at = (url, user) => ({ url, user, password: 'x' });
  const owner = at('http://pc.tail1.ts.net:8090/', 'bigbro'), guest = at('http://pc.tail1.ts.net:8090/loic/', 'loic');
  const all = [owner, guest, at('http://pc2.tail1.ts.net:8090/loic/', 'loic'), at('http://pc.tail1.ts.net:8090/a_b/', 'a_b'), at('http://pc.tail1.ts.net:8090/a-b/', 'a-b')];
  assert.equal(new Set(all.map(accountId)).size, all.length);
  assert.ok(all.every((p) => /^[\w.-]+$/.test(accountId(p))));
  assert.equal(accountId({ ...guest, password: 'new' }), accountId(guest)); // a new password is the same account
  assert.deepEqual([owner, guest, at('http://100.1.2.3:8090/', 'bigbro')].map(accountName),
    ['Propriétaire du PC, sur pc', 'Loic, sur pc', 'Propriétaire du PC, sur 100.1.2.3']);
});

test('audio: when it is deleted, and what is not', () => {
  const now = Date.UTC(2026, 11, 25, 12), h = 36e5, choice = { audio: 'delete', since: null, keep: ['k'] };
  const audio = { name: 'a', transcribed: now - 2 * h };
  assert.equal(deletedOn(audio, choice, now), 'dans 22 h');
  assert.equal(deletedOn({ ...audio, transcribed: now - 30 * h }, choice, now), 'd’un moment à l’autre');
  assert.equal(deletedOn({ ...audio, name: 'k' }, choice, now), null);
  assert.equal(deletedOn({ ...audio, transcribed: null }, choice, now), null);
  assert.equal(deletedOn(audio, { ...choice, audio: 'keep' }, now), null);
  assert.equal(deletedOn(audio, { ...choice, since: new Date(now - h).toISOString() }, now), null);
});

test('erase the last 15 minutes: every part that holds some of them', () => {
  const m = 60_000, part = (name, a, b) => ({ name, startMs: a * m, endMs: b * m });
  const parts = [part('1', 0, 15), part('2', 15, 30), part('3', 30, 34)];
  assert.deepEqual(partsToErase(parts, 34 * m), { names: ['2', '3'], from: 15 * m });
  assert.deepEqual(partsToErase(parts, 45 * m), { names: ['3'], from: 30 * m }); // part 2 ended exactly 15 min ago
  assert.deepEqual(partsToErase(parts, 60 * m), { names: [], from: null });
});
