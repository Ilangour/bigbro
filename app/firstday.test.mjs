import test from 'node:test';
import assert from 'node:assert/strict';
import { firstText, follows } from './firstday.js';

const PART = '2026-12-26_10-49-20 1.m4a', DAY = '2026-12-26';
const listed = (cover, days = []) => ({ days, silent_days: cover ? [{ day: DAY, speech_seconds: 0, cover }] : [] });
const text = [{ day: DAY, speech_seconds: 41, cover: [['10:49', '10:50', 'voice']] }];
const before = { state: 'writing', part: PART };

test('the first text: written, ready, or nobody spoke', () => {
  assert.deepEqual(firstText(listed([['10:49', '11:04', 'waiting']]), PART, null), before);
  assert.deepEqual(firstText(listed(null), PART, null), before); // sent, not listed yet
  assert.deepEqual(firstText(listed([['10:49', '10:50', 'quiet']]), PART, before), { state: 'silent', part: PART });
  assert.deepEqual(firstText(listed(null, text), PART, before), { state: 'ready', day: DAY });
  assert.deepEqual(firstText(listed(null, text), PART, { state: 'silent', part: 'x' }), { state: 'ready', day: DAY });
});

test('an account that had texts before we looked never sees the line', () => {
  assert.deepEqual(firstText(listed(null, text), PART, null), { state: 'seen' });
});

test('two trials: the last one is still to be read; a later part of a recording has its own hour', () => {
  assert.equal(firstText(listed([['10:40', '10:41', 'quiet'], ['10:41', '10:49', 'off'], ['10:49', '11:04', 'waiting']]), PART, before).state, 'writing');
  assert.equal(firstText(listed([['10:40', '10:41', 'quiet']]), PART, before).state, 'writing'); // the last one is not listed yet
  const late = '2026-12-26_23-50-00 2.m4a'; // 00:05 the day after
  assert.equal(firstText({ days: [], silent_days: [{ day: '2026-12-27', cover: [['00:05', '00:20', 'quiet']] }] }, late, before).state, 'silent');
  assert.equal(firstText({ days: [], silent_days: [{ day: DAY, cover: [['23:50', '24:00', 'quiet']] }] }, late, before).state, 'writing');
});

test('an older PC, or a part it could not read: nothing is claimed, then the text', () => {
  const unknown = firstText({ days: [] }, PART, null);
  assert.equal(unknown.state, 'unknown');
  assert.equal(firstText(listed([['10:49', '11:04', 'failed']]), PART, before).state, 'unknown');
  assert.deepEqual(firstText({ days: [{ day: DAY, speech_seconds: 41 }] }, PART, unknown), { state: 'ready', day: DAY });
});

test('the PC is asked only while something is awaited', () => {
  assert.equal(follows(null, PART), true);
  assert.equal(follows(before, PART), true);
  assert.equal(follows(before, undefined), false);
  assert.equal(follows({ state: 'silent', part: PART }, PART), false);
  assert.equal(follows({ state: 'silent', part: 'an earlier one' }, PART), true);
  for (const state of ['ready', 'seen']) assert.equal(follows({ state }, PART), false);
});
