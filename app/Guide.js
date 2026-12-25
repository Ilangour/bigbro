// First launch: where to transcribe, then the three steps to connect that PC. The installation itself
// is done by an AI on the PC (INSTALL-AI.md); the app only says what it cannot do for the person.
import { useEffect, useState } from 'react';
import { BackHandler, Linking, Platform, Pressable, ScrollView, Share, StyleSheet, Text, View } from 'react-native';
import { StatusBar } from 'expo-status-bar';
import { accountName, basicAuth, pcState } from './logic';
import { C, TOP } from './theme';

const REPO = 'https://github.com/Ilangour/bigbro';
const MESSAGE = `Installe BigBro sur cet ordinateur en suivant ce guide : ${REPO}/blob/main/INSTALL-AI.md`;
const TAILSCALE = Platform.OS === 'ios'
  ? 'https://apps.apple.com/app/tailscale/id1470499037'
  : 'https://play.google.com/store/apps/details?id=com.tailscale.ipn';

export async function checkPc({ url, user, password }) {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), 10000);
  try {
    const r = await fetch(url, { headers: { Authorization: basicAuth(user, password) }, signal: abort.signal });
    return pcState(r.status);
  } catch {
    return pcState(null);
  } finally {
    clearTimeout(timer);
  }
}

const Button = ({ label, onPress, quiet }) => (
  <Pressable onPress={onPress} style={({ pressed }) => [quiet ? s.quiet : s.button, pressed && s.pressed]} accessibilityRole="button">
    <Text style={quiet ? s.link : s.buttonText}>{label}</Text>
  </Pressable>
);

const Step = ({ n, title, children }) => (
  <View style={s.step}>
    <Text style={s.number}>{n}</Text>
    <View style={s.flex}><Text style={s.stepTitle}>{title}</Text>{children}</View>
  </View>
);

export default function Guide({ pairing, onScan, onClose }) {
  const [where, setWhere] = useState(null); // 'mine' | 'other'
  const [known] = useState(pairing); // what was paired when the guide opened
  const [state, setState] = useState(null);
  const paired = pairing !== known;

  const check = () => { setState({ text: 'Je vérifie la connexion avec le PC…' }); checkPc(pairing).then(setState); };
  useEffect(() => { if (paired) check(); }, [pairing]);
  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => { if (where && !paired) setWhere(null); else onClose(); return true; });
    return () => sub.remove();
  }, [where, paired]);

  return (
    <View style={s.screen}>
      <StatusBar style="light" />
      <ScrollView contentContainerStyle={s.content}>
        {paired ? (
          <>
            <Text style={s.title}>{state?.ok ? 'C’est relié' : 'Dernière vérification'}</Text>
            <Text style={[s.text, state?.ok && s.ok, state?.error && s.bad]}>{state?.text}</Text>
            <Text style={s.text}>Compte : {accountName(pairing)}</Text>
            {state?.ok && <Text style={s.text}>Appuie sur le bouton rouge et parle une minute : ton texte arrive sur le PC quelques minutes après.</Text>}
            {state?.error && <Button label="Vérifier à nouveau" onPress={check} />}
            {state?.error && <Button quiet label="Ouvrir Tailscale" onPress={() => Linking.openURL(TAILSCALE)} />}
            {state?.error && <Button quiet label="Scanner à nouveau" onPress={onScan} />}
            <Button quiet={!state?.ok} label={state?.ok ? 'Commencer' : 'Continuer quand même'} onPress={onClose} />
          </>
        ) : !where ? (
          <>
            <Text style={s.title}>Où transcrire tes journées ?</Text>
            <Text style={s.text}>Le téléphone enregistre. Un ordinateur transforme l’audio en texte.</Text>
            <Pressable onPress={() => setWhere('mine')} style={({ pressed }) => [s.choice, pressed && s.pressed]} accessibilityRole="button">
              <Text style={s.choiceTitle}>Sur mon ordinateur</Text>
              <Text style={s.muted}>Ton audio reste chez toi. Il faut un ordinateur récent, avec 16 Go de mémoire.</Text>
            </Pressable>
            <Pressable onPress={() => setWhere('other')} style={({ pressed }) => [s.choice, pressed && s.pressed]} accessibilityRole="button">
              <Text style={s.choiceTitle}>Sur l’ordinateur de quelqu’un</Text>
              <Text style={s.muted}>Tu as reçu une invitation. Rien à installer sur ton ordinateur, mais cette personne peut techniquement lire et écouter tes enregistrements.</Text>
            </Pressable>
            <Button quiet label={known ? 'Annuler' : 'Plus tard'} onPress={onClose} />
          </>
        ) : (
          <>
            <Button quiet label="‹ Retour" onPress={() => setWhere(null)} />
            <Text style={s.title}>{where === 'mine' ? 'Ton ordinateur' : 'Ton invitation'}</Text>
            {where === 'mine' ? (
              <Step n="1" title="Laisse une IA l’installer">
                <Text style={s.muted}>Envoie ce message sur ton ordinateur, puis colle-le dans Claude Code ou une autre IA qui peut lancer des commandes. Elle installe tout et te guide.</Text>
                <Text style={s.message} selectable>{MESSAGE}</Text>
                <Button label="Envoyer le message" onPress={() => Share.share({ message: MESSAGE })} />
                <Button quiet label="Je préfère l’installer moi-même" onPress={() => Linking.openURL(`${REPO}#install`)} />
              </Step>
            ) : (
              <Step n="1" title="Accepte le partage">
                <Text style={s.muted}>Ouvre le lien Tailscale que la personne t’a envoyé et crée ton compte. Il te donne accès à son ordinateur, et à rien d’autre.</Text>
              </Step>
            )}
            <Step n="2" title="Active Tailscale sur ce téléphone">
              <Text style={s.muted}>C’est le lien privé et chiffré avec l’ordinateur. Connecte-toi avec {where === 'mine' ? 'le même compte que sur l’ordinateur' : 'le compte qui a accepté le partage'}.</Text>
              <Button label="Installer ou ouvrir Tailscale" onPress={() => Linking.openURL(TAILSCALE)} />
            </Step>
            <Step n="3" title="Scanne le QR code">
              <Text style={s.muted}>{where === 'mine' ? 'Il s’affiche sur l’ordinateur à la fin de l’installation.' : 'La personne te l’a envoyé ou te le montre.'} BigBro vérifie ensuite la connexion tout seul.</Text>
              <Button label="Scanner" onPress={onScan} />
            </Step>
          </>
        )}
      </ScrollView>
    </View>
  );
}

const s = StyleSheet.create({
  screen: { flex: 1, paddingTop: TOP, backgroundColor: C.bg },
  flex: { flex: 1 },
  content: { paddingTop: 24, paddingHorizontal: 20, paddingBottom: 48 },
  title: { color: C.text, fontSize: 30, lineHeight: 36, fontWeight: '700', letterSpacing: -0.6, marginBottom: 12 },
  text: { color: C.soft, fontSize: 17, lineHeight: 25, marginBottom: 16 },
  muted: { color: C.dim, fontSize: 15, lineHeight: 22 },
  ok: { color: C.green },
  bad: { color: C.amber },
  choice: { backgroundColor: C.raised, borderRadius: 14, padding: 18, gap: 6, marginTop: 12 },
  choiceTitle: { color: C.text, fontSize: 18, fontWeight: '600' },
  step: { flexDirection: 'row', gap: 16, marginTop: 24 },
  number: { color: C.dim, fontSize: 20, lineHeight: 26, fontWeight: '600', width: 16 },
  stepTitle: { color: C.text, fontSize: 19, lineHeight: 26, fontWeight: '600', marginBottom: 4 },
  message: { color: C.soft, fontSize: 15, lineHeight: 22, backgroundColor: C.raised, borderRadius: 10, padding: 14, marginTop: 12 },
  button: { backgroundColor: C.accent, borderRadius: 12, paddingVertical: 14, alignItems: 'center', marginTop: 14 },
  buttonText: { color: '#fff', fontSize: 17, fontWeight: '600' },
  quiet: { paddingVertical: 14, alignSelf: 'flex-start' },
  link: { color: C.link, fontSize: 16, fontWeight: '500' },
  pressed: { opacity: 0.6 },
});
