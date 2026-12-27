import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';
import { AccessibilityInfo, Alert, AppState, BackHandler, Image, Linking, Platform, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { StatusBar } from 'expo-status-bar';
import {
  AudioModule, AudioQuality, IOSOutputFormat, requestNotificationPermissionsAsync, requestRecordingPermissionsAsync, setAudioModeAsync,
} from 'expo-audio';
import { CameraView, useCameraPermissions } from 'expo-camera';
import { File, Paths } from 'expo-file-system';
import * as SecureStore from 'expo-secure-store';
import { accountDir, accountPath, adopt, dropSharedCopies, eraseDir, follow, partsIn, queueDir, recover, runningFile, waitingIn } from './account';
import {
  accountId, accountName, basicAuth, msUntilPartEnd, parsePairing, PART_S, partName, partsToErase, recordingPrefix, sendAll, uploadUrl,
} from './logic';
import { clockMoved, cutAt, decide, hhmm, nearlyFull, resumedText } from './recording';
import { firstText, follows, onSent } from './firstday';
import Dashboard, { useDashboard } from './Dashboard';
import { daysOf, sameAccount, stillRecent, unfinishedMove, waitingText } from './kept';
import { ask, forgetDays } from './Days';
import Guide, { checkPc } from './Guide';
import Ai from './Ai';
import Profile from './Profile';
import { BOTTOM, Button, C, Press, T, TOP } from './theme';

// Speech for Whisper: mono, 16 kHz (what the transcriber decodes to anyway), AAC in .m4a.
const OPTIONS = {
  extension: '.m4a', sampleRate: 16000, numberOfChannels: 1, bitRate: 32000,
  android: { outputFormat: 'mpeg4', audioEncoder: 'aac' },
  ios: { outputFormat: IOSOutputFormat.MPEG4AAC, audioQuality: AudioQuality.HIGH },
  web: { mimeType: 'audio/webm', bitsPerSecond: 32000 },
};
const RETRY_MS = 2 * 60 * 1000;
const WATCH_MS = 5000;
const FIRST_MS = 15000;
const STUCK_MS = 20000;
const STUCK = 'Un envoi vers l’ancienne adresse est resté bloqué. Ferme BigBro, puis rouvre-le : rien n’est perdu.';

// Finished parts wait in the queue of their account until the PC confirms it has them; a file there = not sent yet.
const queued = (p) => partsIn(queueDir(p));

const accountKey = (p) => (p ? accountId(p) : null);
// Once per phone: the person was told to warn the people around them.
const WARNED = new File(Paths.document, 'warned.txt');

// Once per phone: Android was asked to show its reminder while recording.
const NOTIFIED = new File(Paths.document, 'notification-asked.txt');

// The parts that can still be erased, kept for the next launch. Never prevents a part from being queued.
const recentFile = (p) => new File(accountDir(p), 'recent.json');
const mine = () => recent.current.filter((x) => x.account === accountKey(pairingRef.current));
const keepRecent = () => {
  if (!pairingRef.current) return;
  try { recentFile(pairingRef.current).writeSync(JSON.stringify(mine().map(({ name, startMs, endMs }) => ({ name, startMs, endMs })))); } catch { /* phone full: in memory only */ }
};
const readRecent = (p) => {
  let list = null;
  try { const f = recentFile(p); if (f.exists) list = JSON.parse(f.textSync()); } catch { /* unreadable: as if empty */ }
  const known = new Set(recent.current.map((x) => x.name));
  recent.current = [...stillRecent(list, Date.now()).filter((x) => !known.has(x.name)).map((x) => ({ ...x, queue: queueDir(p), account: accountId(p) })), ...recent.current];
};

// "Effacé." is only said once the PC has accepted it.
const ERASED_HERE = 'Effacé ici. Sur le PC dès qu’il répond.';
const sayErased = () => {
  const waits = pairingRef.current && eraseDir(pairingRef.current).list().length > 0;
  setNotice(`${waits ? ERASED_HERE : 'Effacé.'}${rec.current && !rec.current.since ? ' L’enregistrement continue.' : ''}`);
};

const mmss = (ms) => `${Math.floor(ms / 60000)}:${String(Math.floor(ms / 1000) % 60).padStart(2, '0')}`;

// What records lives as long as the app, not as its screen: on Android, Back, a swipe in the recent apps or another
// text size closes the screen while the recording goes on. The next screen, which may open before the last one is
// gone, takes it over: nothing here is emptied when a screen closes.
// null: stopped. { prefix, startMs, clock, part, queue, account }: recording. { since }: interrupted, the microphone
// is off but the person did not stop: it is started again as soon as possible.
const rec = { current: null };
const pairingRef = { current: null };
const authRefused = { current: false };
const uploading = { current: null }; // the AbortController of the upload() under way
const again = { current: false }; // upload() was called while it was running
const recent = { current: [] }; // parts finished lately, for eraseRecent: { name, queue, account, startMs, endMs }
const partStartedMs = { current: 0 };
const endExpected = { current: false }; // the recorder stops itself at the end of each part
const endsAt = { current: 0 }; // when, on a clock that never jumps (performance.now)
const offSeen = { current: false }; // the last check found the microphone off
const chain = { current: Promise.resolve() }; // recorder operations, one at a time
const onStatus = { current: null };

const readClock = () => ({ wall: Date.now(), steady: performance.now(), offset: new Date().getTimezoneOffset() });
const serial = (fn) => (chain.current = chain.current.then(fn, fn));
const recordingName = () => rec.current?.prefix && partName(rec.current.prefix, rec.current.part);

// One recorder, never released. Made at the first use, never while a screen is drawn: Android may not know its activity yet.
let made = null;
const theRecorder = () => {
  if (!made) {
    made = new AudioModule.AudioRecorder({ ...OPTIONS, ...OPTIONS[Platform.OS] });
    made.addListener('recordingStatusUpdate', (st) => onStatus.current?.(st));
  }
  return made;
};

// What any open screen shows of all this. recording: copy of rec.current. first: see firstday.js.
let shown = { recording: null, waiting: [], sending: false, sent: [], errors: {}, notice: null, full: false, first: null };
const screens = new Set();
const onShow = (f) => { screens.add(f); return () => screens.delete(f); };
const show = (change) => { shown = { ...shown, ...change }; screens.forEach((f) => f()); };
const setNotice = (notice) => show({ notice });
const isFull = () => { try { return nearlyFull(Paths.availableDiskSpace); } catch { return false; } };
const refresh = () => show({ waiting: queued(pairingRef.current), recording: rec.current && { ...rec.current }, full: isFull() });

// Kept in the folder of the account: the first text is followed across launches, and told only once.
// accountPath: an upload that ends late must not bring back the folder of an account that moved away.
const firstFile = (p) => new File(accountPath(p), 'first-text.json');
const readFirst = (p) => { try { const f = firstFile(p); return f.exists ? JSON.parse(f.textSync()) : null; } catch { return null; } };
const keepFirst = (p, first) => {
  if (!accountPath(p).exists) return;
  try { firstFile(p).writeSync(JSON.stringify(first)); } catch { /* phone full: the sending goes on */ }
  if (accountKey(p) === accountKey(pairingRef.current)) show({ first });
};

// Launch: ends a move to a new address that was cut (see usePairing). Returns the pairing to use. Whatever fails here
// is for the next launch: the app opens all the same.
const finishMove = async (stored) => {
  let used = stored;
  try {
    const text = await SecureStore.getItemAsync('moving').catch(() => ''); // unreadable: dropped, like one of another account
    if (text === null) return used;
    const to = unfinishedMove(stored, text);
    if (to) {
      follow(stored, to);
      used = to;
      await SecureStore.setItemAsync('pairing', JSON.stringify(to));
    }
    await SecureStore.deleteItemAsync('moving');
  } catch { /* 'moving' is still there */ }
  return used;
};

// Asks the PC what became of the last part sent, until this account has a text.
function useFirstText(pairing, part) {
  useEffect(() => { show({ first: pairing && readFirst(pairing) }); }, [pairing]);
  useEffect(() => {
    if (!pairing || !follows(readFirst(pairing))) return undefined;
    let current = true, timer = null, looked = false;
    const look = async () => {
      if (AppState.currentState !== 'active') return;
      try {
        const answer = await ask(pairing, 'days');
        if (!current) return;
        let first = firstText(answer, readFirst(pairing));
        // Nothing is read that fast: it is about a trial made in the same minute.
        if (first.state === 'silent' && !looked) first = { ...first, state: 'writing' };
        looked = true;
        keepFirst(pairing, first);
        if (!follows(first)) clearInterval(timer);
      } catch { /* PC unreachable: at the next look */ }
    };
    timer = setInterval(look, FIRST_MS);
    look();
    return () => { current = false; clearInterval(timer); };
  }, [pairing, part]);
}

export default function App() {
  const { recording, waiting, sending, sent, errors, notice, full, first } = useSyncExternalStore(onShow, () => shown);
  const [pairing, setPairing] = useState(pairingRef.current);
  const [scanning, setScanning] = useState(false);
  const [ai, setAi] = useState(false); // "Mon IA" is open
  const [profile, setProfile] = useState(false);
  const [guide, setGuide] = useState(false); // first launch, or "Relier un PC"
  const [now, setNow] = useState(Date.now());
  const [tab, setTab] = useState(rec.current ? 'record' : 'projects');
  const [trail, setTrail] = useState([]); // pages opened inside the tab
  const store = useDashboard(pairing);
  useFirstText(pairing, first?.part);
  useEffect(() => { if (first?.state === 'ready' && tab === 'activity' && trail.some((x) => x.day)) keepFirst(pairing, { state: 'seen' }); }, [first, tab, trail]);

  const checking = useRef(false);
  const asked = useRef(null); // the check of a new code under way, see checkCode

  const upload = useCallback(async () => {
    const p = pairingRef.current;
    if (uploading.current) { again.current = true; return; }
    if (!p || authRefused.current) return;
    const queue = queueDir(p), names = queued(p);
    const erasures = eraseDir(p).list();
    if (!names.length && !erasures.length) return;
    const { signal } = uploading.current = new AbortController(); // see stopSending
    show({ sending: names.length > 0 });
    // iOS delays 'background' transfers started while the screen is locked (Wi-Fi, charger…), or for as long as the PC is
    // away. While recording, the app is awake: send now. After Stop or a cut, let the system finish without the app.
    const session = () => (rec.current && !rec.current.since ? 'foreground' : 'background');
    try {
      const auth = basicAuth(p.user, p.password);
      for (const f of erasures) {
        try {
          const r = await f.upload(uploadUrl(p.url, f.name), { httpMethod: 'PUT', headers: { Authorization: auth }, mimeType: 'application/json', sessionType: session(), signal });
          if (r.status === 201 || r.status === 204) f.delete();
        } catch { break; } // PC unreachable: at the next try
      }
      if (shown.notice?.startsWith(ERASED_HERE) && accountKey(pairingRef.current) === accountKey(p)) sayErased(); // else a newer notice
      const r = await sendAll(names, async (name) => (await new File(queue, name).upload(uploadUrl(p.url, name), {
        httpMethod: 'PUT', headers: { Authorization: auth }, mimeType: 'audio/mp4', sessionType: session(), signal,
      })).status);
      r.sent.map((name) => new File(queue, name)).forEach((f) => f.exists && f.delete()); // may have been erased meanwhile
      if (r.sent.length) keepFirst(p, onSent(readFirst(p), names[0], r.sent.at(-1)));
      if (accountKey(pairingRef.current) === accountKey(p)) show({ sent: [...r.sent.reverse(), ...shown.sent].slice(0, 30) });
      if (pairingRef.current !== p || signal.aborted) return; // paired again meanwhile: these errors are not its own
      show({ errors: r.failed });
      authRefused.current = r.stopped;
    } finally {
      uploading.current = null;
      if (shown.notice === STUCK) setNotice(null);
      show({ sending: false });
      refresh();
      if (again.current || pairingRef.current !== p) { again.current = false; upload(); }
    }
  }, []);

  // When the current part began, and now.
  const partNow = () => ({ startMs: rec.current.startMs + (rec.current.part - 1) * PART_S * 1000, endMs: Date.now() });
  const justStarted = () => Math.abs(Date.now() - partStartedMs.current) < 3000; // abs: the clock may be set back

  // Puts the finished part in the queue. Once moved it is not there any more: never saved twice.
  const savePart = async (endMs = Date.now()) => {
    const r = rec.current, name = partName(r.prefix, r.part);
    try {
      const f = runningFile(name);
      if (!f.exists || !f.size) return;
      recent.current = [...stillRecent(recent.current, Date.now()), { startMs: partNow().startMs, endMs, name, queue: r.queue, account: r.account }];
      keepRecent();
      await f.move(new File(r.queue, name));
    } catch { /* stays there: recovered at the next launch */ }
  };

  // Stops the current part early (Arrêter, interruption) and queues it.
  const finishPart = async (endMs) => {
    endExpected.current = false;
    try { await theRecorder().stop(); } catch { /* already stopped */ }
    await savePart(endMs);
  };

  // The end of the part is timed by the recorder itself (forDuration), not by a JS timer: Android
  // pauses JS timers while the app is in the background, so a setTimeout never cut the parts.
  // The part has its final name and folder from the start: found again if the app is killed (recover).
  const startPart = async () => {
    const r = rec.current;
    try {
      // The options replace those of theRecorder(), on both systems: all of them are needed.
      await theRecorder().prepareToRecordAsync({ ...OPTIONS, directory: 'document', fileName: `${r.prefix} ${r.part}` });
      const ms = msUntilPartEnd(r.startMs, r.part, Date.now());
      theRecorder().record({ forDuration: ms / 1000 });
      if (!theRecorder().isRecording) throw new Error('le micro n’est pas disponible'); // iOS refuses without an error
      endsAt.current = performance.now() + ms;
      partStartedMs.current = Date.now();
      endExpected.current = true;
      offSeen.current = false;
    } catch (e) {
      try { await theRecorder().stop(); } catch { /* not started */ } // else Android refuses to prepare it again
      const f = runningFile(partName(r.prefix, r.part));
      if (f.exists) f.delete(); // nothing was recorded in it
      throw e;
    }
  };

  // New recording = new start time and part 1: the transcriber dates parts from that time.
  const startRecording = async () => {
    const start = new Date(), before = rec.current;
    rec.current = { prefix: recordingPrefix(start), startMs: start.getTime(), clock: readClock(), part: 1, queue: queueDir(pairingRef.current), account: accountKey(pairingRef.current) };
    try { await startPart(); } catch (e) { rec.current = before; throw e; }
    setNotice(null);
    refresh();
  };

  // The microphone went off (phone call, Siri, another app, error): saves the part, then tries to go on.
  const interrupt = async () => {
    const since = cutAt(partStartedMs.current, theRecorder().getStatus().durationMillis, Date.now());
    await finishPart(since);
    rec.current = { since };
    setNotice(null);
    await resume();
  };

  // A new recording rather than a next part: the times stay right.
  const resume = async () => {
    if (justStarted()) return; // it just failed: at the next check
    const { since } = rec.current;
    try {
      await startRecording();
      setNotice(resumedText(since, Date.now()));
    } catch { /* still interrupted: at the next check */ }
  };

  // Native events still reach JS in the background: the next part starts from here.
  onStatus.current = (st) => {
    if (!st.isFinished || !endExpected.current) return;
    if (st.url && st.url !== theRecorder().uri) return; // late news of a part already dealt with
    endExpected.current = false;
    const r = rec.current;
    const todo = decide({ state: 'recording', status: st, endsAt: endsAt.current, now: performance.now(), platform: Platform.OS });
    serial(async () => {
      if (!r || rec.current !== r) return; // stopped or erased meanwhile
      if (todo === 'interrupted') await interrupt();
      else await savePart();
      if (todo === 'stopped') {
        rec.current = null;
        setNotice('Arrêté depuis la notification.');
      }
      if (todo === 'next') {
        const moved = clockMoved(r.clock, readClock());
        if (!moved) r.part += 1;
        try { await (moved ? startRecording() : startPart()); } catch { rec.current = { since: Date.now() }; setNotice(null); }
      }
      refresh();
      upload();
    });
  };

  // Erases what was just recorded, here and on the PC, and goes on recording if it was.
  const eraseRecent = () => serial(async () => {
    const recording = rec.current && !rec.current.since;
    const { names } = partsToErase(mine(), Date.now()), erased = mine().filter((x) => names.includes(x.name)); // of this account only
    // Written down first: nothing is deleted here that the PC would keep. Moved once whole: upload() sends all it finds there.
    // Even for a part not sent yet: its upload may be under way.
    if (names.length && pairingRef.current) {
      const draft = new File(accountDir(pairingRef.current), 'erase.tmp');
      try {
        draft.writeSync(JSON.stringify({ names }));
        const request = (n) => { const f = new File(eraseDir(pairingRef.current), `erase-${n}.json`); return f.exists ? request(n + 1) : f; };
        await draft.move(request(Date.now()));
      } catch {
        try { if (draft.exists) draft.delete(); } catch { /* written over the next time */ }
        setNotice('Rien n’a été effacé : ce téléphone n’a pas pu garder ta demande. Libère de la place, puis réessaie.');
        return;
      }
    }
    if (recording) {
      endExpected.current = false;
      try { await theRecorder().stop(); } catch { /* already stopped */ }
      const f = runningFile(partName(rec.current.prefix, rec.current.part));
      if (f.exists) f.delete();
      rec.current = { since: Date.now() };
    }
    erased.flatMap((x) => [new File(x.queue, x.name), runningFile(x.name)]).forEach((f) => f.exists && f.delete());
    recent.current = recent.current.filter((x) => !erased.includes(x));
    keepRecent();
    if (names.length && pairingRef.current) forgetDays(pairingRef.current, daysOf(erased));
    show({ sent: shown.sent.filter((n) => !names.includes(n)) });
    const { first } = shown; // nothing to wait for any more, or an earlier part
    if (names.includes(first?.since)) keepFirst(pairingRef.current, null);
    else if (names.includes(first?.part)) keepFirst(pairingRef.current, { ...first, state: 'unknown', part: shown.sent[0] ?? first.since });
    if (recording) try { await startRecording(); } catch { /* interrupted: at the next check */ }
    refresh();
    sayErased();
    upload();
  }).catch((e) => { rec.current = null; refresh(); setNotice(`Erreur : ${e?.message ?? e}`); });

  const onErasePress = () => {
    const { from } = partsToErase([...mine(), ...(rec.current && !rec.current.since ? [partNow()] : [])], Date.now());
    if (from === null) return;
    const at = new Date(from);
    Alert.alert('Effacer les 15 dernières minutes ?',
      `Tout ce qui a été enregistré depuis ${at.getHours()} h ${String(at.getMinutes()).padStart(2, '0')} est effacé, son et texte, ici et sur le PC. On ne peut pas revenir en arrière.`,
      [{ text: 'Annuler', style: 'cancel' }, { text: 'Effacer', style: 'destructive', onPress: eraseRecent }]);
  };

  const onRecordPress = () => {
    if (rec.current || WARNED.exists) { toggleRecording(); return; }
    Alert.alert('Préviens les gens autour de toi',
      'En France, enregistrer des paroles privées sans l’accord de la personne est interdit, même pour un usage personnel. Dis que tu enregistres, et arrête si quelqu’un refuse.',
      [{ text: 'Annuler', style: 'cancel' }, { text: 'J’ai compris', onPress: () => { WARNED.writeSync('1'); toggleRecording(); } }]);
  };

  // Android 13 and later show nothing while recording unless the person agrees. A refusal changes nothing else.
  const askNotification = async () => {
    if (Platform.OS !== 'android' || Platform.Version < 33 || NOTIFIED.exists) return;
    await new Promise((done) => Alert.alert('Un rappel pendant l’enregistrement',
      'Android peut afficher un rappel tant que BigBro enregistre, avec un bouton pour arrêter.',
      [{ text: 'Continuer', onPress: done }]));
    try { await requestNotificationPermissionsAsync(); } catch { /* recording works without it */ }
    NOTIFIED.writeSync('1');
  };

  const mayRecord = async () => {
    const perm = await requestRecordingPermissionsAsync();
    if (perm.granted) await askNotification();
    else Alert.alert('Micro refusé', "Autorise le micro pour BigBro dans Réglages pour pouvoir enregistrer.");
    return perm.granted;
  };

  // The questions come before the chain: when their screen is closed they never get an answer, and would block it for good.
  const toggleRecording = (stopping = !!rec.current) => Promise.resolve(stopping || mayRecord()).then((ok) => ok && serial(async () => {
    if (stopping && !rec.current) return; // just stopped from the notification: never started again
    if (rec.current) {
      if (!rec.current.since) await finishPart();
      rec.current = null;
      setNotice(null);
      refresh();
      upload();
      return;
    }
    await setAudioModeAsync({
      allowsRecording: true, allowsBackgroundRecording: true, shouldPlayInBackground: true,
      // iOS lets an app start the microphone again from the background only if it mixes with the others.
      playsInSilentMode: true, interruptionMode: Platform.OS === 'ios' ? 'mixWithOthers' : 'doNotMix',
    });
    try {
      await startRecording();
    } catch (e) {
      rec.current = null;
      refresh();
      Alert.alert("Impossible d'enregistrer", String(e?.message ?? e));
    }
  })).catch((e) => setNotice(`Erreur : ${e?.message ?? e}`));

  // Every 5 s, and when the app comes back to the screen: is the microphone still on? If not, retries for as
  // long as the person does not stop.
  const watch = () => {
    if (checking.current || !rec.current) return;
    checking.current = true;
    serial(async () => {
      const r = rec.current;
      if (r && !r.since && (!endExpected.current || justStarted())) return; // just started, or its end is being dealt with
      const todo = decide({ state: !r ? 'stopped' : r.since ? 'interrupted' : 'recording', status: { isRecording: theRecorder().isRecording } });
      if (todo === 'retry') await resume();
      if (todo !== 'interrupted') return;
      // The event of a normal end, or of Stop in the notification, may be on its way: look again.
      if (!offSeen.current) { offSeen.current = true; setTimeout(watch, 300); return; }
      await interrupt();
      refresh();
      upload();
    }).finally(() => { checking.current = false; });
  };

  useEffect(() => {
    refresh();
    authRefused.current = false; // a refusal may have been temporary: asked again each time the app is opened, or comes back
    // In the chain of the recorder: nothing is recorded before the parts left by the last time are safe.
    const ready = serial(async () => {
      if (!pairingRef.current) { // else known since the last screen
        const stored = JSON.parse(await SecureStore.getItemAsync('pairing'));
        pairingRef.current = rec.current ? stored : await finishMove(stored);
      }
      try {
        const n = recover(pairingRef.current, recordingName());
        if (n) { setTab('record'); setNotice(n > 1 ? `${n} parties interrompues ont été récupérées.` : 'Une partie interrompue a été récupérée.'); }
      } catch { /* they stay there: at the next launch */ }
      if (!pairingRef.current) { setGuide(!rec.current); refresh(); return; }
      dropSharedCopies();
      adopt(pairingRef.current);
      readRecent(pairingRef.current);
      const awaited = readFirst(pairingRef.current);
      if (follows(awaited) || awaited?.state === 'ready') setTab('record'); // where the first text is told
      setPairing(pairingRef.current);
      refresh();
      upload();
    }).catch((e) => setNotice(`Erreur : ${e?.message ?? e}`));
    watch(); // something may be recording already
    const retry = setInterval(upload, RETRY_MS);
    const watcher = setInterval(watch, WATCH_MS);
    const tick = setInterval(() => setNow(Date.now()), 1000);
    const sub = AppState.addEventListener('change', (s) => { if (s === 'active') { authRefused.current = false; refresh(); watch(); upload(); } });
    // Pairing link opened from the phone camera (QR code of pair.sh).
    const onLink = (url) => {
      if (!url?.startsWith('bigbro://pair')) return;
      try { onPaired(parsePairing(url)); } catch (e) { Alert.alert('QR code', e.message); }
    };
    ready.then(() => Linking.getInitialURL()).then(onLink); // once the current account is known
    const linkSub = Linking.addEventListener('url', ({ url }) => ready.then(() => onLink(url)));
    return () => { clearInterval(retry); clearInterval(watcher); clearInterval(tick); sub.remove(); linkSub.remove(); asked.current = null; };
  }, []);

  // A scanned code, or a link opened on the phone. Never changes the account without a clear yes.
  const onPaired = (p) => {
    const old = pairingRef.current, same = old && accountId(old) === accountId(p);
    asked.current = null; // a check under way was about an older code
    if (same && old.password !== p.password) { checkCode(old, p); return; }
    setScanning(false);
    if (same) { usePairing(p); return; }
    if (rec.current) { stopFirst(); return; }
    if (old && sameAccount(old, p)) {
      Alert.alert('Ton PC a changé d’adresse', `C’est le même compte : ${accountName(p)}.\n\nTout ce qui attend sur ce téléphone partira à cette nouvelle adresse.`, [
        { text: 'Annuler', style: 'cancel' },
        { text: 'Continuer', onPress: () => usePairing(p) },
      ]);
      return;
    }
    Alert.alert(`Compte : ${accountName(p)}`, [
      old && `Ce téléphone est relié à : ${accountName(old)}.`,
      'Tout ce que tu enregistres ira dans ce compte. Vérifie que c’est bien le tien.',
      old && waitingText(waitingIn(old)),
    ].filter(Boolean).join('\n\n'), [
      { text: 'Annuler', style: 'cancel' },
      { text: old ? 'Changer de compte' : 'C’est le mien', onPress: () => usePairing(p) },
    ]);
  };

  const stopFirst = () => Alert.alert('Enregistrement en cours', 'Arrête-le avant de changer de compte.');

  // Same account, another password: the login that works only leaves for one the PC accepts, or on a clear yes.
  // The scanner, if the code came from it, stays open meanwhile: closing it, or another code, drops the answer.
  const checkCode = async (old, p) => {
    const mine = asked.current = {};
    setScanning((open) => open && 'checking');
    const { ok, status } = await checkPc(p);
    if (asked.current !== mine || pairingRef.current !== old) return;
    asked.current = null;
    if (status === 401 || status === 403) {
      setScanning((open) => !!open);
      Alert.alert('Code refusé', 'Ton PC ne reconnaît pas ce code. Rien n’a changé. Scanne celui qu’il affiche maintenant.');
      return;
    }
    setScanning(false);
    if (ok) { usePairing(p); return; }
    Alert.alert('PC injoignable', 'Impossible de vérifier ce nouveau code. Garde l’ancien si tes envois marchaient.', [
      { text: 'Garder l’ancien', style: 'cancel' },
      { text: 'Utiliser le nouveau', onPress: () => { if (pairingRef.current === old) usePairing(p); } },
    ]);
  };

  const usePairing = async (p) => {
    const old = pairingRef.current;
    if (rec.current && accountId(p) !== (old && accountId(old))) return; // started meanwhile
    const same = old && accountId(p) === accountId(old), moved = old && !same && sameAccount(old, p);
    // A part that could not reach its queue must not go to the next account.
    if (!same) try { recover(pairingRef.current, recordingName()); } catch { Alert.alert('Compte inchangé', 'Une partie enregistrée n’a pas pu être rangée. Ferme l’appli, rouvre-la, puis réessaie.'); return; }
    try {
      if (moved) {
        await SecureStore.setItemAsync('moving', JSON.stringify(p)); // cut from here on, the next launch finishes it
        if (pairingRef.current !== old) return;
        if (rec.current) { SecureStore.deleteItemAsync('moving').catch(() => {}); stopFirst(); return; } // started meanwhile
        forgetDays(old, []); // an answer on its way must not be kept in the folder that goes
        stopSending();
        follow(old, p); // nothing waits from here to pairingRef: nobody sees the old account without its folder
      } else await SecureStore.setItemAsync('pairing', JSON.stringify(p));
    } catch {
      Alert.alert('Compte inchangé', 'Ce téléphone n’a pas pu garder la nouvelle adresse. Rien n’est perdu : scanne à nouveau le QR code.');
      upload(); // the one under way may have been cancelled
      return;
    }
    // What can still be erased has moved too.
    if (moved) recent.current.filter((x) => x.account === accountId(old)).forEach((x) => Object.assign(x, { queue: queueDir(p), account: accountId(p) }));
    pairingRef.current = p;
    authRefused.current = false;
    adopt(p);
    readRecent(p);
    if (moved) keepRecent();
    setPairing(p);
    if (!same && !moved) show({ sent: [], notice: null });
    if (!same) { setTrail([]); setAi(false); }
    show({ errors: {} });
    refresh();
    upload();
    try {
      if (moved) await SecureStore.setItemAsync('pairing', JSON.stringify(p));
      await SecureStore.deleteItemAsync('moving'); // also one left by a move that failed
    } catch { /* the next launch does it */ }
  };

  // iOS can wait for days for an address that no longer exists. Should the cancel not work, only a new launch frees the queue.
  const stopSending = () => {
    const stuck = uploading.current;
    if (!stuck) return;
    stuck.abort();
    const look = () => setTimeout(() => {
      if (uploading.current !== stuck) return;
      if (rec.current) look(); else setNotice(STUCK); // never "close the app" while it records
    }, STUCK_MS);
    look();
  };

  // The clock draws this screen again every second. Not the board, which can hold a year: only when it changes, or the date.
  const today = new Date(now).toDateString();
  const board = useMemo(() => tab !== 'record' && (
    <Dashboard key={pairing ? accountId(pairing) : 'none'} tab={tab} trail={trail} setTrail={setTrail} store={store} pairing={pairing} onPair={() => setGuide(true)} onAi={() => setAi(true)} />
  ), [tab, trail, store, pairing, today]);

  if (scanning) return <Scanner checking={scanning === 'checking'} onPaired={onPaired} onCancel={() => { asked.current = null; setScanning(false); }} />;
  if (guide) return <Guide pairing={pairing} onScan={() => setScanning(true)} onClose={() => setGuide(false)} onStart={() => { setGuide(false); setProfile(false); setTab('record'); setTrail([]); }} />;

  if (ai && pairing) return <Ai pairing={pairing} filled={!!(store.data?.ai || store.data?.can)} state={store.data?.ai} onClose={() => { setAi(false); store.load(true); }} onSent={() => store.load(true)} />;
  if (profile) return <Profile pairing={pairing} ai={store.data?.ai} onClose={() => setProfile(false)} onPair={() => setGuide(true)} onAi={() => setAi(true)} />;

  const cut = recording?.since;
  const elapsed = recording && !cut && mmss(Math.max(0, now - recording.startMs)); // the clock may be set back
  const erasable = elapsed || partsToErase(mine(), now).names.length > 0;
  const problems = [...new Set(waiting.map((n) => errors[n]).filter(Boolean))]; // the same one for every part when the PC is off
  const go = (t) => { setTab(t); setTrail([]); };
  return (
    <View style={s.screen}>
      <StatusBar style="light" />
      {!trail.length && (
        <View style={s.header}>
          <Text style={[s.title, s.flex]} numberOfLines={1} maxFontSizeMultiplier={1.5} accessibilityRole="header">{TITLES[tab]}</Text>
          <Pressable onPress={() => setProfile(true)} style={({ pressed }) => [s.profile, pressed && s.pressed]} accessibilityRole="button" accessibilityLabel="Profil">
            <View aria-hidden><Image source={PROFILE} style={s.icon} tintColor={C.soft} fadeDuration={0} /></View>
          </Pressable>
        </View>
      )}
      {tab === 'record' ? (
        <ScrollView style={s.flex} contentContainerStyle={s.content}>
          <View style={s.recorder}>
            <View style={s.top}>
              {cut
                ? <Text style={s.cut} maxFontSizeMultiplier={1.5} accessibilityLiveRegion="polite">Micro coupé depuis {hhmm(cut)}</Text>
                : <Text style={[s.clock, !recording && s.clockOff]} maxFontSizeMultiplier={1.2}>{elapsed || '0:00'}</Text>}
            </View>
            <Press onPress={onRecordPress} style={[s.ring, cut && s.ringCut]} accessibilityLabel={recording ? "Arrêter l'enregistrement" : 'Enregistrer'}>
              <View style={[recording ? s.stop : s.start, cut && s.stopCut]} />
            </Press>
            <Text style={s.hint}>{cut
              ? 'BigBro réessaie. Garde l’appli ouverte pour reprendre plus vite.'
              : recording ? `Partie ${recording.part} en cours. ${GO_ON}`
              : pairing ? 'Envoyé à ton PC toutes les 15 minutes, même écran verrouillé.' : 'Gardé sur ce téléphone jusqu’à ce que tu relies un PC.'}</Text>
            {full && <Text style={[s.notice, s.centered]}>Presque plus de place sur ce téléphone.</Text>}
          </View>
          {erasable && <Button quiet erase label="Effacer les 15 dernières minutes" onPress={onErasePress} style={s.center} />}
          {notice && <Text style={notice.startsWith('Effacé.') ? s.muted : s.notice}>{notice}</Text>}

          <Text style={s.section}>Envois</Text>
          {waiting.length === 0 && <Text style={[s.muted, sent.length > 0 && s.ok]}>{sent.length ? 'Tout est arrivé sur ton PC.' : 'Rien en attente.'}</Text>}
          <View style={first && s.first} accessibilityLiveRegion="polite">
            {!!FIRST[first?.state] && <Text style={s.muted}>{FIRST[first.state]}</Text>}
            {first?.state === 'ready' && <Button quiet opens label="Ton texte est prêt, lire" onPress={() => { setTab('activity'); setTrail([{ day: first.day }]); }} />}
          </View>
          {problems.map((x) => <Text key={x} style={s.notice}>{x}</Text>)}
          {waiting.map((n) => (
            <View key={n} style={s.row} accessible>
              <Text style={[s.waiting, s.flex]}>{partLabel(n)}</Text>
              <Text style={[s.waitingState, !sending && errors[n] && s.late]}>{sending ? 'Envoi…' : 'En attente'}</Text>
            </View>
          ))}
          {sent.slice(0, SENT_SHOWN).map((n) => (
            <View key={n} style={s.row} accessible><Text style={[s.received, s.flex]}>{partLabel(n)}</Text><Text style={s.muted}>Reçu</Text></View>
          ))}
          {sent.length > SENT_SHOWN && <Text style={s.muted}>Et d’autres avant.</Text>}
        </ScrollView>
      ) : board}
      <View style={s.tabs}>
        <Tab name="projects" on={tab === 'projects'} onPress={go} />
        <Tab name="todo" on={tab === 'todo'} onPress={go} />
        {/* Opens the recorder, never stops it: a stray tap must not end the day's recording. */}
        <Press onPress={() => go('record')} outer={s.micTab} style={[s.mic, elapsed && s.micOn, cut && s.micCut]} accessibilityRole="tab"
          accessibilityLabel={cut ? 'Micro coupé, BigBro réessaie' : recording ? 'Enregistrement en cours' : 'Enregistrer'} accessibilityState={{ selected: tab === 'record' }}>
          {recording ? <Text style={[s.micTime, cut && s.micCutText]} maxFontSizeMultiplier={1.2}>{cut ? 'Coupé' : elapsed}</Text> : <View style={s.micDot} />}
        </Press>
        <Tab name="activity" on={tab === 'activity'} onPress={go} />
        <Tab name="people" on={tab === 'people'} onPress={go} />
      </View>
    </View>
  );
}

// "2026-12-24_10-49-00 1.m4a" -> "10:49, partie 1"
const partLabel = (n) => `${n.slice(11, 16).replace('-', ':')}, partie ${n.slice(20).replace('.m4a', '')}`;

const TITLES = { projects: 'Projets', todo: 'À faire', record: 'Enregistrer', activity: 'Journées', people: 'Personnes' };
const GO_ON = Platform.OS === 'android' ? 'Tu peux fermer l’appli, ça continue.' : 'Tu peux verrouiller l’écran, mais ne ferme pas l’appli.';
const FIRST = { writing: 'Ton PC écrit le texte.', silent: 'Aucune parole entendue dans cet essai.' };
const SENT_SHOWN = 5;
const PROFILE = require('./assets/icons/profile.png');
const ICONS = { // idle, active
  projects: [require('./assets/icons/folder.png'), require('./assets/icons/folder-on.png')],
  todo: [require('./assets/icons/todo.png'), require('./assets/icons/todo-on.png')],
  activity: [require('./assets/icons/days.png'), require('./assets/icons/days-on.png')],
  people: [require('./assets/icons/people.png'), require('./assets/icons/people-on.png')],
};

// Both drawings stay mounted: changing the source of one image would leave it empty while the other loads.
const Tab = ({ name, on, onPress }) => (
  <Pressable onPress={() => onPress(name)} style={({ pressed }) => [s.tab, pressed && s.pressed]} accessibilityRole="tab" accessibilityState={{ selected: on }}>
    <View style={s.icon} aria-hidden>
      <Image source={ICONS[name][0]} style={[s.icon, on && s.hidden]} tintColor={C.dim} fadeDuration={0} />
      <Image source={ICONS[name][1]} style={[s.icon, s.over, !on && s.hidden]} tintColor={C.text} fadeDuration={0} />
    </View>
    <Text style={[s.tabText, on && s.tabOn]} numberOfLines={1} maxFontSizeMultiplier={1.2}>{TITLES[name]}</Text>
  </Pressable>
);

// checking: the code just read is being tried on the PC.
function Scanner({ checking, onPaired, onCancel }) {
  const [permission, requestPermission, readPermission] = useCameraPermissions();
  const [error, setError] = useState(null);
  const read = useRef(null); // the last code: the camera sees the same one many times a second

  useEffect(() => {
    const back = BackHandler.addEventListener('hardwareBackPress', () => { onCancel(); return true; });
    const sub = AppState.addEventListener('change', (s) => { if (s === 'active') readPermission(); }); // back from the settings
    return () => { back.remove(); sub.remove(); };
  }, []);
  const told = checking ? 'Je vérifie ce code…' : error;
  useEffect(() => { if (told) AccessibilityInfo.announceForAccessibility(told); }, [told]);

  if (!permission) return <View style={s.screen} />;
  if (!permission.granted) {
    return (
      <View style={s.ask}>
        <Text style={s.text}>{permission.canAskAgain ? 'BigBro a besoin de la caméra pour lire le QR code du PC.' : 'La caméra est refusée. Autorise-la dans les réglages du téléphone.'}</Text>
        {permission.canAskAgain
          ? <Button label="Autoriser" onPress={requestPermission} />
          : <Button label="Ouvrir les réglages" onPress={() => Linking.openSettings()} />}
        <Button quiet label="Annuler" onPress={onCancel} />
      </View>
    );
  }
  return (
    <View style={s.scanner}>
      <CameraView style={StyleSheet.absoluteFill} barcodeScannerSettings={{ barcodeTypes: ['qr'] }}
        onBarcodeScanned={({ data }) => {
          if (checking) return;
          if (data === read.current) { setError('Ton PC ne reconnaît pas ce code.'); return; } // still here: it was refused
          try {
            const p = parsePairing(data);
            read.current = data;
            onPaired(p);
          } catch (e) {
            setError(e.message);
          }
        }} />
      <View style={s.scanBar}>
        <Text style={s.scanText}>{told ?? 'Vise le QR code affiché sur le PC'}</Text>
        <Pressable onPress={onCancel} style={s.scanCancel} accessibilityRole="button"><Text style={[s.scanText, s.strong]}>Annuler</Text></Pressable>
      </View>
    </View>
  );
}

const s = StyleSheet.create({
  flex: { flex: 1 },
  screen: { flex: 1, paddingTop: TOP, backgroundColor: C.bg },
  pressed: { backgroundColor: C.raised },
  header: { height: 52, flexDirection: 'row', alignItems: 'center', paddingLeft: 20, paddingRight: 10 },
  title: { ...T.title, lineHeight: undefined, color: C.text }, // see tabText
  profile: { width: 44, height: 44, borderRadius: 22, alignItems: 'center', justifyContent: 'center' },
  icon: { width: 24, height: 24 },
  over: { position: 'absolute' },
  hidden: { opacity: 0 },
  content: { paddingHorizontal: 20, paddingBottom: 40 },
  recorder: { alignItems: 'center', paddingVertical: 32, gap: 24 },
  // As high as the clock, or two lines of text, at any text size: the button stays under the finger when one replaces the other.
  top: { minHeight: 96, justifyContent: 'center' },
  clock: { color: C.text, fontSize: 64, fontWeight: '300', letterSpacing: -2, fontVariant: ['tabular-nums'] },
  clockOff: { color: C.box },
  cut: { ...T.title, lineHeight: undefined, color: C.amber, textAlign: 'center' },
  ring: { width: 92, height: 92, borderRadius: 46, borderWidth: 4, borderColor: C.text, alignItems: 'center', justifyContent: 'center' },
  start: { width: 74, height: 74, borderRadius: 37, backgroundColor: C.rec },
  stop: { width: 34, height: 34, borderRadius: 7, backgroundColor: C.rec },
  ringCut: { borderColor: C.box },
  stopCut: { backgroundColor: C.text },
  hint: { ...T.body, color: C.dim, textAlign: 'center', maxWidth: 300 },
  center: { alignSelf: 'center' },
  centered: { textAlign: 'center' },
  first: { marginBottom: 8 },
  notice: { ...T.small, color: C.amber },
  section: { ...T.head, color: C.text, marginTop: 24, marginBottom: 4 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 8 },
  waiting: { ...T.body, color: C.text, fontVariant: ['tabular-nums'] },
  waitingState: { ...T.small, color: C.soft },
  late: { color: C.amber },
  received: { ...T.body, color: C.dim, fontVariant: ['tabular-nums'] },
  muted: { ...T.small, color: C.dim },
  ok: { color: C.green },
  strong: { fontWeight: '600' },
  tabs: { flexDirection: 'row', paddingTop: 8, paddingBottom: BOTTOM, paddingHorizontal: 4, backgroundColor: C.bg, borderTopWidth: StyleSheet.hairlineWidth, borderColor: C.line2 },
  tab: { flex: 1, height: 48, gap: 2, borderRadius: 12, alignItems: 'center', justifyContent: 'center' },
  tabText: { ...T.tab, lineHeight: undefined, color: C.dim }, // the line height grows past maxFontSizeMultiplier and pushes the icon up
  tabOn: { color: C.text, fontWeight: '600' },
  micTab: { width: 68, height: 48, alignItems: 'center', justifyContent: 'center' }, // narrower than a tab: leaves room for the longest word
  mic: { width: 60, height: 44, borderRadius: 22, backgroundColor: C.line2, alignItems: 'center', justifyContent: 'center' },
  micOn: { backgroundColor: C.recOn },
  micCut: { borderWidth: 1.5, borderColor: C.amber },
  micCutText: { color: C.amber },
  micDot: { width: 18, height: 18, borderRadius: 9, backgroundColor: C.rec },
  micTime: { ...T.tab, color: C.text, fontWeight: '700', fontVariant: ['tabular-nums'] },
  ask: { flex: 1, backgroundColor: C.bg, justifyContent: 'center', padding: 20, gap: 12 },
  text: { ...T.body, color: C.text },
  // Over the picture of the camera: plain black and white.
  scanner: { flex: 1, backgroundColor: '#000' },
  scanBar: { position: 'absolute', left: 0, right: 0, bottom: 0, padding: 24, paddingBottom: 40, backgroundColor: 'rgba(0,0,0,0.6)' },
  scanText: { ...T.body, color: '#fff', textAlign: 'center' },
  scanCancel: { minHeight: 48, justifyContent: 'center' },
});
