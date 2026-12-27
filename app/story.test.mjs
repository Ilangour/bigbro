import { test } from 'node:test';
import assert from 'node:assert/strict';
import { bornOn, coverLabel, lengths, missingOf, onPhone, rowsOf, stripOf, summedUpTo, talksOf, withPhone } from './story.js';

const DAY = '2026-12-22';
const cover = [['08:02', '09:21', 'voice'], ['09:21', '09:51', 'quiet'], ['09:51', '10:20', 'voice'], ['10:20', '10:35', 'missing'], ['10:35', '12:06', 'voice'],
  ['12:06', '12:41', 'off'], ['12:41', '13:00', 'voice'], ['13:00', '13:10', 'off'], ['13:10', '17:25', 'voice'], ['17:25', '17:40', 'waiting']];
const says = (c) => missingOf(c).map((x) => x.text);

test('what is missing, in words', () => {
  assert.deepEqual(says(cover), ['Une partie n’est jamais arrivée, vers 10:20', 'En cours de lecture, à partir de 17:25', 'Rien d’enregistré de 12:06 à 12:41']);
  assert.deepEqual(says([['08:00', '08:15', 'voice'], ['08:15', '08:30', 'failed'], ['08:30', '08:45', 'empty']]),
    ['Une partie n’a pas pu être lue, vers 08:15. Le son est gardé sur le PC.', 'Une partie est arrivée vide, vers 08:30']);
  assert.deepEqual(says([['08:00', '08:30', 'missing'], ['08:30', '09:00', 'voice'], ['09:00', '09:15', 'missing']]), ['3 parties ne sont jamais arrivées, vers 08:00 et 09:00']);
  assert.deepEqual(says([['08:00', '09:30', 'voice'], ['09:30', '10:30', 'quiet']]), []); // calm is not missing
});

test('several pauses make one sentence', () => {
  const c = [8, 10, 12, 14, 16].flatMap((h, i) => [...(i ? [[`${h - 1}:00`.padStart(5, '0'), `${h}:00`, 'off']] : []), [`${h}:00`.padStart(5, '0'), `${h + 1}:00`.padStart(5, '0'), 'voice']]);
  assert.deepEqual(says(c), ['Rien d’enregistré de 09:00 à 10:00, de 11:00 à 12:00, de 13:00 à 14:00 et plus tard']);
});

test('a day from a PC that does not say what was recorded: nothing new', () => {
  for (const day of [{ day: DAY, speech_seconds: 60 }, { day: DAY, speech_seconds: 60, cover: [] }]) {
    assert.equal(lengths(day), null);
    assert.equal(stripOf(day.cover), null);
    assert.equal(coverLabel(day.cover), null);
    assert.deepEqual(missingOf(day.cover), []);
  }
  assert.deepEqual(rowsOf([['08:00:00', 'leo', 'Bonjour.']]).map((r) => r.kind), ['turn']);
  assert.deepEqual(talksOf(undefined, DAY), []);
  assert.deepEqual(bornOn(null, DAY), { decided: [], todo: [] });
  assert.deepEqual(talksOf({ projects: [{ id: 'old' }, { id: 'cut', episodes: [{ date: DAY, start: null }] }] }, DAY), []);
});

test('lengths', () => {
  assert.equal(lengths({ recorded_seconds: 27900, speech_seconds: 12000, cover }), '7 h 45 enregistrées, 3 h 20 de parole');
  assert.equal(lengths({ recorded_seconds: 3600, speech_seconds: 60, cover }), '1 h enregistrée, 1 min de parole');
  assert.equal(lengths({ recorded_seconds: 27900, cover }), '7 h 45 enregistrées');
});

test('a silent day', () => {
  const day = (seconds, ...c) => lengths({ recorded_seconds: seconds, speech_seconds: 0, cover: c });
  assert.equal(day(14400, ['08:00', '12:00', 'quiet']), '4 h enregistrées, aucune parole');
  assert.equal(day(14400, ['08:00', '12:00', 'quiet'], ['12:00', '12:15', 'waiting']), '4 h enregistrées, aucune parole pour l’instant');
  assert.equal(day(900, ['08:00', '08:15', 'waiting']), 'En cours de lecture');
  assert.deepEqual(says([['08:00', '08:15', 'waiting']]), []); // said once
  assert.equal(day(0, ['08:00', '08:15', 'waiting'], ['09:00', '09:15', 'waiting']), 'En cours de lecture');
  assert.equal(day(900, ['08:00', '08:15', 'failed']), '15 min enregistrées'); // not read: nobody knows if it is silent
  assert.equal(day(0, ['08:00', '08:15', 'missing']), null);
});

test('the strip goes from the first to the last hour recorded, night left out, midnight included', () => {
  const strip = stripOf([['00:00', '08:00', 'off'], ['08:00', '09:00', 'voice'], ['09:30', '10:00', 'quiet'], ['10:00', '24:00', 'off']]);
  assert.deepEqual(strip, { from: '08:00', to: '10:00', parts: [{ state: 'voice', size: 3600 }, { state: 'off', size: 1800 }, { state: 'quiet', size: 1800 }], hour: { text: '9 h', at: 0.5 } });
  assert.equal(stripOf([['22:30', '24:00', 'voice']]).to, 'minuit');
  assert.equal(stripOf([['08:05', '08:20', 'voice']]).hour, null);
  assert.equal(coverLabel(cover), 'Enregistré de 08:02 à 17:40. Une partie n’est jamais arrivée, vers 10:20. En cours de lecture, à partir de 17:25. '
    + 'Rien d’enregistré de 12:06 à 12:41. Aucune parole de 09:21 à 09:51.');
});

const board = { updated: `${DAY}T14:30`, projects: [
  { id: 'serre', episodes: [{ date: DAY, start: '12:41', end: '13:00', title: 'Le vitrier' }, { date: DAY, start: '9:05', end: '09:20', title: 'La serre' }, { date: '2026-12-21', start: '10:00', end: '10:10', title: 'Hier' }],
    decisions: [{ date: DAY, text: 'Verre', source: { date: DAY, time: '09:10:00', text: 'On prend du verre.' } }, { date: DAY, text: 'Peut-être', lean: true }, { date: '2026-12-21', text: 'Avant' }],
    mine: [{ what: 'Appeler', since: '2026-12-20', source: { date: DAY, time: '12:50:00' } }, { what: 'Ranger', since: DAY }, { what: 'Vieux', since: '2026-12-01' }] },
  { id: 'concert', episodes: [{ date: DAY, start: '23:40', end: '00:20', title: 'Le batteur' }], decisions: [], mine: [] },
] };
const turns = [['09:04:50', 'leo', 'Bonjour.'], ['09:05:10', 'nora', 'La serre est prête.'], ['12:06:20', 'leo', 'À tout à l’heure.'], ['12:40:45', 'leo', 'Me revoilà.'],
  ['12:41:00', 'nora', 'Le vitrier passe.'], ['23:40:00', 'leo', 'Un batteur ?'], ['23:59:59', 'leo', 'Demain.']];

test('contents, in the order of the day, past midnight too', () => {
  assert.deepEqual(talksOf(board, DAY).map((x) => [x.e.title, x.hours]), [['La serre', '09:05 à 09:20'], ['Le vitrier', '12:41 à 13:00'], ['Le batteur', '23:40 à 00:20']]);
  assert.deepEqual(bornOn(board, DAY).decided.map((x) => x.text), ['Verre']);
  assert.deepEqual(bornOn(board, DAY).todo.map((x) => x.text), ['Appeler', 'Ranger']);
});

test('a decision replaced since stays on the day it was taken; a day only shows its last word', () => {
  const said = (day, text, more) => ({ date: `2026-12-${day}`, text, source: { date: `2026-12-${day}`, time: '09:00:00', text }, ...more });
  const on = (day, ...decisions) => bornOn({ projects: [{ id: 'p', decisions }] }, `2026-12-${day}`).decided.map((x) => [x.text, x.source.text]);
  const now = said(14, 'Acheter', { before: [said(11, 'Ne pas louer'), said(11, 'Louer'), said(10, 'Emprunter', { lean: true })] });
  assert.deepEqual([10, 11, 14].map((d) => on(d, now)), [[], [['Ne pas louer', 'Ne pas louer']], [['Acheter', 'Acheter']]]);
  assert.deepEqual(on(14, said(14, 'B', { before: [said(14, 'A')] })), [['B', 'B']]);
});

test('a decision replaced since says what stands today', () => {
  const said = (day, text, more) => ({ date: `2026-12-${day}`, text, source: { date: `2026-12-${day}`, time: '09:00:00', text }, ...more });
  const on = (day, ...decisions) => bornOn({ projects: [{ id: 'p', decisions }] }, `2026-12-${day}`).decided.map((x) => [x.text, x.now]);
  assert.deepEqual(on(11, said(14, 'C', { before: [said(11, 'B'), said(11, 'A')] })), [['B', 'C']]);
  assert.deepEqual(on(14, said(14, 'C', { before: [said(11, 'B'), said(11, 'A')] })), [['C', undefined]]);
  assert.deepEqual([10, 11].map((d) => on(d, said(14, 'C', { before: [said(11, 'B'), said(10, 'A')] }))), [[['A', 'C']], [['B', 'C']]]); // never the one in between
  assert.deepEqual(on(10, said(14, 'A', { before: [said(11, 'B'), said(10, 'A')] })), [['A', undefined]]); // back to the first one
  assert.deepEqual(on(11, said(11, 'A')), [['A', undefined]]); // an older PC
});

test('titles and gaps at their place in the text', () => {
  const rows = rowsOf(turns, { talks: talksOf(board, DAY), cover, unheard: [['10:44:12', 29], ['10:50:00', 4]] });
  assert.deepEqual(rows.map((r) => r.talk?.e.title ?? r.turn?.[2] ?? r.text), [
    'Bonjour.', 'La serre', 'La serre est prête.', 'Aucune parole de 09:21 à 09:51', 'Une partie n’est jamais arrivée, vers 10:20',
    'On a parlé ici, mais c’était trop loin ou trop bas pour l’écrire (29\u00a0s)', 'À tout à l’heure.', 'Rien d’enregistré de 12:06 à 12:41', 'Me revoilà.',
    'Le vitrier', 'Le vitrier passe.', 'Rien d’enregistré de 13:00 à 13:10', 'En cours de lecture, à partir de 17:25', 'Le batteur', 'Un batteur ?', 'Demain.']);
  assert.deepEqual(rowsOf([], { talks: talksOf(board, DAY), cover }), []);
});

test('perhaps someone spoke, too far', () => {
  const texts = (more) => rowsOf(turns, more).filter((r) => r.kind === 'gap').map((r) => r.text);
  assert.deepEqual(texts({ faint: [['09:10:00', 29]] }), ['On a peut-être parlé ici, trop loin ou trop bas pour l’écrire (29\u00a0s)']);
  // Close together: one line, at the first one. 2 minutes without any: another line.
  assert.deepEqual(texts({ faint: [['09:10:00', 20], ['09:12:19', 15], ['09:14:00', 40], ['09:16:40', 12]] }),
    ['On a peut-être parlé ici, trop loin ou trop bas pour l’écrire (1\u00a0min)', 'On a peut-être parlé ici, trop loin ou trop bas pour l’écrire (12\u00a0s)']);
  assert.deepEqual(texts({ cover, faint: [['09:30:00', 12]] }).slice(0, 2), ['On a peut-être parlé ici, trop loin ou trop bas pour l’écrire (12\u00a0s)', 'Rien d’écrit de 09:21 à 09:51']);
  assert.deepEqual(texts({ faint: undefined }), []); // an older PC
});

test('text after the summary', () => {
  assert.equal(summedUpTo(board, DAY, turns), '14:30');
  assert.equal(summedUpTo(board, DAY, turns.slice(0, 5)), null);
  assert.equal(summedUpTo(board, '2026-12-21', turns), null);
  assert.equal(summedUpTo({ updated: '' }, DAY, turns), null);
  assert.equal(summedUpTo(undefined, DAY, turns), null);
});

// --- Parts still on the phone ---
const part = (n, start = '10-20-00') => `${DAY}_${start} ${n}.m4a`;
const around = (from, to, state) => [['08:00', from, 'voice'], [from, to, state], [to, '12:00', 'voice']];

test('a part that waits on the phone is not lost, and is said once', () => {
  const c = withPhone(around('10:20', '10:35', 'missing'), [part(1)], DAY);
  assert.deepEqual(c, around('10:20', '10:35', 'phone'));
  assert.deepEqual(says(c), ['Une partie attend sur ce téléphone, vers 10:20']);
  assert.equal(coverLabel(c), 'Enregistré de 08:00 à 12:00. Une partie attend sur ce téléphone, vers 10:20.');
  assert.deepEqual(rowsOf(turns, { cover: c }).filter((r) => r.kind === 'gap').map((r) => [r.state, r.text]), [['phone', 'Une partie attend sur ce téléphone, vers 10:20']]);
});

test('only the parts the phone has', () => {
  const three = around('10:20', '11:05', 'missing');
  assert.deepEqual(withPhone(three, [part(2)], DAY).slice(1, 4), [['10:20', '10:35', 'missing'], ['10:35', '10:50', 'phone'], ['10:50', '11:05', 'missing']]);
  assert.deepEqual(says(withPhone(three, [part(2)], DAY)), ['2 parties ne sont jamais arrivées, vers 10:20 et 10:50', 'Une partie attend sur ce téléphone, vers 10:35']);
  assert.deepEqual(says(withPhone(three, [part(1), part(2), part(3)], DAY)), ['3 parties attendent sur ce téléphone, vers 10:20']);
  assert.equal(withPhone(three, [part(1, '10-20-00').replace(DAY, '2026-12-21'), 'autre.m4a'], DAY), three); // another day
  assert.equal(withPhone(three, [], DAY), three);
});

test('after the last part received, and midnight', () => {
  assert.deepEqual(says(withPhone([['08:00', '10:20', 'voice']], [part(1)], DAY)), ['Une partie attend sur ce téléphone, vers 10:20']);
  assert.deepEqual(withPhone([['08:00', '10:20', 'voice'], ['10:20', '10:50', 'off'], ['10:50', '11:00', 'voice']], [part(1)], DAY).slice(1, 3), [['10:20', '10:35', 'phone'], ['10:35', '10:50', 'off']]);
  const night = [part(1, '23-50-00')];
  assert.deepEqual(withPhone([['23:35', '23:50', 'voice'], ['23:50', '24:00', 'missing']], night, DAY), [['23:35', '23:50', 'voice'], ['23:50', '24:00', 'phone']]);
  assert.deepEqual(withPhone([['00:00', '00:05', 'missing'], ['00:05', '00:20', 'quiet']], night, '2026-12-23')[0], ['00:00', '00:05', 'phone']);
});

test('the PC places a part later than its own hour, after one dated late', () => {
  assert.deepEqual(says(withPhone(around('10:24', '10:39', 'missing'), [part(1)], DAY)), ['Une partie attend sur ce téléphone, vers 10:24']); // no scrap left over
  const late = around('11:30', '11:45', 'missing'), problems = [{ recording: `${DAY}_10-20-00`, last_part_seen: 2, problems: { 1: 'missing' } }];
  assert.deepEqual(says(withPhone(late, [part(1)], DAY, problems)), ['Une partie attend sur ce téléphone, vers 11:30']);
  assert.deepEqual(says(withPhone(late, [part(1)], DAY)), ['Une partie n’est jamais arrivée, vers 11:30', 'Une partie attend sur ce téléphone, vers 10:20']); // it may be another one
});

test('a day that is still being read, or an older PC without cover', () => {
  assert.equal(lengths({ recorded_seconds: 0, speech_seconds: 0, cover: withPhone([['08:00', '08:15', 'waiting']], [part(1)], DAY) }), 'En cours de lecture');
  assert.equal(lengths({ recorded_seconds: 900, speech_seconds: 0, cover: withPhone([['08:00', '08:15', 'quiet']], [part(1)], DAY) }), '15 min enregistrées, aucune parole pour l’instant');
  assert.equal(withPhone(undefined, [part(1)], DAY), undefined);
  for (const state of ['voice', 'quiet', 'waiting']) { // just received, still in the queue for a moment
    const cover = [['10:20', '10:35', state]];
    assert.deepEqual(withPhone(cover, [part(1)], DAY), cover);
  }
  assert.equal(onPhone([part(1)], DAY), 'Une partie attend sur ce téléphone, vers 10:20');
  assert.equal(onPhone([part(1), part(2), part(4)], DAY), '3 parties attendent sur ce téléphone, vers 10:20 et 11:05');
  assert.equal(onPhone([part(1)], '2026-12-24'), null);
});
