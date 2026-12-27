// First launch: where to transcribe, then the three steps to connect that PC. The installation itself
// is done by an AI on the PC (INSTALL-AI.md); the app only says what it cannot do for the person.
import { useEffect, useState } from 'react';
import { BackHandler, Linking, Platform, ScrollView, Share, StyleSheet, Text, View } from 'react-native';
import { StatusBar } from 'expo-status-bar';
import { accountName, basicAuth, pcState } from './logic';
import { Button, C, Press, T, TOP } from './theme';

const REPO = 'https://github.com/Ilangour/bigbro';
const MESSAGE = `Installe BigBro sur cet ordinateur en suivant ce guide : ${REPO}/blob/main/INSTALL-AI.md`;
const TAILSCALE = Platform.OS === 'ios'
  ? 'https://apps.apple.com/app/tailscale/id1470499037'
  : 'https://play.google.com/store/apps/details?id=com.tailscale.ipn';

// status: what the PC answered, null if it did not.
export async function checkPc({ url, user, password }) {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), 10000);
  try {
    const r = await fetch(url, { headers: { Authorization: basicAuth(user, password) }, signal: abort.signal });
    return { ...pcState(r.status), status: r.status };
  } catch {
    return { ...pcState(null), status: null };
  } finally {
    clearTimeout(timer);
  }
}

const Step = ({ n, title, children }) => (
  <View style={s.step}>
    <View style={s.number}><Text style={s.numberText} maxFontSizeMultiplier={1.2}>{n}</Text></View>
    <View style={s.flex}><Text style={s.stepTitle} accessibilityRole="header">{title}</Text>{children}</View>
  </View>
);

// onStart: closed after a pairing, to record. onClose: closed without one.
export default function Guide({ pairing, onScan, onClose, onStart }) {
  const [where, setWhere] = useState(null); // 'mine' | 'other'
  const [known] = useState(pairing); // what was paired when the guide opened
  const [state, setState] = useState(null);
  const paired = pairing !== known;

  const check = () => { setState({ text: 'Je vérifie la connexion avec le PC…' }); checkPc(pairing).then(setState); };
  useEffect(() => { if (paired) check(); }, [pairing]);
  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => { if (paired) onStart(); else if (where) setWhere(null); else onClose(); return true; });
    return () => sub.remove();
  }, [where, paired]);

  return (
    <View style={s.screen}>
      <StatusBar style="light" />
      <ScrollView contentContainerStyle={[s.content, where && !paired && s.withBack]}>
        {paired ? (
          <>
            <Text style={s.title} accessibilityRole="header">{state?.ok ? 'C’est relié' : 'Dernière vérification'}</Text>
            <Text style={[s.text, state?.ok && s.ok, state?.error && s.bad]}>{state?.text}</Text>
            {state?.ok && <Text style={s.text}>Si ton PC vient d’être installé, il finit peut-être de se préparer. Tu peux déjà enregistrer : rien ne se perd.</Text>}
            <Text style={s.text}>Compte : {accountName(pairing)}</Text>
            {state?.ok && <Text style={s.text}>Appuie sur le bouton rouge et parle une minute : ton texte arrive sur le PC quelques minutes après.</Text>}
            {state?.error && <Button label="Vérifier à nouveau" onPress={check} />}
            {state?.error && <Button quiet opens label="Ouvrir Tailscale" onPress={() => Linking.openURL(TAILSCALE)} />}
            {state?.error && <Button quiet opens label="Scanner à nouveau" onPress={onScan} />}
            <Button quiet={!state?.ok} label={state?.ok ? 'Commencer' : 'Continuer quand même'} onPress={onStart} />
          </>
        ) : !where ? (
          <>
            <Text style={s.title} accessibilityRole="header">Où transcrire tes journées ?</Text>
            <Text style={s.text}>Le téléphone enregistre. Un ordinateur transforme l’audio en texte.</Text>
            <Press onPress={() => setWhere('mine')} outer={s.gap} style={s.choice}>
              <Text style={s.choiceTitle}>Sur mon ordinateur ›</Text>
              <Text style={s.muted}>Ton audio reste chez toi. Il faut un ordinateur récent, avec 16 Go de mémoire.</Text>
            </Press>
            <Press onPress={() => setWhere('other')} outer={s.gap} style={s.choice}>
              <Text style={s.choiceTitle}>Sur l’ordinateur de quelqu’un ›</Text>
              <Text style={s.muted}>Tu as reçu une invitation. Rien à installer sur ton ordinateur, mais cette personne peut techniquement lire et écouter tes enregistrements.</Text>
            </Press>
            <Button quiet label={known ? 'Annuler' : 'Plus tard'} onPress={onClose} />
          </>
        ) : (
          <>
            <Button back label="Retour" onPress={() => setWhere(null)} />
            <Text style={s.title} accessibilityRole="header">{where === 'mine' ? 'Ton ordinateur' : 'Ton invitation'}</Text>
            {where === 'mine' ? (
              <Step n="1" title="Laisse une IA l’installer">
                <Text style={s.muted}>Envoie ce message sur ton ordinateur, puis colle-le dans Claude Code ou une autre IA qui peut lancer des commandes. Elle installe tout et te guide.</Text>
                <Text style={s.message} selectable>{MESSAGE}</Text>
                <Button quiet opens label="Envoyer le message" onPress={() => Share.share({ message: MESSAGE })} />
                <Button quiet opens label="Je préfère l’installer moi-même" onPress={() => Linking.openURL(`${REPO}#install`)} />
              </Step>
            ) : (
              <Step n="1" title="Accepte le partage">
                <Text style={s.muted}>Ouvre le lien Tailscale que la personne t’a envoyé et crée ton compte. Il te donne accès à son ordinateur, et à rien d’autre.</Text>
              </Step>
            )}
            <Step n="2" title="Active Tailscale sur ce téléphone">
              <Text style={s.muted}>C’est le lien privé et chiffré avec l’ordinateur. Connecte-toi avec {where === 'mine' ? 'le même compte que sur l’ordinateur' : 'le compte qui a accepté le partage'}.</Text>
              <Button quiet opens label="Installer ou ouvrir Tailscale" onPress={() => Linking.openURL(TAILSCALE)} />
            </Step>
            <Step n="3" title="Scanne le QR code">
              <Text style={s.muted}>{where === 'mine' ? 'Il s’affiche sur l’ordinateur pendant l’installation.' : 'La personne te l’a envoyé ou te le montre.'} BigBro vérifie ensuite la connexion tout seul.</Text>
              <Button style={s.gap} label="Scanner" onPress={onScan} />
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
  content: { paddingTop: 10, paddingHorizontal: 20, paddingBottom: 48 },
  withBack: { paddingTop: 4 },
  title: { ...T.title, color: C.text, marginBottom: 8 },
  text: { ...T.body, color: C.soft, marginBottom: 12 },
  muted: { ...T.small, color: C.dim },
  ok: { color: C.green },
  bad: { color: C.amber },
  gap: { marginTop: 12 },
  choice: { backgroundColor: C.raised, borderRadius: 12, padding: 16, gap: 4 },
  choiceTitle: { ...T.head, color: C.text },
  step: { flexDirection: 'row', gap: 12, marginTop: 24 },
  number: { width: 28, height: 28, borderRadius: 14, backgroundColor: C.line2, alignItems: 'center', justifyContent: 'center' },
  numberText: { ...T.small, color: C.text, fontWeight: '600' },
  stepTitle: { ...T.head, color: C.text, marginTop: 3, marginBottom: 4 },
  message: { ...T.small, color: C.soft, backgroundColor: C.raised, borderRadius: 12, padding: 12, marginTop: 12 },
});
