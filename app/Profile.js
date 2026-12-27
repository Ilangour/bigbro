// "Profil": the account this phone sends to, its PC, its AI, and what becomes of the audio. The choices are
// kept on the PC (settings.json in the upload folder, applied by transcriber.py), which lists the audio it
// still has in audios.json.
import { useEffect, useRef, useState } from 'react';
import { Alert, BackHandler, FlatList, Pressable, StyleSheet, Switch, Text, View } from 'react-native';
import { StatusBar } from 'expo-status-bar';
import {
  NO_CHOICE, accountId, accountName, allAudios, audioFate, basicAuth, dayLabel, deletedOn, givesTime, keepAll, keepAudio,
  leavingWithTheRest, nextAudios, olderAudios, spoken,
} from './logic';
import { checkPc } from './Guide';
import { AI_STATE } from './Ai';
import { Button, C, T, TOP } from './theme';

async function pc(pairing, file, body) {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), 15000);
  try {
    const r = await fetch(`${pairing.url}${file}`, {
      signal: abort.signal, ...(body && { method: 'PUT', body: JSON.stringify(body) }),
      headers: { Authorization: basicAuth(pairing.user, pairing.password), 'Cache-Control': 'no-cache' },
    });
    if (r.status === 404 && !body) return null;
    if (!r.ok) throw new Error(String(r.status));
    return body ? true : await r.json();
  } finally {
    clearTimeout(timer);
  }
}

const readSettings = async (pairing) => {
  const read = { ...NO_CHOICE, ...(await pc(pairing, 'settings.json')) };
  return { ...read, keep: Array.isArray(read.keep) ? read.keep : [] };
};

// Another account starts from nothing: its choices are never mixed with those of the one before.
export default function Profile(props) {
  return <Account key={props.pairing ? accountId(props.pairing) : ''} {...props} />;
}

function Account({ pairing, ai, onClose, onPair, onAi }) {
  const [state, setState] = useState(null); // of the PC: { ok | error, text }
  const [audios, setAudios] = useState(null);
  const [settings, setSettings] = useState(null); // null: not read yet, so nothing can be changed
  const [error, setError] = useState(null);
  const saving = useRef(Promise.resolve());
  const known = useRef(null); // the settings the PC has
  const waiting = useRef([]); // changes shown but not sent yet

  const check = () => { setState({ text: 'Vérification…' }); checkPc(pairing).then(setState); };
  const show = () => setSettings(known.current && waiting.current.reduce((now, change) => change(now), known.current));
  const load = async () => {
    try {
      const [list, chosen] = await Promise.all([pc(pairing, 'audios.json'), readSettings(pairing)]);
      setAudios(list?.audios.reverse() ?? null);
      known.current = chosen;
      show();
      setError(list ? null : 'Le PC doit être mis à jour pour gérer les audios.');
    } catch (e) {
      setError(/^40[13]$/.test(e.message) ? 'Audios indisponibles tant que le code est refusé.' : 'Audios indisponibles : le PC ne répond pas.');
    }
  };
  useEffect(() => { if (pairing) { check(); load(); } }, [pairing]);
  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => { onClose(); return true; });
    return () => sub.remove();
  }, [onClose]);

  // Shown at once, sent one after the other, each on top of what the PC has then: another phone may have ticked
  // something since. If the PC did not get one, shows again what was there before.
  const save = (change) => {
    waiting.current = [...waiting.current, change];
    show();
    saving.current = saving.current.then(async () => {
      if (!waiting.current.includes(change)) return; // the one before failed
      try {
        const next = change(await readSettings(pairing));
        await pc(pairing, 'settings.json', next);
        known.current = next;
        waiting.current = waiting.current.filter((c) => c !== change);
        show();
      } catch {
        waiting.current = [];
        show();
        Alert.alert('Non enregistré', 'Le PC n’a pas reçu ton choix. Réessaie quand il est joignable.');
        await load();
      }
    });
  };
  const deleting = settings?.audio === 'delete';
  const older = deleting && audios ? olderAudios(audios, settings).length : 0;
  const patient = givesTime(audios ?? []);
  const canStay = deleting && patient && leavingWithTheRest(audios, settings).length > 0;
  // Android shows neither red nor more than three buttons: the words alone must be enough.
  const onDelete = (on) => {
    if (!on) { save(keepAll); return; }
    Alert.alert('Supprimer les prochains audios ?',
      `Chaque nouvel audio sera supprimé du PC 24 h après sa transcription, sauf ceux que tu coches. Le texte reste.${audios.length ? '\n\nLes audios déjà là sont gardés.' : ''}`,
      [{ text: 'Annuler', style: 'cancel' }, { text: 'Oui, supprimer les prochains', onPress: () => save(nextAudios(audios)) }]);
  };
  const one = older === 1;
  const onOlder = () => Alert.alert(one ? 'Supprimer aussi l’audio déjà là ?' : `Supprimer aussi les ${older} audios déjà là ?`,
    `${patient
      ? `${one ? 'Il sera supprimé' : 'Ils seront supprimés'} dans 24 h. D’ici là, tu peux changer d’avis ici.`
      : `${one ? 'Il est supprimé' : 'Ils sont supprimés'} tout de suite. On ne peut pas revenir en arrière.`} Le texte reste.`,
    [{ text: 'Annuler', style: 'cancel' }, { text: one ? 'Oui, le supprimer' : 'Oui, les supprimer', style: 'destructive', onPress: () => save(allAudios()) }]);

  return (
    <View style={s.screen}>
      <StatusBar style="light" />
      <FlatList data={settings && audios ? audios : []} keyExtractor={(a) => a.name} contentContainerStyle={s.content}
        ListHeaderComponent={
          <View style={s.above}>
            <Button back label="Retour" onPress={onClose} />
            <Text style={s.title} accessibilityRole="header">Profil</Text>
            <Text style={s.text}>{pairing ? accountName(pairing) : 'Pas encore relié. Tes enregistrements restent sur ce téléphone.'}</Text>
            {pairing && (
              <Pressable onPress={check} style={({ pressed }) => [s.state, pressed && s.pressed]} accessibilityRole="button" accessibilityHint="Vérifie à nouveau">
                <Text style={state?.ok ? s.ok : state?.error ? s.warn : s.muted}>{state?.text ?? ' '}</Text>
              </Pressable>
            )}
            <Button quiet opens label={pairing ? 'Changer de compte' : 'Relier un PC'} onPress={onPair} />

            {pairing && (
              <>
                <Text style={s.heading}>Mon IA</Text>
                <Text style={ai === 'refused' ? s.warn : s.muted}>{AI_STATE[ai] ?? 'Elle remplit ton tableau de bord.'}</Text>
                <Button quiet opens label={ai === 'missing' ? 'Brancher mon IA' : 'Changer d’IA'} onPress={onAi} />

                <Text style={s.heading}>Mes audios</Text>
                {error && <Text style={s.warn}>{error}</Text>}
                {settings && audios && (
                  <>
                    <View style={s.row}>
                      <Text style={[s.text, s.flex]}>Supprimer après transcription</Text>
                      <Switch value={deleting} onValueChange={onDelete} trackColor={{ true: C.green, false: C.box }} thumbColor={C.text} accessibilityLabel="Supprimer les audios après transcription" />
                    </View>
                    <Text style={s.muted}>{deleting
                      ? `Chaque ${settings.since ? 'nouvel ' : ''}audio est supprimé du PC 24 h après sa transcription. Coche ceux que tu veux garder. Le texte reste.`
                      : 'Tous tes audios sont gardés sur le PC.'}</Text>
                    {older > 0 && <Button quiet label={one ? 'Supprimer aussi l’audio déjà là' : `Supprimer aussi les ${older} audios déjà là`} onPress={onOlder} />}
                    {canStay && <Button quiet label="Garder les audios déjà là" onPress={() => save(nextAudios(audios))} />}
                    {!audios.length && <Text style={[s.muted, s.gap]}>Aucun audio sur le PC.</Text>}
                  </>
                )}
              </>
            )}
          </View>
        }
        renderItem={({ item: a }) => {
          const kept = settings.keep.includes(a.name);
          const choice = deleting && (kept || deletedOn(a, settings) !== null);
          return (
            <Pressable onPress={() => save(keepAudio(a.name, !kept))} disabled={!choice} style={({ pressed }) => [s.row, pressed && s.pressed]}
              accessibilityRole="checkbox" accessibilityState={{ checked: kept, disabled: !choice }}>
              <View style={s.flex}>
                <Text style={s.text}>{a.start ? `${dayLabel(a.start.slice(0, 10))}, ${a.start.slice(11, 16)}` : a.name}</Text>
                <Text style={s.muted}>{[a.seconds && spoken(a.seconds), audioFate(a, settings)].filter(Boolean).join(', ')}</Text>
              </View>
              {choice && <View style={[s.box, kept && s.boxOn]}>{kept && <Text style={s.check}>✓</Text>}</View>}
            </Pressable>
          );
        }} />
    </View>
  );
}

const s = StyleSheet.create({
  screen: { flex: 1, paddingTop: TOP, backgroundColor: C.bg },
  flex: { flex: 1 },
  content: { paddingTop: 4, paddingHorizontal: 20, paddingBottom: 60 },
  title: { ...T.title, color: C.text, marginBottom: 8 },
  heading: { ...T.head, color: C.text, marginTop: 24, marginBottom: 4 },
  text: { ...T.body, color: C.text },
  muted: { ...T.small, color: C.dim },
  gap: { marginTop: 12 },
  above: { paddingBottom: 8 },
  ok: { ...T.small, color: C.green },
  warn: { ...T.small, color: C.amber },
  state: { minHeight: 44, justifyContent: 'center', paddingHorizontal: 8, marginHorizontal: -8, borderRadius: 8 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, minHeight: 56, paddingVertical: 8, paddingHorizontal: 8, marginHorizontal: -8, borderRadius: 8 },
  pressed: { backgroundColor: C.raised },
  box: { width: 24, height: 24, borderRadius: 7, borderWidth: 2, borderColor: C.box, alignItems: 'center', justifyContent: 'center' },
  boxOn: { backgroundColor: C.text, borderColor: C.text },
  check: { ...T.small, color: C.bg, fontWeight: '700' },
});
