import { test } from 'node:test';
import assert from 'node:assert/strict';
import { bestLine, daysIn, momentsOf, peopleIn, pieces, showsWho, wordsOf } from './search.js';

const passage = (start, score, ...lines) => ({ start, score, text: [start.slice(0, 16), ...lines].join('\n') });
const hits = (text, query) => pieces(text, wordsOf(query)).filter((p) => p.hit).map((p) => p.text);

test('only the words that mean something are looked for', () => {
  assert.deepEqual(wordsOf('Où est-ce qu’on a mis les clés de la voiture ?'), ['mis', 'cle', 'voiture']);
  assert.deepEqual(wordsOf('que dans une'), []);
  assert.deepEqual(wordsOf('Lot 4, lot 4'), ['lot', '4']);
});

test('plural, accents and case do not matter; short words do not light up everything', () => {
  assert.deepEqual(hits('La chaudière est neuve.', 'chaudières'), ['chaudière']);
  assert.deepEqual(hits('Deux CHAUDIÈRES en panne', 'chaudiere'), ['CHAUDIÈRES']);
  assert.deepEqual(hits('les tuyaux, le tuyau', 'tuyau'), ['tuyaux', 'tuyau']);
  assert.deepEqual(hits('la livraison de demain', 'livrais'), ['livraison']);
  assert.deepEqual(hits('le cœur, la main-d’œuvre', 'coeur oeuvre'), ['cœur', 'œuvre']);
  assert.deepEqual(hits('e\u0301cole fermée', 'école'), ['e\u0301cole']);
  assert.deepEqual(hits('la porte du port est portable', 'port'), ['port']);
  assert.deepEqual(hits('on dansait dans la rue de la danse', 'dans la rue'), ['rue']);
  assert.deepEqual(hits('mais oui, en mai', 'mai'), ['mai']);
});

test('the pieces give back exactly the text', () => {
  for (const text of ['', 'chaudière', ' « La chaudière » : 300 €…  l’été 🙂 e\u0301té\n', 'rien ici', 'été été', 'x été']) {
    for (const q of ['chaudière été', '', 'zzz']) assert.equal(pieces(text, wordsOf(q)).map((p) => p.text).join(''), text);
  }
});

const moment = { start: '2026-12-15 09:00:00', passages: [
  passage('2026-12-15 09:00:00', 0.5, 'alice : Bonjour. Le devis de la toiture est arrivé. On le regarde demain.', 'SPEAKER_01 : Quel devis ?'),
  passage('2026-12-15 09:02:00', 0.7, 'marc : On mange quoi ?', 'alice : Il faut signer.'),
] };

test('the sentence with the most words, at the time of its passage', () => {
  assert.deepEqual(bestLine(moment, wordsOf('devis pour les toitures')),
    { start: '2026-12-15 09:00:00', who: 'alice', text: 'Le devis de la toiture est arrivé. On le regarde demain.' });
  assert.equal(bestLine(moment, wordsOf('devis devis quel')).who, 'alice'); // a repeated word counts once
});

test('no word in common: the start of the best passage', () => {
  assert.deepEqual(bestLine(moment, wordsOf('restaurant')), { start: '2026-12-15 09:02:00', who: 'marc', text: 'On mange quoi ?' });
  assert.deepEqual(bestLine({ passages: [passage('2026-12-15 09:00:00', 1)] }, []), null);
});

test('a minute without a full stop: the word is near the start', () => {
  const { text } = bestLine({ passages: [passage('2026-12-15 09:00:00', 1, `alice : ${'et puis voilà '.repeat(30)}la toiture fuit encore`)] }, ['toiture']);
  assert.match(text, /^… \S/);
  assert.ok(text.indexOf('toiture') < 60 && text.endsWith('la toiture fuit encore'), text);
});

test('an older PC sends passages only', () => {
  const p = { file: 'a', end: '2026-12-15 09:01:00', speakers: ['alice'], ...moment.passages[0] };
  const [m] = momentsOf({ me: 'alice', passages: [p] });
  assert.equal(m.start, p.start);
  assert.equal(bestLine(m, wordsOf('toiture')).start, p.start);
  assert.deepEqual(momentsOf({ passages: [p], moments: [] }), []);
});

test('people of a moment', () => {
  assert.equal(peopleIn(['SPEAKER_00', 'marc', 'zoe'], 'zoe'), 'Toi, Marc, Voix 1');
  assert.equal(peopleIn(['SPEAKER_00', 'SPEAKER_01', 'alice', 'marc', 'zoe'], 'zoe'), 'Toi, Alice, Marc et 2 de plus');
  assert.equal(peopleIn([], 'zoe'), '');
});

test('a voice without a name is never taken for the only person named', () => {
  const line = bestLine({ passages: [passage('2026-12-15 09:00:00', 1, 'alice : Bonjour.', 'unknown : On signe le devis demain.')] }, wordsOf('devis'));
  assert.equal(line.who, 'unknown');
  assert.equal(showsWho(line.who, ['alice']), true);
  assert.equal(showsWho('unknown', []), true);
  assert.equal(showsWho('alice', ['alice']), false);
  assert.equal(showsWho('alice', ['alice', 'marc']), true);
  assert.equal(showsWho(null, ['alice']), false);
});

test('days of a period', () => {
  const days = ['2026-12-21', '2026-12-20', '2026-12-14', '2026-12-13'].map((day) => ({ day }));
  assert.deepEqual(daysIn(days, { since: '2026-12-14', until: '2026-12-20' }).map((d) => d.day), ['2026-12-20', '2026-12-14']);
  assert.deepEqual(daysIn(days, { since: '2026-12-20T17:00', until: '2026-12-21T04:00' }).map((d) => d.day), ['2026-12-20']);
});
