import { test } from 'node:test';
import assert from 'node:assert/strict';
import { PART_S, pairingLink, recordingPrefix, partName, msUntilPartEnd, parsePairing, uploadUrl, basicAuth, outcome, sendAll, dayLabel, matches, timeline, peopleOf, pcState, spoken, speakerName, excerpt, looksLikeKey, accountId, accountName, deletedOn, audioFate, olderAudios, leavingWithTheRest, givesTime, nextAudios, allAudios, keepAll, keepAudio, NO_CHOICE, partsToErase, daysTo, dueLabel, agenda, dueShort, saidLabel, snapshot, news, openMark, dueChoices, typedDay, awaitedFrom } from './logic.js';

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
  assert.equal(dayLabel('2026-12-24', now), 'Aujourd’hui');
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

test('audio: the PC says when it leaves', () => {
  const now = Date.UTC(2026, 11, 25, 12), h = 36e5, choice = { audio: 'delete', since: null, keep: ['k'] };
  const audio = { name: 'a', transcribed: now - 72 * h, leaves: now + 5 * h, empty: false };
  assert.equal(deletedOn(audio, choice, now), 'dans 5 h');
  assert.equal(deletedOn({ ...audio, leaves: now - 1 }, choice, now), 'd’un moment à l’autre');
  assert.equal(deletedOn({ ...audio, leaves: null }, choice, now), 'dans 24 h'); // the choice has just changed
  assert.equal(deletedOn(audio, { ...choice, audio: 'keep' }, now), null); // and here the other way
  const older = { ...choice, since: new Date(now - h).toISOString() };
  assert.deepEqual([
    [audio, choice], [{ ...audio, name: 'k' }, choice], [{ ...audio, transcribed: null, leaves: null, empty: true }, choice],
    [{ ...audio, transcribed: null, leaves: null }, choice], [audio, older], [audio, { ...choice, audio: 'keep' }],
    [{ name: 'a', transcribed: now - 72 * h }, choice], // older PC
  ].map(([a, s]) => audioFate(a, s, now)), ['supprimé dans 5 h', 'gardé', 'gardé, aucun mot écrit', 'gardé, pas de texte',
    'gardé, plus ancien que ton choix', '', 'supprimé d’un moment à l’autre']);
  assert.equal(givesTime([audio]), true);
  assert.equal(givesTime([{ name: 'a', transcribed: now }]), false);
});

test('audio: those already there leave only if asked, and can stay', () => {
  const now = Date.UTC(2026, 11, 25, 12), h = 36e5, names = (list) => list.map((a) => a.name);
  const audios = [['old', 50], ['young', 2], ['ticked', 50]].map(([name, ago]) => ({ name, transcribed: now - ago * h, leaves: null, empty: false }));
  audios.push({ name: 'empty', transcribed: null, leaves: null, empty: true });
  const later = { name: 'later', transcribed: now + h, leaves: now + 25 * h, empty: false };
  let s = nextAudios(audios, now)(keepAudio('ticked', true)(NO_CHOICE));
  assert.ok(audios.every((a) => !deletedOn(a, s, now)) && deletedOn(later, s, now));
  assert.deepEqual(names(olderAudios([...audios, later], s)), ['old', 'young']);
  assert.deepEqual(names(leavingWithTheRest([...audios, later], s, now)), []);
  s = allAudios(now)(s);
  assert.equal(s.since, null);
  assert.deepEqual(names(olderAudios([...audios, later], s)), []);
  assert.deepEqual(names(leavingWithTheRest([...audios, later], s, now + 2 * h)), ['old', 'young']);
  assert.deepEqual(names(leavingWithTheRest([later], s, now + 2 * h)), []); // they left: nothing more to keep
  assert.deepEqual(names(leavingWithTheRest([...audios, later], { ...s, all: undefined }, now)), ['old']); // asked from an older app
  s = nextAudios(audios, now - h * 90)(s); // the clock of the phone is late: still none of them
  assert.ok(audios.every((a) => !deletedOn(a, s, now)));
  // Applied to what another phone wrote: its ticks and what a newer app may add stay
  const other = { audio: 'delete', since: null, keep: ['x'], more: 1 };
  assert.deepEqual(keepAudio('y', true)(keepAudio('y', true)(other)), { ...other, keep: ['x', 'y'] });
  assert.deepEqual(keepAudio('y', false)(other), other);
  assert.deepEqual(keepAll(other), { ...other, audio: 'keep' });
});

test('erase the last 15 minutes: every part that holds some of them', () => {
  const m = 60_000, part = (name, a, b) => ({ name, startMs: a * m, endMs: b * m });
  const parts = [part('1', 0, 15), part('2', 15, 30), part('3', 30, 34)];
  assert.deepEqual(partsToErase(parts, 34 * m), { names: ['2', '3'], from: 15 * m });
  assert.deepEqual(partsToErase(parts, 45 * m), { names: ['3'], from: 30 * m }); // part 2 ended exactly 15 min ago
  assert.deepEqual(partsToErase(parts, 60 * m), { names: [], from: null });
});

const project = (id, more) => ({ id, name: id, health: 'on', mine: [], theirs: [], decisions: [], ...more });
const due = (what, due_on) => ({ what, since: '2026-12-01', due_on });
const titles = (tasks, now) => agenda([project('a', { mine: tasks })], () => true, now).map((s) => [s.title, s.items.map((i) => i.t.what)]);

test('due dates in words, around midnight and the new year', () => {
  const now = new Date(2026, 11, 30, 23, 59);
  assert.deepEqual(['2026-12-28', '2026-12-29', '2026-12-30', '2026-12-31', '2027-01-05'].map((d) => dueLabel(d, now)),
    ['En retard de 2 jours', 'En retard de 1 jour', 'Aujourd’hui', 'Demain', 'Mardi 5 janv.']);
  assert.equal(dueLabel('2026-12-31', new Date(2026, 11, 31, 0, 0)), 'Aujourd’hui');
  assert.equal(dueLabel('2027-12-24', new Date(2026, 11, 26)), 'Vendredi 24 déc. 2027'); // "24/12" typed two days late
  assert.equal(dueShort({ due_on: '2027-12-24' }, new Date(2026, 11, 26)).text, '24 déc. 2027');
  assert.equal(daysTo('2027-03-29', new Date(2027, 2, 27, 23)), 2); // the clocks change in between
  assert.deepEqual(['2026-02-31', '2026-13-05', 'mardi', '', null, undefined].map((d) => daysTo(d, now)), [null, null, null, null, null, null]);
});

test('agenda: by urgency, and no task is lost', () => {
  const tasks = [due('monday', '2027-01-04'), due('sunday', '2027-01-03'), { what: 'old', since: '2026-12-01', due: 'mardi' }, due('friday', '2027-01-01'), due('late', '2026-12-30'), due('later', '2026-12-20'), due('today', '2026-12-31'), due('bad', '2026-02-31')];
  assert.deepEqual(titles(tasks, new Date(2026, 11, 31, 8)), [ // a Thursday
    ['En retard', ['later', 'late']], ['Aujourd’hui', ['today']], ['Cette semaine', ['friday', 'sunday']], ['Plus tard', ['monday']], ['Sans date', ['old', 'bad']]]);
  assert.deepEqual(titles([due('sunday', '2027-01-03'), due('monday', '2027-01-04')], new Date(2027, 0, 3, 23, 59)), [['Aujourd’hui', ['sunday']], ['Plus tard', ['monday']]]);
  assert.deepEqual(titles([due('sunday', '2027-01-03'), due('monday', '2027-01-04'), due('next', '2027-01-10')], new Date(2027, 0, 4)),
    [['En retard', ['sunday']], ['Aujourd’hui', ['monday']], ['Cette semaine', ['next']]]);
  assert.deepEqual(agenda([project('a', { mine: tasks })], () => false), []);
});

test('news: only what was not there at the last "Tout est vu"', () => {
  const board = (...projects) => ({ projects });
  const before = board(project('a', { mine: [{ what: 'x' }], theirs: [{ from: 'Zoé', what: 'y' }], decisions: [{ text: 'z', lean: true }] }), project('b'));
  assert.deepEqual(news(before, null), []); // first launch
  const seen = JSON.parse(JSON.stringify(snapshot(before)));
  assert.deepEqual(news(before, seen), []);
  assert.deepEqual(news(board(project('b')), seen), []); // gone is not news
  const same = board(project('a', { mine: [{ id: 't1', what: 'x' }], theirs: [{ id: 'w2', from: 'Zoé', what: 'y' }], decisions: [{ id: 'd3', text: 'z' }] }));
  assert.deepEqual(news(same, seen).map((n) => n.kind), ['Décision']); // ids that arrive later are not news, a settled decision is
  const after = board(project('a', { mine: [{ what: 'x' }, { what: 'new' }], theirs: [{ from: 'Max', what: 'new' }] }), project('b', { health: 'off', blocker: 'Stuck' }));
  assert.deepEqual(news(after, seen).map((n) => [n.p.id, n.kind, n.text]), [['b', 'Bloqué', 'Stuck'], ['a', 'À faire', 'new'], ['a', 'Attendu de Max', 'new']]);
  assert.deepEqual(news(after, snapshot(after)), []);
  assert.equal(news(board(project('a', { theirs: [{ from: 'Odile', what: 'w' }] })), seen)[0].kind, 'Attendu d’Odile');
});

test('a due date and the moment it was said cannot be confused', () => {
  const now = new Date(2026, 11, 25, 9); // a Friday
  const short = (due_on) => dueShort({ due_on }, now)?.text;
  assert.deepEqual(['2026-12-23', '2026-12-25', '2026-12-26', '2026-12-29', '2026-12-31', '2027-01-01', '2027-01-07'].map(short),
    ['2 j de retard', 'aujourd’hui', 'demain', 'mardi', 'jeudi', '1 janv.', '7 janv.']);
  assert.deepEqual(dueShort({ due_on: '2026-12-23' }, now), { text: '2 j de retard', late: true, spoken: 'en retard de 2 jours' });
  assert.equal(dueShort({ due: 'mardi', due_on: 'mardi' }, now).text, 'pour mardi');
  assert.equal(dueShort({ due: null }, now), null);
  const words = (due) => { const x = dueShort({ due }, now); assert.equal(x.spoken, x.text); return x.text; };
  for (const due of ['avant la fin du mois de janvier', 'd’ici vendredi', 'd\'ici vendredi', 'après les fêtes', 'dans 15 jours', 'dès lundi', 'fin janvier', 'début mars', 'courant mars', 'Avant Noël', 'DÈS LUNDI', 'fin']) assert.equal(words(due), due);
  assert.deepEqual(['mardi', 'finances', 'dansant', 'débuts'].map(words), ['pour mardi', 'pour finances', 'pour dansant', 'pour débuts']); // only a whole word
  assert.deepEqual(['mardi', 'dans 15 jours', 'avant la fin du mois'].map((due) => dueShort({ due }, now).long), [false, false, true]);
  const said = (date, time) => saidLabel({ source: { date, time } }, undefined, now);
  assert.deepEqual([said('2026-12-25', '09:12:03'), said('2026-12-24', '17:45:00'), said('2026-12-18', '10:00:00')], ['dit à 09:12', 'dit hier, 17:45', 'dit le 18 déc.']);
  assert.equal(saidLabel({ date: '2026-12-24', source: { date: '2026-12-24', time: '17:40:00' } }, 'décidé', now), 'décidé hier, 17:40');
  assert.deepEqual(['2026-12-25', '2026-12-24', '2026-12-01', 'x'].map((since) => saidLabel({ since }, 'dit', now)), ['dit aujourd’hui', 'dit hier', 'dit le 1 déc.', null]);
});

test('news: what the AI closed, until it is seen; a name has a capital and one line', () => {
  const closed = (by) => ({ projects: [project('a', { done: [{ what: 'x', date: '2026-12-24', at: '2026-12-24T10:00:00', by }], refused: [{ what: 'y', date: '2026-12-24', at: '2026-12-24T10:00:00', by }] })] });
  const seen = snapshot({ projects: [project('a')] });
  assert.deepEqual(news(closed('ai'), seen).map((n) => [n.kind, n.text]), [['Fini d’après ce qui a été dit', 'x'], ['Enlevé d’après ce qui a été dit', 'y']]);
  assert.deepEqual([news(closed('you'), seen), news(closed('ai'), snapshot(closed('ai')))], [[], []]);
  // Seen with the version that said "Enlevé, remplacé par autre chose"
  const at = '2026-12-24T10:00:00', older = { ...closed('ai').projects[0], older: { done: 0, refused: 1 } };
  assert.deepEqual(news(closed('ai'), { entries: [`a|Fini|x${at}`, `a|Enlevé,|y${at}`], blocked: [] }), []);
  assert.deepEqual(news({ projects: [older] }, { entries: [`a|Fini|x${at}`], blocked: [], from: { 'a|Enlevé,': '2026-12-24T11:00:00' } }), []);
  assert.deepEqual(snapshot({ projects: [older] }).from, { 'a|Enlevé,': at });
  const back = { projects: [project('a', { mine: [{ what: 'x' }] })] };
  assert.deepEqual(news(back, { ...seen, entries: [openMark(back.projects[0], { what: 'x' })] }), []); // put back by the person
  const names = peopleOf([{ people: ['odile', 'Odile', 'leo'], theirs: [{ from: 'ODILE', what: 'z' }], episodes: [{ date: '2026-12-24', start: '09:00', people: ['odile', 'Odile'] }] }]);
  assert.deepEqual(names.map((x) => [x.name, x.episodes.length, x.awaited.length]), [['Odile', 1, 1], ['Leo', 0, 0]]);
});

test('a corrected task is not news, neither before nor after; nor an older one that comes back at the end', () => {
  const board = (x, more) => ({ projects: [project('a', { mine: [x], ...more })] });
  const seen = snapshot(board({ id: 't1', what: 'x' }));
  assert.deepEqual(news(board({ id: 't1', what: 'y', was: 'x' }), seen), []);
  assert.deepEqual(news(board({ id: 't1', what: 'x' }), snapshot(board({ id: 't1', what: 'y', was: 'x' }))), []);
  const done = (...hours) => ({ done: hours.map((h) => ({ what: `n${h}`, date: '2026-12-24', at: `2026-12-24T${h}:00:00`, by: 'ai' })), older: { done: 1, refused: 0 } });
  const before = JSON.parse(JSON.stringify(snapshot(board({ what: 'x' }, done(12, 11)))));
  assert.deepEqual(news(board({ what: 'x' }, done(13, 12, 11, 10)), before).map((n) => n.text), ['n13']);
});

test('nobody and a role are not people; who is not known is said in words', () => {
  const p = project('a', { people: ['Zoé', '?'], theirs: [{ from: '?', what: 'x', role: true }, { from: 'Fournisseur de pneus', what: 'y', role: true }, { from: '?', what: 'z' }, { from: 'Livreur', what: 'old board' }], episodes: [] });
  assert.deepEqual(peopleOf([p]).map((x) => x.name), ['Livreur', 'Zoé']);
  assert.deepEqual(news({ projects: [p] }, snapshot({ projects: [] })).map((n) => n.kind), ['On ne sait pas qui', 'Attendu de Fournisseur de pneus', 'On ne sait pas qui', 'Attendu de Livreur']);
  assert.deepEqual(news({ projects: [p] }, { entries: ['a|Attendu|x', 'a|Attendu|y', 'a|Attendu|z', 'a|Attendu|old board'], blocked: [] }), []); // seen with an earlier version
  assert.equal(awaitedFrom({ from: 'Léo' }), 'Léo');
});

test('another due date: a week by name, or typed', () => {
  const now = new Date(2026, 11, 26, 23, 30); // a Saturday
  assert.deepEqual(dueChoices(now).map((x) => x.join(' ')), ['2026-12-26 Aujourd’hui', '2026-12-27 Demain', '2026-12-28 Lundi', '2026-12-29 Mardi', '2026-12-30 Mercredi', '2026-12-31 Jeudi', '2027-01-01 Vendredi']);
  assert.deepEqual(['12/01', '26/12', '25/12', '1-2', '29.02', '3/4/28', '12 01 2027', ' 5/1 '].map((t) => typedDay(t, now)),
    ['2027-01-12', '2026-12-26', '2027-12-25', '2027-02-01', '2028-02-29', '2028-04-03', '2027-01-12', '2027-01-05']);
  assert.deepEqual(['31/02', '5/13', '0/1', '12', '12/', 'mardi', '', '29/02/2027'].map((t) => typedDay(t, now)), Array(8).fill(null));
});
