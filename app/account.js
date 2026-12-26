// Each account paired on this phone has its own folders: parts waiting to be sent, dashboard, texts already
// opened. Nothing recorded or read with one account can be sent to, or shown in, another.
import { Platform } from 'react-native';
import { Directory, File, Paths } from 'expo-file-system';
import { accountId } from './logic';
import { leftovers } from './recording';

const inside = (root, ...path) => {
  const dir = new Directory(root, ...path);
  dir.create({ intermediates: true, idempotent: true });
  return dir;
};
export const accountDir = (p) => inside(Paths.document, 'accounts', accountId(p));
export const cacheDir = (p) => inside(Paths.cache, 'accounts', accountId(p));
// Not paired yet: the parts wait outside any account, for the first one paired.
export const queueDir = (p) => (p ? inside(accountDir(p), 'queue') : inside(Paths.document, 'queue'));
// What was asked to be erased, until the PC knows it.
export const eraseDir = (p) => inside(accountDir(p), 'erase');
export const partsIn = (dir) => dir.list().filter((f) => f instanceof File && f.name.endsWith('.m4a')).map((f) => f.name).sort();

// Where expo-audio writes the part being recorded (directory: 'document').
const recorderDir = () => inside(Paths.document, Platform.OS === 'ios' ? 'ExpoAudio' : 'Audio');
export const runningFile = (name) => new File(recorderDir(), name);

// Puts in the queue the parts cut short because the app was killed. The account cannot change during a
// recording: they belong to the stored one. Returns how many.
export function recover(p, running) {
  const from = recorderDir(), to = queueDir(p);
  const names = leftovers(from.list().filter((f) => f instanceof File), partsIn(to), running);
  for (const name of names) new File(from, name).moveSync(new File(to, name));
  return names.length;
}

// Gives the account the parts recorded before any pairing, and what the versions without accounts kept for it.
export function adopt(p) {
  const from = queueDir(null), to = queueDir(p);
  for (const name of partsIn(from)) {
    const dest = new File(to, name);
    if (!dest.exists) new File(from, name).moveSync(dest);
  }
  const done = new File(Paths.document, 'done.json'), mine = new File(accountDir(p), 'done.json');
  if (done.exists) { if (mine.exists) done.delete(); else done.moveSync(mine); }
}

// Copies of texts from the versions without accounts: nobody can tell whose they are, the PC has them.
export function dropSharedCopies() {
  const old = new File(Paths.document, 'dashboard.json');
  if (old.exists) old.delete();
  for (const f of new Directory(Paths.cache).list()) if (f instanceof File && /^api-.*\.json$/.test(f.name)) f.delete();
}
