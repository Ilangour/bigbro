// node --test : the colours stay readable, and the screens use the shared colours and sizes. The files are
// read as text: they need React Native to run.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const read = (f) => readFileSync(new URL(f, import.meta.url), 'utf8');
const C = Object.fromEntries([...read('theme.js').matchAll(/(\w+): '(#[0-9a-f]{6})'/g)].map(([, k, v]) => [k, v]));
const light = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
  .map((x) => (x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4)).reduce((sum, x, i) => sum + x * [0.2126, 0.7152, 0.0722][i], 0);
const contrast = (a, b) => { const [x, y] = [light(C[a]), light(C[b])]; return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };

test('contrast', () => {
  const wanted = { text: 7, soft: 7, dim: 4.5, green: 4.5, amber: 4.5, red: 4.5, box: 3 };
  for (const [name, min] of Object.entries(wanted)) {
    for (const on of ['bg', 'raised']) assert.ok(contrast(name, on) >= min, `${name} on ${on}: ${contrast(name, on).toFixed(2)}`);
  }
  assert.ok(contrast('text', 'recOn') >= 4.5, 'clock of the bar');
  assert.ok(contrast('text', 'redBg') >= 7 && contrast('red', 'redBg') >= 4.5, 'what blocks');
  assert.ok(contrast('amber', 'line2') >= 4.5, 'microphone cut, in the bar');
});

test('screens use the shared colours and sizes', () => {
  for (const f of ['App.js', 'Ai.js', 'Guide.js', 'Profile.js', 'Dashboard.js', 'Days.js']) {
    const styles = read(f).split('\n').filter((l) => !/^ {2}(clock|tick|scanner|scanBar|scanText): /.test(l)).join('\n');
    assert.doesNotMatch(styles, /fontSize: *\d|#[0-9a-f]{3,8}\b/, f);
  }
});
