// "Profil": the account this phone sends to, its PC, its AI, and what becomes of the audio. The choices are
// kept on the PC (settings.json in the upload folder, applied by transcriber.py), which lists the audio it
// still has in audios.json.
import { useEffect, useRef, useState } from 'react';
import { Alert, BackHandler, FlatList, Pressable, StyleSheet, Switch, Text, View } from 'react-native';
import { StatusBar } from 'expo-status-bar';
import { accountName, basicAuth, dayLabel, deletedOn, spoken } from './logic';
import { checkPc } from './Guide';
import { AI_STATE } from './Ai';
import { C, TOP } from './theme';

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

const Link = ({ label, onPress }) => (
  <Pressable onPress={onPress} style={s.link} accessibilityRole="button"><Text style={s.linkText}>{label}</Text></Pressable>
);

export default function Profile({ pairing, ai, onClose, onPair, onAi }) {
  const [state, setState] = useState(null); // of the PC: { ok | error, text }
  const [audios, setAudios] = useState(null);
  const [settings, setSettings] = useState(null); // null: not read yet, so nothing can be changed
  const [error, setError] = useState(null);
  const saving = useRef(Promise.resolve());

  const check = () => { setState({ text: 'Vérification…' }); checkPc(pairing).then(setState); };
  const load = async () => {
    try {
      const [list, chosen] = await Promise.all([pc(pairing, 'audios.json'), pc(pairing, 'settings.json')]);
      setAudios(list?.audios.reverse() ?? null);
      setSettings({ audio: 'keep', since: null, keep: [], ...chosen });
      setError(list ? null : 'Le PC doit être mis à jour pour gérer les audios.');
    } catch {
      setError('Audios indisponibles : le PC ne répond pas.');
    }
  };
  useEffect(() => { if (pairing) { check(); load(); } }, [pairing]);
  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => { onClose(); return true; });
    return () => sub.remove();
  }, [onClose]);

  // Shown at once, sent one after the other; if the PC did not get it, shows again what the PC has.
  const save = (next) => {
    setSettings(next);
    saving.current = saving.current.then(() => pc(pairing, 'settings.json', next)).catch(() => {
      Alert.alert('Non enregistré', 'Le PC n’a pas reçu ton choix. Réessaie quand il est joignable.');
      return load();
    });
  };
  const deleting = settings?.audio === 'delete';
  const onDelete = (on) => {
    if (!on) { save({ ...settings, audio: 'keep' }); return; }
    const choose = (since) => save({ ...settings, audio: 'delete', since });
    const old = audios?.length ?? 0;
    Alert.alert('Supprimer les audios après transcription ?',
      `Chaque audio est supprimé 24 h après sa transcription, sauf ceux que tu coches. Le texte reste. Un audio supprimé ne peut pas être récupéré.${old ? '\n\nSi tu inclus ceux déjà là, les plus anciens sont supprimés tout de suite.' : ''}`,
      [
        { text: 'Annuler', style: 'cancel' },
        { text: 'Oui, pour les prochains', onPress: () => choose(new Date().toISOString()) },
        ...(old ? [{ text: `Oui, et ceux déjà là (${old})`, style: 'destructive', onPress: () => choose(null) }] : []),
      ]);
  };
  const tick = (name) => save({
    ...settings, keep: settings.keep.includes(name) ? settings.keep.filter((n) => n !== name) : [...settings.keep, name],
  });

  return (
    <View style={s.screen}>
      <StatusBar style="light" />
      <FlatList data={settings && audios ? audios : []} keyExtractor={(a) => a.name} contentContainerStyle={s.content}
        ListHeaderComponent={
          <View>
            <Link label="‹ Retour" onPress={onClose} />
            <Text style={s.title} accessibilityRole="header">Profil</Text>
            <Text style={s.text}>{pairing ? accountName(pairing) : 'Pas encore relié. Tes enregistrements restent sur ce téléphone.'}</Text>
            {pairing && (
              <Pressable onPress={check} accessibilityRole="button" accessibilityHint="Vérifie à nouveau">
                <Text style={state?.ok ? s.ok : state?.error ? s.warn : s.muted}>{state?.text ?? ' '}</Text>
              </Pressable>
            )}
            <Link label={pairing ? 'Changer de compte' : 'Relier un PC'} onPress={onPair} />

            {pairing && (
              <>
                <Text style={s.heading}>Mon IA</Text>
                <Text style={ai === 'refused' ? s.warn : s.muted}>{AI_STATE[ai] ?? 'Elle remplit ton tableau de bord.'}</Text>
                <Link label={ai === 'missing' ? 'Brancher mon IA' : 'Changer d’IA'} onPress={onAi} />

                <Text style={s.heading}>Mes audios</Text>
                {error && <Text style={s.warn}>{error}</Text>}
                {settings && audios && (
                  <>
                    <View style={s.row}>
                      <Text style={[s.text, s.flex]}>Supprimer après transcription</Text>
                      <Switch value={deleting} onValueChange={onDelete} trackColor={{ true: C.accent, false: C.box }} thumbColor="#fff" accessibilityLabel="Supprimer les audios après transcription" />
                    </View>
                    <Text style={s.muted}>{deleting
                      ? 'Chaque audio est supprimé du PC 24 h après sa transcription. Coche ceux que tu veux garder. Le texte reste.'
                      : 'Tous tes audios sont gardés sur le PC.'}</Text>
                    {!audios.length && <Text style={[s.muted, s.gap]}>Aucun audio sur le PC.</Text>}
                  </>
                )}
              </>
            )}
          </View>
        }
        renderItem={({ item: a }) => {
          const kept = settings.keep.includes(a.name);
          const end = deletedOn(a, settings);
          const choice = deleting && (kept || end !== null);
          return (
            <Pressable onPress={() => tick(a.name)} disabled={!choice} style={s.row}
              accessibilityRole="checkbox" accessibilityState={{ checked: kept, disabled: !choice }}>
              <View style={s.flex}>
                <Text style={s.text}>{a.start ? `${dayLabel(a.start.slice(0, 10))}, ${a.start.slice(11, 16)}` : a.name}</Text>
                <Text style={s.muted}>{[a.seconds && spoken(a.seconds), deleting && (kept ? 'gardé' : end ? `supprimé ${end}` : 'gardé, plus ancien que ton choix')].filter(Boolean).join(', ')}</Text>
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
  content: { paddingTop: 8, paddingHorizontal: 20, paddingBottom: 60 },
  title: { color: C.text, fontSize: 30, fontWeight: '700', letterSpacing: -0.6, marginBottom: 12 },
  heading: { color: C.text, fontSize: 19, fontWeight: '600', marginTop: 28, marginBottom: 6 },
  text: { color: C.text, fontSize: 17, lineHeight: 25 },
  muted: { color: C.dim, fontSize: 15, lineHeight: 22 },
  gap: { marginTop: 16 },
  ok: { color: C.green, fontSize: 15, lineHeight: 22 },
  warn: { color: C.amber, fontSize: 15, lineHeight: 22 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 12, minHeight: 56, paddingVertical: 8, borderBottomWidth: StyleSheet.hairlineWidth, borderColor: C.line2 },
  box: { width: 26, height: 26, borderRadius: 7, borderWidth: 2, borderColor: C.dim, alignItems: 'center', justifyContent: 'center' },
  boxOn: { backgroundColor: C.accent, borderColor: C.accent },
  check: { color: '#fff', fontSize: 15, fontWeight: '700' },
  link: { alignSelf: 'flex-start', paddingVertical: 12 },
  linkText: { color: C.link, fontSize: 16, fontWeight: '500' },
});
