import assert from 'node:assert/strict';
import test from 'node:test';
import { daysOf, stillRecent, tagOf, unchanged } from './kept.js';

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
