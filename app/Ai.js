// "Mon IA": the person connects their own AI, which fills their dashboard. The key goes straight to the PC
// (which moves it to its secrets folder); the phone does not keep it.
import { useEffect, useState } from 'react';
import { BackHandler, Linking, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { StatusBar } from 'expo-status-bar';
import { accountName, basicAuth, looksLikeKey } from './logic';
import { C, TOP } from './theme';

const Button = ({ label, onPress, quiet, off }) => (
  <Pressable onPress={onPress} disabled={off} style={({ pressed }) => [quiet ? s.quiet : s.button, (pressed || off) && s.faded]} accessibilityRole="button">
    <Text style={quiet ? s.link : s.buttonText}>{label}</Text>
  </Pressable>
);

export const AI_STATE = {
  missing: 'Aucune IA branchée : ton tableau de bord attend.',
  refused: 'Ton IA refuse : clé invalide ou plus de crédit.',
  ok: 'Ton IA est branchée.',
};

export default function Ai({ pairing, state, onClose, onSent }) {
  const [key, setKey] = useState('');
  const [note, setNote] = useState(null); // { ok, text }
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => { onClose(); return true; });
    return () => sub.remove();
  }, [onClose]);

  const send = async (value, done) => {
    setBusy(true);
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), 15000);
    try {
      const r = await fetch(`${pairing.url}ai-key.txt`, {
        method: 'PUT', body: value, signal: abort.signal,
        headers: { Authorization: basicAuth(pairing.user, pairing.password), 'Content-Type': 'text/plain' },
      });
      if (r.status !== 201 && r.status !== 204) throw new Error();
      setKey('');
      setNote({ ok: true, text: done });
      onSent();
    } catch {
      setNote({ text: 'Le PC n’a pas reçu la clé. Vérifie que Tailscale est actif, puis réessaie.' });
    } finally {
      clearTimeout(timer);
      setBusy(false);
    }
  };

  return (
    <View style={s.screen}>
      <StatusBar style="light" />
      <ScrollView contentContainerStyle={s.content} keyboardShouldPersistTaps="handled" automaticallyAdjustKeyboardInsets>
        <Button quiet label="‹ Retour" onPress={onClose} />
        <Text style={s.title}>Mon IA</Text>
        <Text style={s.text}>Claude lit tes textes et remplit tes projets, tes tâches et tes discussions. Il le fait avec ton compte, pas celui d’un autre.</Text>
        <Text style={s.muted}>Compte : {accountName(pairing)}</Text>
        {AI_STATE[state] && <Text style={[s.text, state === 'ok' ? s.ok : s.warn]}>{AI_STATE[state]}</Text>}

        <Text style={s.heading}>Avec une clé API</Text>
        <Text style={s.muted}>Crée un compte sur le site d’Anthropic, ajoute du crédit, puis crée une clé. Mets une limite de dépense : une grosse journée peut coûter plusieurs dollars.</Text>
        <Button quiet label="Ouvrir le site d’Anthropic" onPress={() => Linking.openURL('https://platform.claude.com/settings/keys')} />
        <TextInput value={key} onChangeText={setKey} placeholder="Colle ta clé ici (sk-ant-…)" placeholderTextColor={C.dim} style={s.input}
          secureTextEntry autoCapitalize="none" autoCorrect={false} autoComplete="off" accessibilityLabel="Clé API" />
        {key.length > 0 && !looksLikeKey(key) && <Text style={s.warn}>Une clé Anthropic commence par sk-ant-.</Text>}
        <Button label={busy ? 'Envoi…' : 'Brancher'} off={busy || !looksLikeKey(key)} onPress={() => send(key.trim(), 'Clé reçue par le PC. Ton tableau se remplit dans les minutes qui suivent.')} />
        {note && <Text style={[s.text, note.ok ? s.ok : s.warn]}>{note.text}</Text>}

        <Text style={s.heading}>Avec ton abonnement Claude</Text>
        <Text style={s.muted}>Il faut te connecter toi-même, une seule fois, sur l’ordinateur qui transcrit. Ne donne jamais ton mot de passe ni ton code de connexion à quelqu’un d’autre.</Text>

        <Text style={s.heading}>Ce qui est envoyé</Text>
        <Text style={s.muted}>Le texte de tes enregistrements part chez Anthropic, jamais l’audio. Ta clé reste sur l’ordinateur qui transcrit : son propriétaire peut techniquement y accéder.</Text>
        {state && state !== 'missing' && <Button quiet label="Débrancher mon IA" onPress={() => send('', 'C’est débranché. Tes textes restent disponibles dans Journées.')} />}
      </ScrollView>
    </View>
  );
}

const s = StyleSheet.create({
  screen: { flex: 1, paddingTop: TOP, backgroundColor: C.bg },
  content: { paddingTop: 8, paddingHorizontal: 20, paddingBottom: 60 },
  title: { color: C.text, fontSize: 30, fontWeight: '700', letterSpacing: -0.6, marginBottom: 12 },
  heading: { color: C.text, fontSize: 19, fontWeight: '600', marginTop: 28, marginBottom: 6 },
  text: { color: C.soft, fontSize: 17, lineHeight: 25, marginBottom: 10 },
  muted: { color: C.dim, fontSize: 15, lineHeight: 22 },
  ok: { color: C.green },
  warn: { color: C.amber, fontSize: 15, lineHeight: 22, marginTop: 6 },
  input: { height: 50, borderRadius: 12, backgroundColor: C.raised, color: C.text, fontSize: 16, paddingHorizontal: 14 },
  button: { backgroundColor: C.accent, borderRadius: 12, paddingVertical: 14, alignItems: 'center', marginTop: 12, marginBottom: 6 },
  buttonText: { color: '#fff', fontSize: 17, fontWeight: '600' },
  quiet: { paddingVertical: 12, alignSelf: 'flex-start' },
  link: { color: C.link, fontSize: 16, fontWeight: '500' },
  faded: { opacity: 0.5 },
});
