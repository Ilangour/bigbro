import { test } from 'node:test';
import assert from 'node:assert/strict';
import { applyActs, editAct, fromTicks, localIso, nameAct, newActs, stateAct, toSend, unheard } from './actions.js';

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

// The same cases as test_dashboard.py.
const O = 'Envoyer le devis à Mia', W = 'Envoyer le devis à Maya', spoken = (date, time) => ({ date, time, text: 'x' });
const dated = (more) => board({ mine: [task('t1', O, { due: 'lundi', due_on: '2026-12-28', source: spoken('2026-12-23', '09:00:00'), ...more }), task('t2', 'Trier la réserve')] }, { can: ['edit'] });
const first = (b, list = 'mine') => { const { what, was, due, due_on } = b.projects[0][list][0]; return [what, was, due, due_on]; };
// Each step is decided on what the steps before it show, as in the app.
const steps = (from, ...list) => list.reduce((acts, [make, h, m]) => {
  const p = applyActs(from, acts).projects[0];
  return [...acts, ...newActs([make(p, [...p.mine, ...p.done, ...p.refused].find((t) => t.id === 't1'))], null, at(h, m))];
}, []);
const words = (what) => (p, t) => editAct(p, t, what), day = (due_on) => (p, t) => editAct(p, t, t.what, due_on), to = (x) => (p, t) => stateAct(p, t, x);

test('an edit: only what changed, about the words of the AI', () => {
  const p = dated().projects[0], [t] = p.mine;
  assert.deepEqual(editAct(p, t, `  ${W}\n `, '2026-12-28'), { set: 'edit', project: 'shop', entry: 't1', text: O, source: { date: '2026-12-23', time: '09:00:00' }, what: W });
  assert.deepEqual([editAct(p, { ...t, what: W, was: O }, W, null).due_on, editAct(p, { ...t, what: W, was: O }, W, null).text], [null, O]);
  assert.deepEqual([editAct(p, t, O), editAct(p, t, ' '), editAct(p, p.mine[1], 'Trier la réserve', null)], [null, null, null]);
  assert.equal(editAct(p, { ...t, due_on: undefined }, O, null).due_on, null); // "lundi", without a day, can be removed
  assert.equal([...editAct(p, t, '😀'.repeat(400)).what].length, 300);
});

test('a corrected task: words, date, both, no date, twice, back to the first words', () => {
  const raw = dated(), before = JSON.stringify(raw), show = (...list) => first(applyActs(raw, steps(raw, ...list)));
  assert.deepEqual(show([words(W), 18]), [W, O, 'lundi', '2026-12-28']);
  assert.deepEqual(show([day('2027-01-12'), 18]), [O, undefined, undefined, '2027-01-12']);
  assert.deepEqual(show([(p, t) => editAct(p, t, W, '2027-01-12'), 18]), [W, O, undefined, '2027-01-12']);
  assert.deepEqual(show([day('2027-01-12'), 18], [words(W), 19]), [W, O, undefined, '2027-01-12']);
  assert.deepEqual(show([day(null), 18]), [O, undefined, undefined, undefined]);
  assert.deepEqual(show([words(W), 18], [(p, t) => editAct(p, t, 'Autre', '2027-01-13'), 19]), ['Autre', O, undefined, '2027-01-13']);
  assert.deepEqual(show([words(W), 18], [words(O), 19]), [O, undefined, 'lundi', '2026-12-28']);
  assert.equal(JSON.stringify(raw), before);
});

test('the AI hears another date after the correction: its date, the words of the person', () => {
  const acts = steps(dated(), [words(W), 18], [day('2027-01-12'), 18, 1]);
  const heard = (date, time) => first(applyActs(dated({ due: undefined, due_on: '2026-12-30', source: spoken(date, time) }), acts));
  assert.deepEqual(heard('2026-12-24', '12:00:00'), [W, O, undefined, '2027-01-12']); // said before
  assert.deepEqual(heard('2026-12-25', '09:00:00'), [W, O, undefined, '2026-12-30']);
  const abroad = dated({ due_on: '2026-12-30', source: spoken('2026-12-25', '09:00:00') }); // the clock of the phone is behind, but it saw that date
  assert.equal(first(applyActs(abroad, steps(abroad, [day('2027-01-15'), 18])))[3], '2027-01-15');
});

test('ticked, refused, undone, put back after a correction; heard by the PC or not', () => {
  const raw = dated();
  const corrected = dated({ what: W, was: O, due: undefined, due_on: '2027-01-12' }); // as the PC publishes it
  for (const l of ['done', 'refused']) {
    for (const [from, edits] of [[raw, [[(p, t) => editAct(p, t, W, '2027-01-12'), 18]]], [corrected, []]]) {
      const acts = steps(from, ...edits, [to(l), 19]);
      assert.equal(acts.at(-1).text, O);
      assert.deepEqual(first(applyActs(from, acts), l), [W, O, undefined, '2027-01-12']);
      assert.deepEqual(whats(applyActs(from, acts), 'mine'), ['Trier la réserve']);
      assert.deepEqual(first(applyActs(from, steps(from, ...edits, [to(l), 19], [to('open'), 20]))), [W, O, undefined, '2027-01-12']);
    }
  }
  const older = [{ ...steps(corrected, [to('done'), 19])[0], text: W }]; // kept by a version that sent the words shown
  assert.deepEqual(whats(applyActs(corrected, older), 'mine'), ['Trier la réserve']);
  const [rework] = steps(raw, [words(W), 18]);
  const renumbered = board({ mine: [task('t9', 'À Mia, envoyer le devis')] }); // the ids started again
  assert.deepEqual(first(applyActs(renumbered, [rework])), [W, 'À Mia, envoyer le devis', undefined, undefined]);
});
