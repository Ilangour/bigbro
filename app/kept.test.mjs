import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { daysOf, sameAccount, stillRecent, tagOf, unchanged, waitingText } from './kept.js';
import { accountId } from './logic.js';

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

const zoe = { url: 'http://pc-bureau.exemple.ts.net:8090/zoe/', user: 'zoe', password: 'made-up' };
const at = (url, more) => ({ ...zoe, url, ...more });

test('the same account at another address: same user, password and folder', () => {
  for (const url of ['http://pc-bureau-1.exemple.ts.net:8090/zoe/', 'http://pc-bureau.exemple.ts.net:9000/zoe/', 'https://pc-bureau.exemple.ts.net/zoe/', zoe.url]) assert.ok(sameAccount(zoe, at(url)), url);
  for (const other of [at(zoe.url, { user: 'mia' }), at(zoe.url, { password: 'other' }), at('http://pc-bureau-1.exemple.ts.net:8090/mia/'), at('http://pc-bureau-1.exemple.ts.net:8090/')]) assert.ok(!sameAccount(zoe, other), JSON.stringify(other));
  const alone = { url: 'http://pc-a:8090/', user: 'bigbro', password: 'made-up' }; // the login of every PC of one person
  assert.ok(sameAccount(alone, { ...alone, url: 'http://pc-b:8090/' }));
  assert.ok(!sameAccount(alone, { ...alone, url: 'http://pc-b:8090/', password: 'other' }));
});

test('what stays in the account that is left, in words', () => {
  const says = (parts, erasures, decisions) => waitingText({ parts, erasures, decisions });
  assert.equal(says(0, 0, 0), '');
  assert.equal(says(1, 0, 0), '1 partie attend dans l’ancien compte. Elle partira quand tu le relieras à nouveau.');
  assert.equal(says(3, 0, 0), '3 parties attendent dans l’ancien compte. Elles partiront quand tu le relieras à nouveau.');
  assert.equal(says(0, 1, 0), '1 effacement attend dans l’ancien compte. Il partira quand tu le relieras à nouveau.');
  assert.equal(says(0, 0, 2), '2 choix attendent dans l’ancien compte. Ils partiront quand tu le relieras à nouveau.');
  assert.equal(says(1, 2, 0), '1 partie et 2 effacements attendent dans l’ancien compte. Ils partiront quand tu le relieras à nouveau.');
  assert.equal(says(2, 1, 1), '2 parties, 1 effacement et 1 choix attendent dans l’ancien compte. Ils partiront quand tu le relieras à nouveau.');
});

// The real account.js on a disk in memory: path -> text. `left`: moves before the app is killed.
function accounts(disk, S = {}) {
  class Node {
    constructor(...p) { this.path = p.map((x) => x.path ?? x).join('/'); }
    get name() { return this.path.split('/').at(-1); }
    delete() { for (const k of [...disk.keys()]) if (k === this.path || k.startsWith(`${this.path}/`)) disk.delete(k); }
  }
  class File extends Node {
    get exists() { return disk.has(this.path); }
    moveSync(to) {
      if (S.left-- === 0) throw new Error('killed');
      assert.ok(this.exists && !to.exists, `${this.path} -> ${to.path}`);
      disk.set(to.path, disk.get(this.path)); disk.delete(this.path);
    }
  }
  class Directory extends Node {
    create() {}
    list() {
      const inside = [...disk.keys()].filter((k) => k.startsWith(`${this.path}/`)).map((k) => k.slice(this.path.length + 1).split('/'));
      return [...new Set(inside.map(([n, more]) => (more ? `${n}/` : n)))].map((n) => (n.endsWith('/') ? new Directory(this, n.slice(0, -1)) : new File(this, n)));
    }
  }
  const code = readFileSync(new URL('./account.js', import.meta.url), 'utf8').replace(/^import .*$/gm, '').replace(/^export /gm, '');
  return new Function('File', 'Directory', 'Paths', 'accountId', `${code}\nreturn { follow, waitingIn };`)(File, Directory, { document: 'doc', cache: 'cache' }, accountId);
}

const next = at('http://pc-bureau-1.exemple.ts.net:8090/zoe/');
const OLD = `doc/accounts/${accountId(zoe)}`, NEW = `doc/accounts/${accountId(next)}`;
const KEPT = ['queue/2026-12-26_09-00-00 1.m4a', 'queue/2026-12-26_09-00-00 2.m4a', 'erase/erase-1.json', 'acts/act-a.json', 'acts/act-b.json', 'dashboard.json', 'seen.json', 'recent.json', 'asked'];
const phoneOf = () => new Map([...KEPT.map((k) => [`${OLD}/${k}`, k]), [`cache/accounts/${accountId(zoe)}/api-days.json`, 'words'], ['doc/accounts/mia/queue/x 1.m4a', 'hers']]);

test('the PC was renamed: everything follows, once, wherever the app is killed', () => {
  for (let left = 0; left <= KEPT.length; left++) {
    const disk = phoneOf(), S = { left }, { follow, waitingIn } = accounts(disk, S);
    assert.deepEqual(waitingIn(zoe), { parts: 2, erasures: 1, decisions: 2 });
    if (left < KEPT.length) assert.throws(() => follow(zoe, next), /killed/);
    S.left = Infinity;
    follow(zoe, next);
    assert.deepEqual([...disk].sort(), [...KEPT.map((k) => [`${NEW}/${k}`, k]), ['doc/accounts/mia/queue/x 1.m4a', 'hers']].sort(), `${left}`);
  }
});

test('the PC was renamed: a file already there is never replaced, and the other one is not lost', () => {
  const disk = phoneOf(), { follow } = accounts(disk);
  disk.set(`${NEW}/${KEPT[0]}`, 'already there').set(`${NEW}/dashboard.json`, 'newer').set(`${NEW}/queue/other 1.m4a`, 'other');
  follow(zoe, next); follow(zoe, next);
  assert.equal(disk.get(`${NEW}/${KEPT[0]}`), 'already there');
  assert.equal(disk.get(`${NEW}/dashboard.json`), 'newer');
  assert.equal(disk.get(`${NEW}/queue/other 1.m4a`), 'other');
  assert.equal(disk.get(`${OLD}/${KEPT[0]}`), KEPT[0]);
  for (const k of KEPT.filter((k) => k !== KEPT[0] && k !== 'dashboard.json')) assert.equal(disk.get(`${NEW}/${k}`), k);
});
