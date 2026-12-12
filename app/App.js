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
  PART_S, basicAuth, msUntilPartEnd, parsePairing, partName, recordingPrefix, sendAll, uploadUrl,
} from './logic';

// Speech for Whisper: mono, 16 kHz (what the transcriber decodes to anyway), AAC in .m4a.
const OPTIONS = {
  extension: '.m4a', sampleRate: 16000, numberOfChannels: 1, bitRate: 32000,
  android: { outputFormat: 'mpeg4', audioEncoder: 'aac' },
  ios: { outputFormat: IOSOutputFormat.MPEG4AAC, audioQuality: AudioQuality.MEDIUM },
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
  const [recording, setRecording] = useState(null); // { prefix, startMs, part }
  const [waiting, setWaiting] = useState([]);
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState([]);
  const [errors, setErrors] = useState({});
  const [notice, setNotice] = useState(null);
  const [now, setNow] = useState(Date.now());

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
      if (!v) return;
      pairingRef.current = JSON.parse(v);
      setPairing(pairingRef.current);
      upload();
    });
    const retry = setInterval(upload, RETRY_MS);
    const watcher = setInterval(watch, WATCH_MS);
    const tick = setInterval(() => setNow(Date.now()), 1000);
    const sub = AppState.addEventListener('change', (s) => { if (s === 'active') { refresh(); upload(); } });
    // Pairing link opened from the phone camera (QR code of pair.mjs).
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

  return (
    <View style={s.screen}>
      <StatusBar style="dark" />
      <Text style={s.title}>BigBro</Text>

      {!pairing && (
        <View style={s.card}>
          <Text style={s.text}>Pour envoyer les enregistrements à ton PC, scanne le QR code affiché par :</Text>
          <Text style={s.code}>node app/pair.mjs</Text>
        </View>
      )}

      <Pressable onPress={onRecordPress} style={[s.button, recording && s.buttonOn]}
        accessibilityRole="button" accessibilityLabel={recording ? "Arrêter l'enregistrement" : 'Enregistrer'}>
        <Text style={s.buttonText}>{recording ? 'Arrêter' : 'Enregistrer'}</Text>
      </Pressable>
      {recording && (
        <Text style={s.live}>● Enregistre · partie {recording.part} · {mmss(now - recording.startMs - (recording.part - 1) * PART_S * 1000)}</Text>
      )}
      {!recording && <Text style={s.hint}>Une partie toutes les 15 min, envoyée dès qu'elle est finie.</Text>}
      {notice && <Text style={s.notice}>{notice}</Text>}

      <ScrollView style={s.list}>
        <Text style={s.section}>À envoyer {sending ? '· envoi en cours…' : ''}</Text>
        {waiting.length === 0 && <Text style={s.muted}>Rien en attente.</Text>}
        {waiting.map((n) => (
          <Text key={n} style={s.row}>{n}{errors[n] ? `\n   ${errors[n]}` : ''}</Text>
        ))}
        <Text style={s.section}>Reçu par le PC</Text>
        {sent.length === 0 && <Text style={s.muted}>Rien depuis l'ouverture de l'appli.</Text>}
        {sent.map((n) => <Text key={n} style={s.row}>✓ {n}</Text>)}
      </ScrollView>

      <Pressable onPress={() => setScanning(true)} style={s.link} accessibilityRole="button">
        <Text style={s.linkText}>{pairing ? 'Rescanner le QR du PC' : 'Scanner le QR du PC'}</Text>
      </Pressable>
    </View>
  );
}

function Scanner({ onPaired, onCancel }) {
  const [permission, requestPermission] = useCameraPermissions();
  const [error, setError] = useState(null);
  const done = useRef(false);

  if (!permission) return <View style={s.screen} />;
  if (!permission.granted) {
    return (
      <View style={s.screen}>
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
  screen: { flex: 1, paddingTop: 64, paddingHorizontal: 20, paddingBottom: 24, backgroundColor: '#fff' },
  title: { fontSize: 28, fontWeight: '700', marginBottom: 16 },
  card: { padding: 14, borderRadius: 10, backgroundColor: '#f2f4f7', marginBottom: 16 },
  text: { fontSize: 16, lineHeight: 22, marginBottom: 12 },
  code: { fontFamily: 'Courier', fontSize: 15 },
  button: { backgroundColor: '#1f6feb', paddingVertical: 22, borderRadius: 14, alignItems: 'center' },
  buttonOn: { backgroundColor: '#c62828' },
  buttonText: { color: '#fff', fontSize: 22, fontWeight: '700' },
  live: { color: '#c62828', fontSize: 16, marginTop: 10, textAlign: 'center' },
  hint: { color: '#555', marginTop: 10, textAlign: 'center' },
  notice: { color: '#b45309', marginTop: 8 },
  list: { flex: 1, marginTop: 20 },
  section: { fontSize: 15, fontWeight: '700', marginTop: 12, marginBottom: 6 },
  row: { fontSize: 14, paddingVertical: 4 },
  muted: { color: '#777' },
  link: { paddingVertical: 14, alignItems: 'center' },
  linkText: { color: '#1f6feb', fontSize: 16 },
  scanner: { flex: 1, backgroundColor: '#000' },
  scanBar: { position: 'absolute', left: 0, right: 0, bottom: 0, padding: 24, backgroundColor: 'rgba(0,0,0,0.6)' },
  scanText: { color: '#fff', fontSize: 16, textAlign: 'center' },
});
