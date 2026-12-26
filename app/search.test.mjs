import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  answerTo, asksSomething, bestLine, daysIn, locate, markedText, momentsOf, nameOf, peopleIn, pieces, proofOf, questionFile, showsWho, wordsOf,
} from './search.js';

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

test('names corrected on the dashboard', () => {
  const names = { Mya: 'Mia', lio: 'Leo', leo: 'Léo' };
  assert.equal(nameOf('leo', 'leo', names), 'Toi');
  assert.equal(nameOf('Mya', 'leo', names), 'Mia');
  assert.equal(nameOf('lio', 'leo', names), 'Toi');
  assert.equal(nameOf('Mya', 'leo'), 'Mya'); // an older PC
  assert.deepEqual([nameOf(null, 'leo', names), nameOf('unknown', 'leo', names), nameOf('SPEAKER_01', 'leo', names)], ['Voix inconnue', 'Voix inconnue', 'Voix 2']);
  assert.equal(peopleIn(['Mya', 'mia', 'SPEAKER_00', 'leo'], 'leo', names), 'Toi, Mia, Voix 1');
  const words = wordsOf(['devis Mia', 'Mya'].join(' ')); // what the PC looked for, and `also`
  const line = bestLine({ passages: [passage('2026-12-15 09:00:00', 1, 'leo : Bonjour à tous. Le devis de Mya est arrivé.')] }, words);
  assert.equal(line.text, 'Le devis de Mya est arrivé.');
  assert.deepEqual(pieces(line.text, words).filter((p) => p.hit).map((p) => p.text), ['devis', 'Mya']);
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

const day = [
  ['10:03:30', 'leo', 'Bon. On verra demain pour les vitres. Alors, je reprends la liste.'],
  ['10:04:40', 'leo', 'Il faut commander douze panneaux avant'],
  ['10:05:41', 'leo', 'la fin du mois. Sinon on attend mars.'],
  ['10:06:00', 'nora', 'D’accord.'],
  ['10:06:00', 'leo', 'Très bien.'],
  ['10:30:00', 'leo', 'On verra demain pour les vitres.'],
];
const said = (from, find) => locate(day, from, find).map(({ i, a, b }) => [i, day[i][2].slice(a, b)]);

test('the exact sentence, 45 s after the start of its passage', () => {
  assert.deepEqual(said('10:03:55', 'il faut commander douze panneaux, avant la fin du mois ! Sinon on attend mars.'),
    [[1, 'Il faut commander douze panneaux avant'], [2, 'la fin du mois.']]);
  assert.deepEqual(said('10:03:30', 'On verra demain pour les vitres. Alors, je reprends'), [[0, 'On verra demain pour les vitres.']]);
  assert.deepEqual(said('10:29:50', '… demain pour les vitres.'), [[5, 'demain pour les vitres.']]);
});

test('short words, same second, sentence that is not there', () => {
  assert.deepEqual(said('10:06:00', 'D’accord.'), [[3, 'D’accord.']]);
  assert.deepEqual(said('10:06:00', 'Très bien.'), [[4, 'Très bien.']]);
  assert.deepEqual(said('10:06:00', 'Oui. Très bien.'), []);
  assert.deepEqual(said('10:03:30', 'On achète du sable et du gravier.'), []);
  assert.deepEqual(said('10:08:00', 'On verra demain pour les vitres.'), []); // more than 90 s later
  assert.deepEqual(said('10:03:30', undefined), []);
  assert.deepEqual(locate([], '10:00:00', 'On verra demain.'), []);
});

test('the question sent to the PC', () => {
  assert.equal(asksSomething('prix du devis'), true);
  assert.equal(asksSomething('le devis ?'), false);
  const passages = Array.from({ length: 40 }, (_, i) => ({ file: 'f', score: 1, start: `s${i}`, end: 'e', text: 'x' }));
  const file = JSON.parse(questionFile('1', 'é'.repeat(300), { me: 'leo', passages }, new Date(0)));
  assert.deepEqual(Object.keys(file), ['id', 'at', 'question', 'me', 'passages']);
  assert.equal(file.question.length, 200);
  assert.deepEqual([file.passages.length, file.passages[0]], [30, { start: 's0', end: 'e', text: 'x' }]);
  const heavy = questionFile('1', 'q', { me: 'leo', passages: passages.map((p) => ({ ...p, text: 'é'.repeat(10000) })) });
  assert.ok(Buffer.byteLength(heavy) <= 200000);
  assert.equal(JSON.parse(heavy).passages.length, 9);
});

test('only the answer to this question is read', () => {
  const file = { id: 'a', text: 'Lundi [1].', sources: [{ n: 1, start: '2026-12-22 10:00:00', who: 'leo', text: 'Lundi.' }] };
  assert.equal(answerTo('b', JSON.stringify(file)), null);
  assert.equal(answerTo('a', JSON.stringify(file).slice(0, 30)), null);
  assert.equal(answerTo('a', 'null'), null);
  assert.deepEqual(answerTo('a', JSON.stringify(file)), { text: file.text, sources: file.sources });
  assert.deepEqual(answerTo('a', '{"id":"a","none":true}'), { none: true });
  assert.deepEqual(answerTo('a', '{"id":"a","error":"limit"}'), { error: 'limit' });
  assert.deepEqual(answerTo('a', '{"id":"a"}'), { error: 'failed' });
});

test('marks are tied to their source', () => {
  const sources = [{ n: 1 }, { n: 2 }];
  assert.deepEqual(markedText({ text: 'Lundi [1], chez Nora [1, 2][3].', sources }),
    [{ text: 'Lundi' }, { n: 1 }, { text: ', chez Nora' }, { n: 1 }, { n: 2 }, { text: '.' }]);
  assert.deepEqual(markedText({ text: 'Rien.', sources: [] }), [{ text: 'Rien.' }]);
});

test('a long line shows the sentence that proves the answer', () => {
  const source = { n: 2, start: '2026-12-22 10:00:00', who: null, text: 'Bon, on avance. La remorque est chez Paul. Le devis du vitrier est arrivé hier. On mange ?' };
  const answer = { text: 'La remorque est chez Paul [1]. Le devis est bien arrivé [1][2].', sources: [{ n: 1 }, source] };
  assert.equal(proofOf(answer, source), 'Le devis du vitrier est arrivé hier. On mange ?');
  assert.equal(proofOf({ text: '[2]', sources: [source] }, source), source.text);
});
