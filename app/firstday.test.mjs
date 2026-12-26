import test from 'node:test';
import assert from 'node:assert/strict';
import { firstText, follows, onSent } from './firstday.js';

const PART = '2026-12-26_10-49-20 1.m4a', DAY = '2026-12-26';
const listed = (cover, days = []) => ({ days, silent_days: cover ? [{ day: DAY, speech_seconds: 0, cover }] : [] });
const day = (first_speech, d = DAY) => ({ day: d, first_speech, speech_seconds: 41 });
const sent = (part = PART, since = part) => onSent(null, since, part);
const NOON = new Date(2026, 11, 26, 12).getTime();
const state = (answer, first, now = NOON) => firstText(answer, first, now).state;

test('the first text: written, ready, or nobody spoke', () => {
  assert.deepEqual(firstText(listed([['10:49', '11:04', 'waiting']]), sent()), { state: 'writing', since: PART, part: PART });
  assert.equal(state(listed(null), sent()), 'writing'); // sent, not listed yet
  assert.equal(state(listed([['10:49', '10:50', 'quiet']]), sent()), 'silent');
  assert.deepEqual(firstText(listed(null, [day('10:49')]), sent()), { state: 'ready', since: PART, day: DAY });
});

test('already written at the first look, phone locked or app closed until then: still told', () => {
  assert.equal(state(listed(null, [day('10:49')]), sent()), 'ready'); // 10:49:20, listed to the minute
  const later = onSent(sent(), '2026-12-26_14-00-00 1.m4a', '2026-12-26_14-00-00 1.m4a'); // a second recording, not looked at either
  assert.equal(later.since, PART);
  assert.equal(state(listed(null, [day('10:50')]), later), 'ready');
  const two = firstText(listed(null, [day('00:03', '2026-12-27'), day('10:50')]), later);
  assert.deepEqual([two.state, two.day], ['ready', DAY]); // the first text, not the last one
});

test('an account that had texts before never sees the line', () => {
  assert.equal(state(listed(null, [day('09:10')]), sent()), 'seen'); // earlier the same day
  assert.equal(state(listed(null, [day('10:49'), day('18:00', '2026-12-20')]), sent()), 'seen');
  assert.deepEqual(onSent({ state: 'seen' }, PART, PART), { state: 'seen' });
});

test('two trials: the last one is still to be read; a later part of a recording has its own hour', () => {
  assert.equal(state(listed([['10:40', '10:41', 'quiet'], ['10:41', '10:49', 'off'], ['10:49', '11:04', 'waiting']]), sent()), 'writing');
  assert.equal(state(listed([['10:40', '10:41', 'quiet']]), sent()), 'writing'); // the last one is not listed yet
  const late = sent('2026-12-26_23-50-00 2.m4a'); // 00:05 the day after
  assert.equal(state({ days: [], silent_days: [{ day: '2026-12-27', cover: [['00:05', '00:20', 'quiet']] }] }, late), 'silent');
  assert.equal(state({ days: [], silent_days: [{ day: DAY, cover: [['23:50', '24:00', 'quiet']] }] }, late), 'writing');
});

test('an older PC, or a part it could not read: nothing is claimed, then the text', () => {
  const unknown = firstText({ days: [] }, sent());
  assert.equal(unknown.state, 'unknown');
  assert.equal(state(listed([['10:49', '11:04', 'failed']]), sent()), 'unknown');
  assert.equal(state({ days: [day('10:49')] }, unknown), 'ready');
});

test('the PC is asked only while something is awaited', () => {
  assert.equal(follows(null), false);
  assert.equal(follows(sent()), true);
  assert.equal(follows({ ...sent(), state: 'writing' }), true);
  assert.equal(follows(onSent({ ...sent(), state: 'silent' }, 'x', 'the next one')), true);
  for (const s of ['ready', 'seen', 'silent']) assert.equal(follows({ ...sent(), state: s }), false);
});

test('a PC that never says is not asked for ever', () => {
  const lost = listed([['10:49', '11:04', 'failed']]), later = NOON + 864e5;
  assert.equal(state(lost, sent()), 'unknown');
  assert.equal(state(lost, sent(), later), 'seen');
  assert.equal(state(listed([['10:49', '11:04', 'waiting']]), sent(), later), 'writing'); // it is only late
  assert.equal(state(listed(null, [day('10:49')]), sent(), later), 'ready');
});
