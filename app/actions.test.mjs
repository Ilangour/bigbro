import { test } from 'node:test';
import assert from 'node:assert/strict';
import { applyActs, fromTicks, localIso, nameAct, newActs, stateAct, toSend, unheard } from './actions.js';

const task = (id, what, more) => ({ id, what, since: '2026-12-20', ...more });
const board = (more, top) => ({
  updated: '', ...top,
  projects: [{ id: 'shop', name: 'Shop', people: ['Mya', 'Mia', 'léo'], mine: [task('t1', 'Envoyer le devis à Mia'), task('t2', 'Trier la réserve')], theirs: [task('w3', 'Rappeler', { from: 'Mya' })],
    decisions: [], done: [{ what: 'Old', date: '2026-12-01' }], episodes: [{ date: '2026-12-20', start: '09:00', people: ['Mya', 'Mia'] }], ...more }],
});
const at = (h, m = 0) => new Date(2026, 11, 24, h, m).getTime();
const whats = (b, list) => b.projects[0][list].map((t) => t.what);
const decide = (list, when, b = board()) => newActs(list(b.projects[0]), null, when);

test('an act: its own hour, always later than the one before', () => {
  const [a, b] = newActs([nameAct('Mya', 'Mia'), nameAct('Mya', null)], null, at(18));
  assert.match(a.at, /^2026-12-24T18:00:00\.000[+-]\d\d:\d\d$/);
  assert.equal(Date.parse(a.at), at(18));
  assert.match(a.id, /^[a-z0-9]{16}$/);
  assert.ok(a.id !== b.id && Date.parse(b.at) > Date.parse(a.at));
  const [c] = newActs([nameAct('Mya', 'Mia')], b.at, at(9)); // the clock went back
  assert.ok(Date.parse(c.at) > Date.parse(b.at));
  assert.equal(localIso(at(9, 5)).slice(0, 19), '2026-12-24T09:05:00');
});

test('shown at once, and until the PC has heard it, whatever the order', () => {
  const raw = board(), before = JSON.stringify(raw);
  const [done] = decide((p) => [stateAct(p, p.mine[0], 'done')], at(18));
  const [refused] = decide((p) => [stateAct(p, p.theirs[0], 'refused')], at(18, 1));
  const shown = applyActs(raw, [refused, done]);
  assert.deepEqual([whats(shown, 'mine'), whats(shown, 'theirs'), whats(shown, 'done'), whats(shown, 'refused')], [['Trier la réserve'], [], ['Envoyer le devis à Mia', 'Old'], ['Rappeler']]);
  assert.equal(JSON.stringify(raw), before);
  assert.deepEqual(whats(applyActs(board({}, { heard: ['other'] }), [done]), 'mine'), ['Trier la réserve']); // an old board does not bring it back
  assert.deepEqual(unheard({ heard: [done.id] }, [done, refused]), [refused]);
  const [open] = decide((p) => [stateAct(p, p.mine[0], 'open')], at(19));
  const undone = applyActs(raw, [open, done]);
  assert.deepEqual(undone.projects[0].mine, raw.projects[0].mine);
  assert.deepEqual(whats(undone, 'done'), ['Old']);
});

test('the right task: by id and text, else by its words, never one said later', () => {
  const [done] = decide((p) => [stateAct(p, p.mine[0], 'done')], at(18));
  const mine = (...tasks) => whats(applyActs(board({ mine: tasks }), [done]), 'mine');
  assert.deepEqual(mine(task('t1', 'Autre chose')), ['Autre chose']); // the ids started again
  assert.deepEqual(mine(task('t9', 'À Mia, envoyer le devis')), []);
  assert.deepEqual(mine(task('t9', 'Envoyer le devis à Mia', { since: '2026-12-26' })), ['Envoyer le devis à Mia']);
  assert.deepEqual(mine(task('t9', 'Envoyer le devis à Mia', { since: '2026-12-24', source: { date: '2026-12-24', time: '19:00:00' } })), ['Envoyer le devis à Mia']);
  assert.deepEqual(mine(task('t1', 'Envoyer le devis à Mia'), task('t9', 'Envoyer le devis à Mia', { since: '2026-12-24' })), ['Envoyer le devis à Mia']);
});

test('what the AI closed: put back, unless it was closed again since', () => {
  const closed = board({ mine: [], refused: [task('t1', 'Envoyer le devis à Mia', { date: '2026-12-24', at: '2026-12-24T12:00:00', by: 'ai' })] });
  const open = (h) => decide((p) => [{ ...stateAct(p, p.refused[0], 'open'), seen: undefined }], at(h), closed);
  const abroad = decide((p) => [stateAct(p, p.refused[0], 'open')], at(6), closed); // the clock of the phone is behind: it was seen closed
  assert.deepEqual(whats(applyActs(closed, abroad), 'mine'), ['Envoyer le devis à Mia']);
  assert.deepEqual(applyActs(closed, open(13)).projects[0].mine, [task('t1', 'Envoyer le devis à Mia')]);
  assert.deepEqual(whats(applyActs(closed, open(11)), 'refused'), ['Envoyer le devis à Mia']);
});

test('names: merged, undone, a loop stops; capitals alone are the same person', () => {
  const people = (acts, top) => applyActs(board({}, top), acts).projects[0].people;
  const [merge, undo] = newActs([nameAct('Mya', 'Mia'), nameAct('Mya', null)], null, at(18));
  assert.deepEqual(people([]), ['Mya', 'Mia', 'Léo']);
  const shown = applyActs(board(), [merge]);
  assert.deepEqual([shown.projects[0].people, shown.projects[0].theirs[0].from, shown.projects[0].episodes[0].people, shown.names], [['Mia', 'Léo'], 'Mia', ['Mia'], { Mya: 'Mia' }]);
  assert.deepEqual(people([undo, merge]), ['Mya', 'Mia', 'Léo']);
  assert.deepEqual(people(newActs([nameAct('Mya', 'Mia'), nameAct('Mia', 'Mia Roche'), nameAct('Mia Roche', 'Mya')], null, at(18))), ['Mya', 'Léo']);
  assert.deepEqual(applyActs(board({ people: ['Mia'] }, { names: { Mya: 'Mia' } }), [undo]).apart, [{ heard: 'Mya', was: 'Mia' }]); // only the PC can tell them apart
});

test('first launch: the ticks of the phone become acts; oldest sent first, once', () => {
  const acts = newActs(fromTicks({ 'shop|Trier la réserve': true, 'shop|Gone': true }, board()), null, at(18));
  assert.deepEqual(acts.map((a) => [a.entry, a.text, a.to, a.source]), [['t2', 'Trier la réserve', 'done', null]]);
  const many = newActs(Array.from({ length: 250 }, () => nameAct('a', 'b')), null, at(18)).reverse();
  const first = toSend(many, new Set());
  assert.equal(first.length, 200);
  assert.equal(first[0], many.at(-1));
  assert.deepEqual(toSend(many, new Set(first.map((a) => a.id))), []); // the others once these are heard
});
