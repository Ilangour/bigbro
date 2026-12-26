// The days: a search over everything that was said, the discussions of the dashboard if there is one,
// and the full text of each day. Read from the PC (/api, see rag/app_api.py); days already opened stay
// in the phone's cache, which the system does not back up.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { FlatList, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import { File } from 'expo-file-system';
import { cacheDir } from './account';
import { basicAuth, dayLabel, speakerName, spoken } from './logic';
import { bestLine, daysIn, momentsOf, peopleIn, pieces, showsWho, wordsOf } from './search';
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

// Results of a search, asked once the typing pauses. What was found last stays on screen meanwhile, and if
// the PC stops answering.
export function Results({ pairing, query, open }) {
  const [state, setState] = useState({ loading: true });
  const [everywhere, setEverywhere] = useState(null); // { q }: the query whose period was taken off; a new object tries again
  const q = query.trim();
  const off = everywhere?.q === q;
  useEffect(() => {
    let current = true;
    setState((x) => ({ ...x, loading: true }));
    const timer = setTimeout(async () => {
      try {
        const data = await ask(pairing, `search?q=${encodeURIComponent(q.slice(0, 200))}${off ? '' : '&period=on'}`, { keep: false });
        if (current) setState({ data, q });
      } catch (e) {
        if (current) setState((x) => ({ ...x, error: e.message, loading: false }));
      }
    }, off ? 0 : 500);
    return () => { current = false; clearTimeout(timer); };
  }, [q, off, off && everywhere, pairing]);

  const { data, error, loading } = state;
  const moments = useMemo(() => {
    if (!data) return [];
    const words = wordsOf(data.searched ?? state.q);
    return momentsOf(data).map((m) => ({ m, line: bestLine(m, words) })).filter((x) => x.line)
      .map(({ m, line }) => ({ m, line, parts: pieces(line.text, words) }));
  }, [data]);
  const period = state.q === q && !loading ? data?.period : null;

  return (
    <View>
      {error && <Text style={s.warn} accessibilityLiveRegion="polite">{error}{moments.length ? ` Voici les résultats de « ${state.q} ».` : ''}</Text>}
      {!data && !error && <Text style={s.meta}>Recherche…</Text>}
      {period && (
        <View style={s.chip}>
          <Text style={s.chipText}>{period.label}</Text>
          <Pressable onPress={() => setEverywhere({ q })} style={s.chipOff} accessibilityRole="button" accessibilityLabel="Chercher sans la date"><Text style={s.chipCross}>✕</Text></Pressable>
        </View>
      )}
      {data && (
        <View style={loading && s.faded}>
          {data.period && data.searched === '' ? <PeriodDays pairing={pairing} period={data.period} open={open} />
            : !moments.length && !error && (
              <View>
                <Text style={s.meta}>Rien trouvé pour « {data.period ? data.searched : state.q} »{data.period ? `, ${data.period.label[0].toLowerCase()}${data.period.label.slice(1).replace(/\.$/, '')}` : ''}.</Text>
                {period && <Pressable onPress={() => setEverywhere({ q })} style={s.action} accessibilityRole="button"><Text style={s.link}>Chercher sans la date</Text></Pressable>}
              </View>
            )}
          {moments.map(({ m, line, parts }) => (
            <Moment key={m.file + m.start} m={m} line={line} parts={parts} me={data.me} open={open} />
          ))}
        </View>
      )}
    </View>
  );
}

function Moment({ m, line, parts, me, open }) {
  const day = line.start.slice(0, 10), people = peopleIn(m.speakers, me);
  return (
    <Pressable onPress={() => open({ day, from: line.start.slice(11) })} style={({ pressed }) => [s.result, pressed && s.faded]} accessibilityRole="button">
      <Text style={s.when}>{dayLabel(day)}, {line.start.slice(11, 16)}</Text>
      {!!people && <Text style={s.meta} numberOfLines={1}>{people}</Text>}
      <Text style={s.body} numberOfLines={3}>
        {showsWho(line.who, m.speakers) && `${speakerName(line.who, me)} : `}
        {parts.map((p, i) => (p.hit ? <Text key={i} style={s.hit}>{p.text}</Text> : p.text))}
      </Text>
    </Pressable>
  );
}

// "la semaine dernière" and nothing else: the days of that week.
function PeriodDays({ pairing, period, open }) {
  const { data, error, loading } = useApi(pairing, 'days');
  const days = daysIn(data?.days ?? [], period);
  if (!days.length) return <Text style={error ? s.warn : s.meta}>{error ?? (loading ? 'Chargement…' : 'Aucune parole à cette date.')}</Text>;
  return days.map((d) => <DayHead key={d.day} day={d.day} info={d} open={open} />);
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
  const all = data?.turns ?? [];
  const opened = from ? Math.max(0, all.findLastIndex((t) => t[0] <= from)) : -1; // marked, so the eye finds it
  const turns = useMemo(() => all.slice(start ? opened : 0), [data, start]);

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
      renderItem={({ item, item: [time, who, text] }) => (
        <View style={[s.turn, item === all[opened] && s.opened]}>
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
  search: { minHeight: 44, paddingVertical: 10, borderRadius: 10, backgroundColor: C.raised, color: C.text, fontSize: 16, paddingHorizontal: 14, marginBottom: 6 },
  result: { paddingVertical: 14, gap: 4, borderBottomWidth: StyleSheet.hairlineWidth, borderColor: C.line2 },
  when: { color: C.text, fontSize: 15, fontWeight: '600' },
  hit: { color: C.text, fontWeight: '600' },
  action: { alignSelf: 'flex-start', minHeight: 44, justifyContent: 'center' },
  chip: { flexDirection: 'row', alignItems: 'center', alignSelf: 'flex-start', maxWidth: '100%', marginVertical: 6, borderRadius: 10, backgroundColor: C.raised, paddingLeft: 14 },
  chipText: { color: C.text, fontSize: 15, fontWeight: '500', flexShrink: 1 },
  chipOff: { minWidth: 44, minHeight: 44, alignItems: 'center', justifyContent: 'center' },
  chipCross: { color: C.dim, fontSize: 14 },
  dayHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', minHeight: 44, marginTop: 14 },
  day: { color: C.text, fontSize: 17, fontWeight: '600' },
  turn: { paddingVertical: 10, gap: 2 },
  opened: { marginLeft: -12, paddingLeft: 10, borderLeftWidth: 2, borderColor: C.accent },
  who: { color: C.soft, fontWeight: '600' },
  me: { color: C.link, fontWeight: '600' },
  body: { color: C.soft, fontSize: 16, lineHeight: 24 },
  meta: { color: C.dim, fontSize: 14, lineHeight: 20 },
  warn: { color: C.amber, fontSize: 14, lineHeight: 20, marginVertical: 8 },
  empty: { color: C.dim, fontSize: 16, marginTop: 24 },
  faded: { opacity: 0.6 },
});
