// The days: a search over everything that was said, the discussions of the dashboard if there is one,
// and the full text of each day. Read from the PC (/api, see rag/app_api.py); days already opened stay
// in the phone's cache, which the system does not back up.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { FlatList, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import { File } from 'expo-file-system';
import { cacheDir } from './account';
import { basicAuth, dayLabel, excerpt, speakerName, spoken } from './logic';
import { C } from './theme';

const cached = (pairing, path) => new File(cacheDir(pairing), `api-${path.replace(/[^a-z0-9-]/g, '_')}.json`);
const readCache = (pairing, path) => { try { const f = cached(pairing, path); return f.exists ? JSON.parse(f.textSync()) : null; } catch { return null; } };

export async function ask(pairing, path, { keep = true } = {}) {
  // The address of a guest ends with their folder: /api is at the top.
  const base = pairing.url.match(/^https?:\/\/[^/]+/)[0];
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), 30000);
  try {
    const r = await fetch(`${base}/api/${path}`, { headers: { Authorization: basicAuth(pairing.user, pairing.password) }, signal: abort.signal });
    if (!r.ok) throw new Error(r.status === 401 ? 'Identifiant refusé : relie à nouveau ton PC.' : r.status === 404 ? 'Le PC doit être mis à jour pour montrer les textes.' : `Le PC ne répond pas correctement (${r.status}).`);
    const text = await r.text();
    const d = JSON.parse(text);
    if (keep) cached(pairing, path).writeSync(text);
    return d;
  } catch (e) {
    throw /PC/.test(e.message) ? e : new Error('PC injoignable. Vérifie que Tailscale est actif.');
  } finally {
    clearTimeout(timer);
  }
}

// { data, error, loading, load }: the copy on the phone first, then the PC's answer.
// The caller is mounted again when the account changes (key in App.js).
export function useApi(pairing, path) {
  const [state, setState] = useState(() => ({ path, data: readCache(pairing, path), error: null, loading: true }));
  const load = useCallback(async () => {
    if (!pairing) return;
    setState((s) => ({ path, data: s.path === path ? s.data : readCache(pairing, path), error: null, loading: true }));
    try {
      const data = await ask(pairing, path);
      setState({ path, data, error: null, loading: false });
    } catch (e) {
      setState((s) => ({ ...s, error: e.message, loading: false }));
    }
  }, [pairing, path]);
  useEffect(() => { load(); }, [load]);
  return { ...state, load };
}

export function SearchBox({ query, setQuery, label }) {
  return (
    <TextInput value={query} onChangeText={setQuery} placeholder={label} placeholderTextColor={C.dim} style={s.search}
      clearButtonMode="while-editing" returnKeyType="search" autoCorrect={false} accessibilityLabel={label} />
  );
}

// Results of a search, asked once the typing pauses.
export function Results({ pairing, query, open }) {
  const [state, setState] = useState({});
  const q = query.trim();
  useEffect(() => {
    let current = true;
    setState((x) => ({ ...x, loading: true }));
    const timer = setTimeout(async () => {
      try {
        const d = await ask(pairing, `search?q=${encodeURIComponent(q.slice(0, 200))}`, { keep: false });
        if (current) setState({ data: d });
      } catch (e) {
        if (current) setState({ error: e.message });
      }
    }, 500);
    return () => { current = false; clearTimeout(timer); };
  }, [q, pairing]);

  if (state.error) return <Text style={s.warn}>{state.error}</Text>;
  if (!state.data) return <Text style={s.meta}>Recherche…</Text>;
  if (!state.data.passages.length) return <Text style={s.meta}>Rien trouvé pour « {q} ».</Text>;
  return (
    <View style={state.loading && s.faded}>
      {state.data.passages.map((p) => (
        <Pressable key={p.start + p.file} onPress={() => open({ day: p.start.slice(0, 10), from: p.start.slice(11) })}
          style={({ pressed }) => [s.result, pressed && s.faded]} accessibilityRole="button">
          <Text style={s.when}>{dayLabel(p.start.slice(0, 10))}, {p.start.slice(11, 16)}</Text>
          <Text style={s.body} numberOfLines={4}>{excerpt(p.text, q, state.data.me)}</Text>
        </Pressable>
      ))}
    </View>
  );
}

export const DayHead = ({ day, info, open }) => (
  <Pressable onPress={info ? () => open({ day }) : undefined} style={s.dayHead} accessibilityRole={info ? 'button' : 'header'}>
    <Text style={s.day}>{dayLabel(day)}</Text>
    {info && <Text style={s.link}>{spoken(info.speech_seconds)}, lire ›</Text>}
  </Pressable>
);

// The full text of a day. `from`: opens at that time, what comes before is one tap away.
export function Day({ pairing, date, from, onBack }) {
  const { data, error, loading, load } = useApi(pairing, `day/${date}`);
  const [start, setStart] = useState(from ?? null);
  const list = useRef(null);
  const turns = useMemo(() => {
    const all = data?.turns ?? [];
    const first = start ? all.findLastIndex((t) => t[0] <= start) : 0;
    return all.slice(Math.max(0, first));
  }, [data, start]);

  return (
    <FlatList ref={list} data={turns} keyExtractor={(t, i) => t[0] + i} contentContainerStyle={s.content}
      refreshing={loading && !!data} onRefresh={load} initialNumToRender={20}
      ListHeaderComponent={
        <View>
          <Pressable onPress={onBack} style={s.back} hitSlop={12} accessibilityRole="button"><Text style={s.link}>‹ Retour</Text></Pressable>
          <Text style={s.title} accessibilityRole="header">{dayLabel(date)}</Text>
          {error && <Text style={s.warn}>{error}</Text>}
          {start && <Pressable onPress={() => setStart(null)} style={s.back} accessibilityRole="button"><Text style={s.link}>Lire depuis le début de la journée</Text></Pressable>}
          <Text style={s.meta}>Texte automatique : des mots et des noms peuvent être faux.</Text>
        </View>
      }
      ListEmptyComponent={!error && <Text style={s.empty}>{loading ? 'Chargement…' : 'Aucune parole ce jour-là.'}</Text>}
      renderItem={({ item: [time, who, text] }) => (
        <View style={s.turn}>
          <Text style={s.meta}><Text style={who === data.me ? s.me : s.who}>{speakerName(who, data.me)}</Text>  {time.slice(0, 5)}</Text>
          <Text style={s.body} selectable>{text}</Text>
        </View>
      )} />
  );
}

const s = StyleSheet.create({
  content: { paddingTop: 16, paddingHorizontal: 20, paddingBottom: 40 },
  title: { color: C.text, fontSize: 30, fontWeight: '700', letterSpacing: -0.6, marginBottom: 8 },
  back: { alignSelf: 'flex-start', paddingVertical: 8 },
  link: { color: C.link, fontSize: 15, fontWeight: '500' },
  search: { height: 42, borderRadius: 10, backgroundColor: C.raised, color: C.text, fontSize: 16, paddingHorizontal: 14, marginBottom: 6 },
  result: { paddingVertical: 14, gap: 4, borderBottomWidth: StyleSheet.hairlineWidth, borderColor: C.line2 },
  when: { color: C.text, fontSize: 15, fontWeight: '600' },
  dayHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', minHeight: 44, marginTop: 14 },
  day: { color: C.text, fontSize: 17, fontWeight: '600' },
  turn: { paddingVertical: 10, gap: 2 },
  who: { color: C.soft, fontWeight: '600' },
  me: { color: C.link, fontWeight: '600' },
  body: { color: C.soft, fontSize: 16, lineHeight: 24 },
  meta: { color: C.dim, fontSize: 14, lineHeight: 20 },
  warn: { color: C.amber, fontSize: 14, lineHeight: 20, marginVertical: 8 },
  empty: { color: C.dim, fontSize: 16, marginTop: 24 },
  faded: { opacity: 0.6 },
});
