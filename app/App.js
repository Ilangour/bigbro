import { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, AppState, Linking, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { StatusBar } from 'expo-status-bar';
import {
  AudioQuality, IOSOutputFormat, requestRecordingPermissionsAsync, setAudioModeAsync, useAudioRecorder,
} from 'expo-audio';
import { CameraView, useCameraPermissions } from 'expo-camera';
import { File, Paths } from 'expo-file-system';
import * as SecureStore from 'expo-secure-store';
import { adopt, dropSharedCopies, eraseDir, partsIn, queueDir } from './account';
import {
  accountId, accountName, basicAuth, msUntilPartEnd, parsePairing, PART_S, partName, partsToErase, recordingPrefix, sendAll, uploadUrl,
} from './logic';
import Dashboard, { useDashboard } from './Dashboard';
import Guide from './Guide';
import Ai from './Ai';
import Profile from './Profile';
import { BOTTOM, C, TOP } from './theme';

// Speech for Whisper: mono, 16 kHz (what the transcriber decodes to anyway), AAC in .m4a.
const OPTIONS = {
  extension: '.m4a', sampleRate: 16000, numberOfChannels: 1, bitRate: 32000,
  android: { outputFormat: 'mpeg4', audioEncoder: 'aac' },
  ios: { outputFormat: IOSOutputFormat.MPEG4AAC, audioQuality: AudioQuality.HIGH },
  web: { mimeType: 'audio/webm', bitsPerSecond: 32000 },
};
const RETRY_MS = 2 * 60 * 1000;
const WATCH_MS = 5000;

// Finished parts wait in the queue of their account until the PC confirms it has them; a file there = not sent yet.
const queued = (p) => partsIn(queueDir(p));

const accountKey = (p) => (p ? accountId(p) : null);
// Once per phone: the person was told to warn the people around them.
const WARNED = new File(Paths.document, 'warned.txt');

const mmss = (ms) => `${Math.floor(ms / 60000)}:${String(Math.floor(ms / 1000) % 60).padStart(2, '0')}`;

export default function App() {
  // The listener is wired once by the hook: it forwards to the current handler.
  const onStatus = useRef(null);
  const recorder = useAudioRecorder(OPTIONS, (st) => onStatus.current?.(st));
  const [pairing, setPairing] = useState(null);
  const [scanning, setScanning] = useState(false);
  const [ai, setAi] = useState(false); // "Mon IA" is open
  const [profile, setProfile] = useState(false);
  const [guide, setGuide] = useState(false); // first launch, or "Relier un PC"
  const [recording, setRecording] = useState(null); // { prefix, startMs, part }
  const [waiting, setWaiting] = useState([]);
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState([]);
  const [errors, setErrors] = useState({});
  const [notice, setNotice] = useState(null);
  const [now, setNow] = useState(Date.now());
  const [tab, setTab] = useState('projects');
  const [trail, setTrail] = useState([]); // pages opened inside the tab
  const store = useDashboard(pairing);

  // Refs: read by callbacks, which would otherwise see the state of when they were created.
  const rec = useRef(null);
  const pairingRef = useRef(null);
  const authRefused = useRef(false);
  const uploading = useRef(false);
  const again = useRef(false); // upload() was called while it was running
  const recent = useRef([]); // parts finished lately, for eraseRecent: { name, queue, account, startMs, endMs }
  const partStartedMs = useRef(0);
  const endExpected = useRef(false); // the recorder stops itself at the end of each part
  const chain = useRef(Promise.resolve()); // recorder operations, one at a time

  const serial = (fn) => (chain.current = chain.current.then(fn, fn));
  const refresh = () => { setWaiting(queued(pairingRef.current)); setRecording(rec.current && { ...rec.current }); };

  const upload = useCallback(async () => {
    const p = pairingRef.current;
    if (uploading.current) { again.current = true; return; }
    if (!p || authRefused.current) return;
    const queue = queueDir(p), names = queued(p);
    const erasures = eraseDir(p).list();
    if (!names.length && !erasures.length) return;
    uploading.current = true;
    setSending(names.length > 0);
    try {
      const auth = basicAuth(p.user, p.password);
      for (const f of erasures) {
        try {
          const r = await f.upload(uploadUrl(p.url, f.name), { httpMethod: 'PUT', headers: { Authorization: auth }, mimeType: 'application/json' });
          if (r.status === 201 || r.status === 204) f.delete();
        } catch { break; } // PC unreachable: at the next try
      }
      const r = await sendAll(names, async (name) => (await new File(queue, name).upload(uploadUrl(p.url, name), {
        httpMethod: 'PUT', headers: { Authorization: auth }, mimeType: 'audio/mp4',
        // iOS delays 'background' transfers started while the screen is locked (Wi-Fi, charger…). While
        // recording, the app is awake: send now. After Stop, let the system finish without the app.
        sessionType: rec.current ? 'foreground' : 'background',
      })).status);
      r.sent.map((name) => new File(queue, name)).forEach((f) => f.exists && f.delete()); // may have been erased meanwhile
      if (pairingRef.current !== p) return; // the account changed meanwhile: this is not its list
      setSent((s) => [...r.sent.reverse(), ...s].slice(0, 30));
      setErrors(r.failed);
      authRefused.current = r.stopped;
    } finally {
      uploading.current = false;
      setSending(false);
      refresh();
      if (again.current || pairingRef.current !== p) { again.current = false; upload(); }
    }
  }, []);

  // When the current part began, and now.
  const partNow = () => ({ startMs: rec.current.startMs + (rec.current.part - 1) * PART_S * 1000, endMs: Date.now() });
  const mine = () => recent.current.filter((x) => x.account === accountKey(pairingRef.current));

  // Puts the finished part in the queue.
  const savePart = async (uri) => {
    const r = rec.current;
    const f = uri && new File(uri);
    if (!r || !f?.exists || !f.size) return;
    const name = partName(r.prefix, r.part);
    await f.move(new File(r.queue, name));
    recent.current = [...recent.current, { ...partNow(), name, queue: r.queue, account: r.account }].slice(-10);
  };

  // Stops the current part early (Arrêter, interruption) and queues it.
  const finishPart = async () => {
    endExpected.current = false;
    await recorder.stop();
    await savePart(recorder.uri);
  };

  // The end of the part is timed by the recorder itself (forDuration), not by a JS timer: Android
  // pauses JS timers while the app is in the background, so a setTimeout never cut the parts.
  const startPart = async () => {
    await recorder.prepareToRecordAsync();
    const r = rec.current;
    endExpected.current = true;
    recorder.record({ forDuration: msUntilPartEnd(r.startMs, r.part, Date.now()) / 1000 });
    partStartedMs.current = Date.now();
  };

  // New recording = new start time and part 1: the transcriber dates parts from that time.
  const startRecording = async () => {
    const start = new Date();
    rec.current = { prefix: recordingPrefix(start), startMs: start.getTime(), part: 1, queue: queueDir(pairingRef.current), account: accountKey(pairingRef.current) };
    await startPart();
    setNotice(null);
    refresh();
  };

  // Native events still reach JS in the background: the next part starts from here.
  onStatus.current = (st) => {
    if (!st.isFinished || !endExpected.current) return;
    endExpected.current = false;
    serial(async () => {
      if (!rec.current) return;
      await savePart(st.url ?? recorder.uri);
      rec.current.part += 1;
      try {
        await startPart();
      } catch (e) {
        rec.current = null;
        setNotice(`Enregistrement arrêté : ${e?.message ?? e}. Rouvre BigBro et relance.`);
      }
      refresh();
      upload();
    });
  };

  // Erases what was just recorded, here and on the PC, and goes on recording if it was.
  const eraseRecent = () => serial(async () => {
    const recording = !!rec.current;
    const { names } = partsToErase(mine(), Date.now());
    if (recording) {
      endExpected.current = false;
      try { await recorder.stop(); } catch { /* already stopped */ }
      const f = recorder.uri && new File(recorder.uri);
      if (f?.exists) f.delete();
      rec.current = null;
    }
    recent.current.filter((x) => names.includes(x.name)).map((x) => new File(x.queue, x.name)).forEach((f) => f.exists && f.delete());
    recent.current = recent.current.filter((x) => !names.includes(x.name));
    // Even for a part not sent yet: its upload may be under way.
    if (names.length && pairingRef.current) new File(eraseDir(pairingRef.current), `erase-${Date.now()}.json`).writeSync(JSON.stringify({ names }));
    setSent((x) => x.filter((n) => !names.includes(n)));
    if (recording) await startRecording();
    refresh();
    setNotice(recording ? 'Effacé. L’enregistrement continue.' : 'Effacé.');
    upload();
  }).catch((e) => { rec.current = null; refresh(); setNotice(`Erreur : ${e?.message ?? e}`); });

  const onErasePress = () => {
    const { from } = partsToErase([...mine(), ...(rec.current ? [partNow()] : [])], Date.now());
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

  const toggleRecording = () => serial(async () => {
    if (rec.current) {
      await finishPart();
      rec.current = null;
      refresh();
      upload();
      return;
    }
    const perm = await requestRecordingPermissionsAsync();
    if (!perm.granted) {
      Alert.alert('Micro refusé', "Autorise le micro pour BigBro dans Réglages pour pouvoir enregistrer.");
      return;
    }
    await setAudioModeAsync({
      allowsRecording: true, allowsBackgroundRecording: true, shouldPlayInBackground: true,
      playsInSilentMode: true, interruptionMode: 'doNotMix',
    });
    try {
      await startRecording();
    } catch (e) {
      rec.current = null;
      refresh();
      Alert.alert("Impossible d'enregistrer", String(e?.message ?? e));
    }
  }).catch((e) => setNotice(`Erreur : ${e?.message ?? e}`));

  // A phone call (or Siri, another app taking the mic) stops the recorder. The part is saved, then
  // a new recording is started as soon as the system lets us: the times stay right.
  const watch = () => serial(async () => {
    const r = rec.current;
    if (!r || !endExpected.current || Date.now() - partStartedMs.current < 3000 || recorder.getStatus().isRecording) return;
    try { await finishPart(); } catch { /* already stopped */ }
    try {
      await startRecording();
      setNotice(`Enregistrement coupé à ${new Date().toLocaleTimeString().slice(0, 5)}, reparti tout seul.`);
    } catch {
      setNotice('Enregistrement coupé (appel ?). Rouvre BigBro pour reprendre.');
      partStartedMs.current = Date.now(); // try again at the next check
    }
    upload();
  });

  useEffect(() => {
    refresh();
    const ready = SecureStore.getItemAsync('pairing').then((v) => {
      if (!v) { setGuide(true); return; }
      pairingRef.current = JSON.parse(v);
      dropSharedCopies();
      adopt(pairingRef.current);
      setPairing(pairingRef.current);
      refresh();
      upload();
    });
    const retry = setInterval(upload, RETRY_MS);
    const watcher = setInterval(watch, WATCH_MS);
    const tick = setInterval(() => setNow(Date.now()), 1000);
    const sub = AppState.addEventListener('change', (s) => { if (s === 'active') { refresh(); upload(); } });
    // Pairing link opened from the phone camera (QR code of pair.sh).
    const onLink = (url) => {
      if (!url?.startsWith('bigbro://pair')) return;
      try { onPaired(parsePairing(url)); } catch (e) { Alert.alert('QR code', e.message); }
    };
    ready.then(() => Linking.getInitialURL()).then(onLink); // once the current account is known
    const linkSub = Linking.addEventListener('url', ({ url }) => onLink(url));
    return () => { clearInterval(retry); clearInterval(watcher); clearInterval(tick); sub.remove(); linkSub.remove(); };
  }, []);

  // A scanned code, or a link opened on the phone. Never changes the account without a clear yes.
  const onPaired = (p) => {
    const old = pairingRef.current;
    setScanning(false);
    if (old && accountId(old) === accountId(p)) { usePairing(p); return; } // same account, new code
    if (rec.current) {
      Alert.alert('Enregistrement en cours', 'Arrête-le avant de changer de compte.');
      return;
    }
    const left = old ? queued(old).length : 0;
    Alert.alert(`Compte : ${accountName(p)}`, [
      old && `Ce téléphone est relié à : ${accountName(old)}.`,
      'Tout ce que tu enregistres ira dans ce compte. Vérifie que c’est bien le tien.',
      left > 0 && `${left} partie(s) en attente restent dans l’ancien compte. Elles partiront quand tu le relieras à nouveau.`,
    ].filter(Boolean).join('\n\n'), [
      { text: 'Annuler', style: 'cancel' },
      { text: old ? 'Changer de compte' : 'C’est le mien', onPress: () => usePairing(p) },
    ]);
  };

  const usePairing = async (p) => {
    if (rec.current && accountId(p) !== (pairingRef.current && accountId(pairingRef.current))) return; // started meanwhile
    const same = pairingRef.current && accountId(p) === accountId(pairingRef.current);
    await SecureStore.setItemAsync('pairing', JSON.stringify(p));
    pairingRef.current = p;
    authRefused.current = false;
    adopt(p);
    setPairing(p);
    if (!same) { setSent([]); setTrail([]); setAi(false); }
    setErrors({});
    refresh();
    upload();
  };

  if (scanning) return <Scanner onPaired={onPaired} onCancel={() => setScanning(false)} />;
  if (guide) return <Guide pairing={pairing} onScan={() => setScanning(true)} onClose={() => setGuide(false)} />;

  if (ai && pairing) return <Ai pairing={pairing} state={store.data?.ai} onClose={() => { setAi(false); store.load(true); }} onSent={() => store.load(true)} />;
  if (profile) return <Profile pairing={pairing} ai={store.data?.ai} onClose={() => setProfile(false)} onPair={() => setGuide(true)} onAi={() => setAi(true)} />;

  const elapsed = recording && mmss(now - recording.startMs);
  const erasable = recording || partsToErase(mine(), now).names.length > 0;
  const go = (t) => { setTab(t); setTrail([]); };
  return (
    <View style={s.screen}>
      <StatusBar style="light" />
      {tab === 'record' ? (
        <ScrollView style={s.flex} contentContainerStyle={s.content}>
          <View style={s.head}>
            <Text style={[s.title, s.flex]} accessibilityRole="header">Enregistrer</Text>
            <Pressable onPress={() => setProfile(true)} style={s.link} accessibilityRole="button"><Text style={s.linkText}>Profil</Text></Pressable>
          </View>
          <View style={s.recorder}>
            <Text style={[s.clock, !recording && s.clockOff]}>{elapsed ?? '0:00'}</Text>
            <Pressable onPress={onRecordPress} style={({ pressed }) => [s.ring, pressed && s.pressed]}
              accessibilityRole="button" accessibilityLabel={recording ? "Arrêter l'enregistrement" : 'Enregistrer'}>
              <View style={recording ? s.stop : s.start} />
            </Pressable>
            <Text style={s.hint}>{recording
              ? `Partie ${recording.part} en cours. Tu peux verrouiller l'écran.`
              : "Envoyé à ton PC toutes les 15 minutes, même écran verrouillé."}</Text>
          </View>
          {erasable && (
            <Pressable onPress={onErasePress} style={[s.link, s.center]} accessibilityRole="button">
              <Text style={s.linkText}>Effacer les 15 dernières minutes</Text>
            </Pressable>
          )}
          {notice && <Text style={s.notice}>{notice}</Text>}

          <Text style={s.section}>Envois</Text>
          {waiting.length === 0 && <Text style={s.muted}>{sent.length ? 'Tout est arrivé sur ton PC.' : 'Rien en attente.'}</Text>}
          {waiting.map((n) => (
            <View key={n} style={s.row}>
              <View style={s.flex}><Text style={s.rowText}>{partLabel(n)}</Text>{errors[n] && <Text style={s.notice}>{errors[n]}</Text>}</View>
              <Text style={s.muted}>{sending ? 'Envoi…' : 'En attente'}</Text>
            </View>
          ))}
          {sent.map((n) => (
            <View key={n} style={s.row}><Text style={[s.rowText, s.flex]}>{partLabel(n)}</Text><Text style={s.ok}>Reçu</Text></View>
          ))}
        </ScrollView>
      ) : (
        <Dashboard key={pairing ? accountId(pairing) : 'none'} tab={tab} trail={trail} setTrail={setTrail} store={store} pairing={pairing} onPair={() => setGuide(true)} onAi={() => setAi(true)} />
      )}
      <View style={s.tabs}>
        <Tab label="Projets" on={tab === 'projects'} onPress={() => go('projects')} />
        <Tab label="À faire" on={tab === 'todo'} onPress={() => go('todo')} />
        {/* Opens the recorder, never stops it: a stray tap must not end the day's recording. */}
        <Pressable onPress={() => go('record')} style={s.tab} accessibilityRole="tab"
          accessibilityLabel={recording ? 'Enregistrement en cours' : 'Enregistrer'} accessibilityState={{ selected: tab === 'record' }}>
          <View style={[s.mic, recording && s.micOn]}>
            {recording ? <Text style={s.micTime}>{elapsed}</Text> : <View style={s.micDot} />}
          </View>
        </Pressable>
        <Tab label="Journées" on={tab === 'activity'} onPress={() => go('activity')} />
        <Tab label="Personnes" on={tab === 'people'} onPress={() => go('people')} />
      </View>
    </View>
  );
}

// "2026-12-24_10-49-00 1.m4a" -> "10:49, partie 1"
const partLabel = (n) => `${n.slice(11, 16).replace('-', ':')}, partie ${n.slice(20).replace('.m4a', '')}`;

const Tab = ({ label, on, onPress }) => (
  <Pressable onPress={onPress} style={s.tab} accessibilityRole="tab" accessibilityState={{ selected: on }}>
    <Text style={[s.tabText, on && s.tabOn]} numberOfLines={1}>{label}</Text>
  </Pressable>
);

function Scanner({ onPaired, onCancel }) {
  const [permission, requestPermission] = useCameraPermissions();
  const [error, setError] = useState(null);
  const done = useRef(false);

  if (!permission) return <View style={s.screen} />;
  if (!permission.granted) {
    return (
      <View style={s.ask}>
        <Text style={s.text}>BigBro a besoin de la caméra pour lire le QR code du PC.</Text>
        <Pressable onPress={requestPermission} style={s.button}><Text style={s.buttonText}>Autoriser</Text></Pressable>
        <Pressable onPress={onCancel} style={s.link}><Text style={s.linkText}>Annuler</Text></Pressable>
      </View>
    );
  }
  return (
    <View style={s.scanner}>
      <CameraView style={StyleSheet.absoluteFill} barcodeScannerSettings={{ barcodeTypes: ['qr'] }}
        onBarcodeScanned={({ data }) => {
          if (done.current) return;
          try {
            const p = parsePairing(data);
            done.current = true;
            onPaired(p);
          } catch (e) {
            setError(e.message);
          }
        }} />
      <View style={s.scanBar}>
        <Text style={s.scanText}>{error ?? 'Vise le QR code affiché sur le PC'}</Text>
        <Pressable onPress={onCancel} style={s.link}><Text style={[s.linkText, s.scanText]}>Annuler</Text></Pressable>
      </View>
    </View>
  );
}

const s = StyleSheet.create({
  flex: { flex: 1 },
  screen: { flex: 1, paddingTop: TOP, backgroundColor: C.bg },
  ask: { flex: 1, backgroundColor: C.bg, justifyContent: 'center', padding: 24, gap: 12 },
  content: { paddingTop: 16, paddingHorizontal: 20, paddingBottom: 40 },
  title: { color: C.text, fontSize: 30, fontWeight: '700', letterSpacing: -0.6 },
  recorder: { alignItems: 'center', paddingVertical: 36, gap: 28 },
  clock: { color: C.text, fontSize: 64, fontWeight: '300', letterSpacing: -2, fontVariant: ['tabular-nums'] },
  clockOff: { color: C.line3 },
  ring: { width: 92, height: 92, borderRadius: 46, borderWidth: 4, borderColor: C.text, alignItems: 'center', justifyContent: 'center' },
  start: { width: 74, height: 74, borderRadius: 37, backgroundColor: '#e5484d' },
  stop: { width: 34, height: 34, borderRadius: 7, backgroundColor: '#e5484d' },
  pressed: { opacity: 0.6 },
  hint: { color: C.dim, fontSize: 15, lineHeight: 21, textAlign: 'center', maxWidth: 280 },
  notice: { color: C.amber, fontSize: 14, lineHeight: 20 },
  section: { color: C.text, fontSize: 19, fontWeight: '600', marginTop: 28, marginBottom: 8 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 10 },
  rowText: { color: C.soft, fontSize: 16, fontVariant: ['tabular-nums'] },
  muted: { color: C.dim, fontSize: 15, lineHeight: 21 },
  ok: { color: C.green, fontSize: 15 },
  text: { color: C.text, fontSize: 17, lineHeight: 25 },
  head: { flexDirection: 'row', alignItems: 'center' },
  center: { alignSelf: 'center' },
  button: { backgroundColor: C.accent, paddingVertical: 15, borderRadius: 12, alignItems: 'center' },
  buttonText: { color: '#fff', fontSize: 17, fontWeight: '600' },
  link: { paddingVertical: 14 },
  linkText: { color: C.link, fontSize: 16, fontWeight: '500' },
  tabs: { flexDirection: 'row', paddingTop: 8, paddingBottom: BOTTOM, paddingHorizontal: 6, backgroundColor: '#141517', borderTopWidth: StyleSheet.hairlineWidth, borderColor: C.line2 },
  tab: { flex: 1, height: 48, alignItems: 'center', justifyContent: 'center' },
  tabText: { color: C.dim, fontSize: 13, fontWeight: '500' },
  tabOn: { color: C.text, fontWeight: '700' },
  mic: { width: 60, height: 44, borderRadius: 22, backgroundColor: C.line2, alignItems: 'center', justifyContent: 'center' },
  micOn: { backgroundColor: '#c9363b' },
  micDot: { width: 18, height: 18, borderRadius: 9, backgroundColor: '#e5484d' },
  micTime: { color: '#fff', fontSize: 13, fontWeight: '700', fontVariant: ['tabular-nums'] },
  scanner: { flex: 1, backgroundColor: '#000' },
  scanBar: { position: 'absolute', left: 0, right: 0, bottom: 0, padding: 24, paddingBottom: 40, backgroundColor: 'rgba(0,0,0,0.6)' },
  scanText: { color: '#fff', fontSize: 16, textAlign: 'center' },
});
