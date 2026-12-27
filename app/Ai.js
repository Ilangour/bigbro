// "Mon IA": the person connects their own AI, which fills their dashboard. The key goes straight to the PC
// (which moves it to its secrets folder); the phone does not keep it.
import { useEffect, useState } from 'react';
import { BackHandler, Linking, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { StatusBar } from 'expo-status-bar';
import { accountName, basicAuth, looksLikeKey } from './logic';
import { Button, C, SELECTION, T, TOP } from './theme';

export const AI_STATE = {
  missing: 'Aucune IA branchée : ton tableau de bord attend.',
  refused: 'Ton IA refuse : clé invalide ou plus de crédit.',
  ok: 'Ton IA est branchée.',
};

// `filled`: the PC keeps a board, so the dashboard is installed there.
export default function Ai({ pairing, state, filled, onClose, onSent }) {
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
      setNote({ text: 'Le PC n’a pas reçu la clé. Vérifie qu’il est allumé et que Tailscale est actif sur ce téléphone, puis réessaie.' });
    } finally {
      clearTimeout(timer);
      setBusy(false);
    }
  };

  return (
    <View style={s.screen}>
      <StatusBar style="light" />
      <ScrollView contentContainerStyle={s.content} keyboardShouldPersistTaps="handled" automaticallyAdjustKeyboardInsets>
        <Button back label="Retour" onPress={onClose} />
        <Text style={s.title} accessibilityRole="header">Mon IA</Text>
        <Text style={s.text}>Claude lit tes textes et remplit tes projets, tes tâches et tes discussions. Il le fait avec ton compte, pas celui d’un autre.</Text>
        <Text style={s.muted}>Compte : {accountName(pairing)}</Text>
        {AI_STATE[state] && <Text style={[s.text, state === 'ok' ? s.ok : s.warn]}>{AI_STATE[state]}</Text>}

        <Text style={s.heading}>Avec une clé API</Text>
        <Text style={s.muted}>Crée un compte sur le site d’Anthropic, ajoute du crédit, puis crée une clé. Mets une limite de dépense : une grosse journée peut coûter plusieurs dollars.</Text>
        <Button quiet opens label="Ouvrir le site d’Anthropic" onPress={() => Linking.openURL('https://platform.claude.com/settings/keys')} />
        <TextInput value={key} onChangeText={setKey} placeholder="Colle ta clé ici (sk-ant-…)" placeholderTextColor={C.dim} style={s.input}
          cursorColor={C.text} selectionHandleColor={C.text} selectionColor={SELECTION}
          secureTextEntry autoCapitalize="none" autoCorrect={false} autoComplete="off" accessibilityLabel="Clé API" />
        {key.length > 0 && !looksLikeKey(key) && <Text style={s.warn}>Une clé Anthropic commence par sk-ant-.</Text>}
        <Button style={s.gap} label={busy ? 'Envoi…' : 'Brancher'} off={busy || !looksLikeKey(key)} onPress={() => send(key.trim(), `Clé reçue par le PC. Ton tableau se remplit ${filled ? 'dans les minutes qui suivent' : 'si le tableau de bord y est installé'}.`)} />
        {note && <Text style={[s.text, s.gap, note.ok ? s.ok : s.warn]}>{note.text}</Text>}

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
  content: { paddingTop: 4, paddingHorizontal: 20, paddingBottom: 60 },
  title: { ...T.title, color: C.text, marginBottom: 8 },
  heading: { ...T.head, color: C.text, marginTop: 24, marginBottom: 4 },
  text: { ...T.body, color: C.soft, marginBottom: 8 },
  muted: { ...T.small, color: C.dim },
  ok: { color: C.green },
  warn: { ...T.small, color: C.amber, marginTop: 4 },
  input: { ...T.body, lineHeight: undefined, minHeight: 48, borderRadius: 12, borderWidth: 1, borderColor: C.box, backgroundColor: C.raised, color: C.text, paddingHorizontal: 15 },
  gap: { marginTop: 12 },
});
