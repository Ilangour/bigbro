import { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, AppState, Linking, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { StatusBar } from 'expo-status-bar';
import {
  AudioQuality, IOSOutputFormat, requestRecordingPermissionsAsync, setAudioModeAsync, useAudioRecorder,
} from 'expo-audio';
import { CameraView, useCameraPermissions } from 'expo-camera';
import { Directory, File, Paths } from 'expo-file-system';
import * as SecureStore from 'expo-secure-store';
import {
  basicAuth, msUntilPartEnd, parsePairing, partName, recordingPrefix, sendAll, uploadUrl,
} from './logic';
import Dashboard, { useDashboard } from './Dashboard';
import Guide, { checkPc } from './Guide';
import Ai, { AI_STATE } from './Ai';
import { BOTTOM, C, TOP } from './theme';

// Speech for Whisper: mono, 16 kHz (what the transcriber decodes to anyway), AAC in .m4a.
const OPTIONS = {
  extension: '.m4a', sampleRate: 16000, numberOfChannels: 1, bitRate: 32000,
  android: { outputFormat: 'mpeg4', audioEncoder: 'aac' },
  ios: { outputFormat: IOSOutputFormat.MPEG4AAC, audioQuality: AudioQuality.HIGH },
  web: { mimeType: 'audio/webm', bitsPerSecond: 32000 },
};
// Finished parts wait here until the PC confirms it has them; a file here = not sent yet.
const QUEUE = new Directory(Paths.document, 'queue');
const RETRY_MS = 2 * 60 * 1000;
const WATCH_MS = 5000;

const queued = () => (QUEUE.exists ? QUEUE.list() : [])
  .filter((f) => f instanceof File && f.name.endsWith('.m4a')).map((f) => f.name).sort();

const mmss = (ms) => `${Math.floor(ms / 60000)}:${String(Math.floor(ms / 1000) % 60).padStart(2, '0')}`;

export default function App() {
  // The listener is wired once by the hook: it forwards to the current handler.
  const onStatus = useRef(null);
  const recorder = useAudioRecorder(OPTIONS, (st) => onStatus.current?.(st));
  const [pairing, setPairing] = useState(null);
  const [scanning, setScanning] = useState(false);
  const [ai, setAi] = useState(false); // "Mon IA" is open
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
  const partStartedMs = useRef(0);
  const endExpected = useRef(false); // the recorder stops itself at the end of each part
  const chain = useRef(Promise.resolve()); // recorder operations, one at a time

  const serial = (fn) => (chain.current = chain.current.then(fn, fn));
  const refresh = () => { setWaiting(queued()); setRecording(rec.current && { ...rec.current }); };

  const upload = useCallback(async () => {
    const p = pairingRef.current;
    if (uploading.current || !p || authRefused.current) return;
    const names = queued();
    if (!names.length) return;
    uploading.current = true;
    setSending(true);
    try {
      const auth = basicAuth(p.user, p.password);
      const r = await sendAll(names, async (name) => (await new File(QUEUE, name).upload(uploadUrl(p.url, name), {
        httpMethod: 'PUT', headers: { Authorization: auth }, mimeType: 'audio/mp4',
        // iOS delays 'background' transfers started while the screen is locked (Wi-Fi, charger…). While
        // recording, the app is awake: send now. After Stop, let the system finish without the app.
        sessionType: rec.current ? 'foreground' : 'background',
      })).status);
      r.sent.forEach((name) => new File(QUEUE, name).delete());
      setSent((s) => [...r.sent.reverse(), ...s].slice(0, 30));
      setErrors(r.failed);
      authRefused.current = r.stopped;
    } finally {
      uploading.current = false;
      setSending(false);
      refresh();
    }
  }, []);

  // Puts the finished part in the queue.
  const savePart = async (uri) => {
    const r = rec.current;
    const f = uri && new File(uri);
    if (r && f?.exists && f.size > 0) await f.move(new File(QUEUE, partName(r.prefix, r.part)));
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
    rec.current = { prefix: recordingPrefix(start), startMs: start.getTime(), part: 1 };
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

  const onRecordPress = () => serial(async () => {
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
    if (!QUEUE.exists) QUEUE.create();
    refresh();
    SecureStore.getItemAsync('pairing').then((v) => {
      if (!v) { setGuide(true); return; }
      pairingRef.current = JSON.parse(v);
      setPairing(pairingRef.current);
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
    Linking.getInitialURL().then(onLink);
    const linkSub = Linking.addEventListener('url', ({ url }) => onLink(url));
    return () => { clearInterval(retry); clearInterval(watcher); clearInterval(tick); sub.remove(); linkSub.remove(); };
  }, []);

  const onPaired = async (p) => {
    await SecureStore.setItemAsync('pairing', JSON.stringify(p));
    pairingRef.current = p;
    authRefused.current = false;
    setPairing(p);
    setScanning(false);
    setErrors({});
    upload();
  };

  if (scanning) return <Scanner onPaired={onPaired} onCancel={() => setScanning(false)} />;
  if (guide) return <Guide pairing={pairing} onScan={() => setScanning(true)} onClose={() => setGuide(false)} />;

  if (ai && pairing) return <Ai pairing={pairing} state={store.data?.ai} onClose={() => { setAi(false); store.load(true); }} onSent={() => store.load(true)} />;

  const elapsed = recording && mmss(now - recording.startMs);
  const go = (t) => { setTab(t); setTrail([]); };
  return (
    <View style={s.screen}>
      <StatusBar style="light" />
      {tab === 'record' ? (
        <ScrollView style={s.flex} contentContainerStyle={s.content}>
          <Text style={s.title} accessibilityRole="header">Enregistrer</Text>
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

          <Text style={s.section}>Ton PC</Text>
          <PcState pairing={pairing} />
          <Pressable onPress={() => setGuide(true)} style={s.link} accessibilityRole="button">
            <Text style={s.linkText}>{pairing ? 'Relier un autre PC' : 'Relier un PC'}</Text>
          </Pressable>

          {pairing && (
            <>
              <Text style={s.section}>Mon IA</Text>
              <Text style={store.data?.ai === 'refused' ? s.notice : s.muted}>{AI_STATE[store.data?.ai] ?? 'Elle remplit ton tableau de bord.'}</Text>
              <Pressable onPress={() => setAi(true)} style={s.link} accessibilityRole="button">
                <Text style={s.linkText}>{store.data?.ai === 'ok' ? 'Changer d’IA' : 'Brancher mon IA'}</Text>
              </Pressable>
            </>
          )}
        </ScrollView>
      ) : (
        <Dashboard tab={tab} trail={trail} setTrail={setTrail} store={store} pairing={pairing} onPair={() => setGuide(true)} onAi={() => setAi(true)} />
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

function PcState({ pairing }) {
  const [state, setState] = useState(null);
  const check = () => { setState({ text: 'Vérification…' }); checkPc(pairing).then(setState); };
  useEffect(() => { if (pairing) check(); }, [pairing]);
  if (!pairing) return <Text style={s.muted}>Pas encore relié. Tes enregistrements restent sur ce téléphone.</Text>;
  return (
    <Pressable onPress={check} accessibilityRole="button" accessibilityHint="Vérifie à nouveau">
      <Text style={state?.ok ? s.ok : state?.error ? s.notice : s.muted}>{state?.text ?? 'Relié.'}</Text>
    </Pressable>
  );
}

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
