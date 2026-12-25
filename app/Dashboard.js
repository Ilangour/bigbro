// The dashboard: projects, to-dos, activity, people. Reads dashboard.json, written on the PC next
// to the inbox; the last copy received stays on the phone, so it also opens without the network.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AppState, BackHandler, Pressable, RefreshControl, ScrollView, StyleSheet, Text, TextInput, View,
} from 'react-native';
import { File } from 'expo-file-system';
import { accountDir } from './account';
import { accountId, basicAuth, dayLabel, matches, peopleOf, shortDate, taskKey, timeline } from './logic';
import { Day, DayHead, Results, SearchBox, useApi } from './Days';
import { C, HEALTH } from './theme';

const LIVE_MS = 60 * 1000; // the PC updates the dashboard as the day goes
const boardFile = (p) => new File(accountDir(p), 'dashboard.json');
const doneFile = (p) => new File(accountDir(p), 'done.json');
const readJson = (f, fallback) => { try { return f.exists ? JSON.parse(f.textSync()) : fallback; } catch { return fallback; } };

export function useDashboard(pairing) {
  // What is shown carries the account it belongs to: after a change of account, nothing of the previous one
  // is shown, not even an answer that arrives late.
  const id = pairing && accountId(pairing);
  const [state, setState] = useState({ id: null, data: null, done: {}, error: null });
  const { data, done, error } = state.id === id ? state : { data: null, done: {}, error: null };
  const [loading, setLoading] = useState(false);

  const load = useCallback(async (quiet) => {
    if (!pairing) return;
    const set = (x) => setState((s) => (s.id === id ? { ...s, ...x } : s));
    if (quiet !== true) setLoading(true); // no spinner when it refreshes by itself
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), 15000);
    try {
      const r = await fetch(`${pairing.url}dashboard.json`, {
        headers: { Authorization: basicAuth(pairing.user, pairing.password), 'Cache-Control': 'no-cache' },
        signal: abort.signal,
      });
      if (r.status === 401) throw new Error('Identifiant refusé : rescanne le QR du PC.');
      if (!r.ok && r.status !== 404) throw new Error(`Le PC a répondu ${r.status}.`);
      const text = r.ok ? await r.text() : '{"updated":"","projects":[]}'; // 404: nothing recorded yet
      const d = JSON.parse(text);
      boardFile(pairing).writeSync(text);
      set({ data: d, error: null });
    } catch (e) {
      set({ error: /^(Le PC|Identifiant)/.test(e.message) ? e.message : 'PC injoignable. Vérifie que Tailscale est actif.' });
    } finally {
      clearTimeout(timer);
      setLoading(false);
    }
  }, [pairing]);

  useEffect(() => {
    if (pairing) setState((s) => (s.id === id ? s : { id, data: readJson(boardFile(pairing), null), done: readJson(doneFile(pairing), {}), error: null }));
    load();
    const sub = AppState.addEventListener('change', (st) => { if (st === 'active') load(); });
    const live = setInterval(() => { if (AppState.currentState === 'active') load(true); }, LIVE_MS);
    return () => { sub.remove(); clearInterval(live); };
  }, [load]);

  const toggle = (key) => {
    if (!pairing || state.id !== id) return;
    const next = { ...done };
    if (next[key]) delete next[key]; else next[key] = true;
    setState((s) => ({ ...s, done: next }));
    doneFile(pairing).writeSync(JSON.stringify(next));
  };
  return { data, done, toggle, error, loading, load };
}

const hue = (name) => [...name].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7);

function Avatar({ name, size = 24, overlap }) {
  const h = hue(name);
  return (
    <View style={[s.avatar, { width: size, height: size, borderRadius: size / 2, backgroundColor: `hsl(${h}, 26%, 24%)` }, overlap && s.overlap]}>
      <Text style={{ color: `hsl(${h}, 50%, 82%)`, fontSize: size * 0.42, fontWeight: '600' }}>{name[0].toUpperCase()}</Text>
    </View>
  );
}

const Health = ({ value }) => (
  <View style={[s.pill, { backgroundColor: `${HEALTH[value].color}22` }]}>
    <Text style={[s.pillText, { color: HEALTH[value].color }]}>{HEALTH[value].label}</Text>
  </View>
);

const Dot = ({ color, size = 8 }) => <View style={{ width: size, height: size, borderRadius: size / 2, backgroundColor: color }} />;

function Task({ text, meta, checked, onPress }) {
  return (
    <Pressable onPress={onPress} style={s.task} accessibilityRole="checkbox" accessibilityState={{ checked }}>
      <View style={[s.box, checked && s.boxOn]}>{checked && <Text style={s.tick}>✓</Text>}</View>
      <View style={s.flex}>
        <Text style={[s.body, checked && s.struck]}>{text}</Text>
        {meta ? <Text style={s.meta}>{meta}</Text> : null}
      </View>
    </Pressable>
  );
}

const taskMeta = (t) => (t.due ? `Pour ${t.due}` : `Depuis le ${shortDate(t.since)}`);

function Episode({ e, color, projectName, onRead }) {
  const [open, setOpen] = useState(false);
  return (
    <Pressable onPress={() => setOpen(!open)} style={s.episode} accessibilityRole="button">
      <Text style={s.time}>{e.start}</Text>
      <View style={[s.rail, { backgroundColor: color }]} />
      <View style={s.flex}>
        {projectName && <Text style={s.meta}>{projectName}</Text>}
        <Text style={s.strong}>{e.title}</Text>
        <Text style={s.meta}>{e.kind}{e.people.length ? ` avec ${e.people.join(', ')}` : ''}</Text>
        {e.block && <Text style={s.blocking}>Point bloquant</Text>}
        {open && (
          <View style={s.opened}>
            <Text style={s.body}>{e.summary}</Text>
            {(e.excerpt ?? []).map(([t, who, text], i) => (
              <View key={i} style={s.quote}>
                <Text style={s.meta}>{who === 'ilan' ? 'Toi' : who}, {t.slice(0, 5)}</Text>
                <Text style={s.body}>{text}</Text>
              </View>
            ))}
            {onRead && <Pressable onPress={onRead} hitSlop={8} accessibilityRole="button"><Text style={s.link}>Lire le texte complet</Text></Pressable>}
          </View>
        )}
      </View>
    </Pressable>
  );
}

const Heading = ({ children, count }) => (
  <Text style={s.heading} accessibilityRole="header">{children}{count != null && <Text style={s.count}>  {count}</Text>}</Text>
);

const NOTHING = 'Rien encore. Enregistre ta journée : cette page se remplit toute seule, au fil des discussions.';

function Projects({ data, done, query, open }) {
  if (!data.projects.length) return <Text style={s.empty}>{NOTHING}</Text>;
  const shown = data.projects.filter((p) => matches(p, query));
  if (!shown.length) return <Text style={s.empty}>Aucun projet ne correspond à « {query} ».</Text>;
  return shown.map((p) => {
    const todo = p.mine.filter((t) => !done[taskKey(p, t)]).length;
    const people = [...new Set(p.people)];
    return (
      <Pressable key={p.id} onPress={() => open({ project: p.id })} style={({ pressed }) => [s.project, pressed && s.pressed]} accessibilityRole="button">
        <View style={s.line}>
          <Dot color={p.color} size={10} />
          <Text style={s.projectName} numberOfLines={1}>{p.name}</Text>
          <Health value={p.health} />
        </View>
        <Text style={s.state} numberOfLines={3}>{p.state}</Text>
        <View style={s.line}>
          <Text style={s.figures}><Text style={s.figure}>{todo}</Text> à faire{p.theirs.length ? <Text>   <Text style={s.figure}>{p.theirs.length}</Text> attendu{p.theirs.length > 1 ? 's' : ''}</Text> : null}</Text>
          <View style={s.stack}>{people.slice(0, 4).map((n, i) => <Avatar key={n} name={n} overlap={i > 0} />)}
            {people.length > 4 && <Text style={s.more}>+{people.length - 4}</Text>}</View>
        </View>
      </Pressable>
    );
  });
}

function Project({ p, done, toggle, open }) {
  const [showDone, setShowDone] = useState(false);
  const left = p.mine.filter((t) => !done[taskKey(p, t)]);
  const finished = [...p.mine.filter((t) => done[taskKey(p, t)]), ...(p.done ?? [])];
  return (
    <>
      <View style={[s.line, s.gapBelow]}><Dot color={p.color} size={14} /><Text style={s.title}>{p.name}</Text></View>
      <View style={s.line}><Health value={p.health} /></View>
      <Text style={s.lead}>{p.state}</Text>
      {p.blocker && <View style={s.blocker}><Text style={s.blockerTitle}>Bloquant</Text><Text style={s.body}>{p.blocker}</Text></View>}

      <Heading count={left.length}>À faire par toi</Heading>
      {!left.length && <Text style={s.meta}>Rien en attente de ton côté.</Text>}
      {left.map((t) => <Task key={t.what} text={t.what} meta={taskMeta(t)} onPress={() => toggle(taskKey(p, t))} />)}
      {finished.length > 0 && (
        <Pressable onPress={() => setShowDone(!showDone)} style={s.textButton} accessibilityRole="button">
          <Text style={s.link}>{showDone ? 'Masquer' : 'Voir'} ce qui est fini ({finished.length})</Text>
        </Pressable>
      )}
      {showDone && finished.map((t) => (
        <Task key={`f${t.what}`} text={t.what} checked meta={t.date && `Fini le ${shortDate(t.date)}`}
          onPress={t.date ? undefined : () => toggle(taskKey(p, t))} />
      ))}

      {p.theirs.length > 0 && <Heading count={p.theirs.length}>Attendu des autres</Heading>}
      {p.theirs.map((t) => (
        <View key={t.from + t.what} style={s.waiting}><Avatar name={t.from} size={28} />
          <View style={s.flex}><Text style={s.body}>{t.what}</Text><Text style={s.meta}>{t.from}, {taskMeta(t).toLowerCase()}</Text></View></View>
      ))}

      {p.decisions.length > 0 && <Heading count={p.decisions.length}>Décisions</Heading>}
      {p.decisions.map((d) => (
        <View key={d.date + d.text} style={[s.decision, { borderColor: d.lean ? C.line2 : p.color }]}>
          <Text style={s.body}>{d.text}</Text>
          <Text style={s.meta}>{d.lean ? 'Pas encore tranché' : 'Décidé'}, le {shortDate(d.date)}</Text>
        </View>
      ))}

      {p.people.length > 0 && <Heading>Personnes</Heading>}
      <View style={s.chips}>{[...new Set(p.people)].map((n) => (
        <Pressable key={n} onPress={() => open({ person: n })} style={s.chip} accessibilityRole="button"><Avatar name={n} size={20} /><Text style={s.chipText}>{n}</Text></Pressable>
      ))}</View>

      <Heading count={p.episodes.length}>Discussions</Heading>
      {timeline([p]).map(([day, eps]) => (
        <View key={day}><Text style={s.day}>{dayLabel(day)}</Text>
          {eps.map(({ e }) => <Episode key={e.start + e.title} e={e} color={p.color} />)}</View>
      ))}
    </>
  );
}

function Todo({ data, done, toggle, open }) {
  if (!data.projects.length) return <Text style={s.empty}>{NOTHING}</Text>;
  const groups = data.projects.map((p) => [p, p.mine.filter((t) => !done[taskKey(p, t)])]).filter(([, l]) => l.length);
  if (!groups.length) return <Text style={s.empty}>Tout est fait.</Text>;
  return groups.map(([p, tasks]) => (
    <View key={p.id} style={s.group}>
      <Pressable onPress={() => open({ project: p.id })} style={s.line} accessibilityRole="button">
        <Dot color={p.color} size={10} /><Text style={s.groupName}>{p.name}</Text><Text style={s.meta}>{tasks.length}</Text>
      </Pressable>
      {tasks.map((t) => <Task key={t.what} text={t.what} meta={taskMeta(t)} onPress={() => toggle(taskKey(p, t))} />)}
    </View>
  ));
}

// Every day with speech, or with a discussion in the dashboard, latest first.
function Days({ data, api, pairing, query, setQuery, open }) {
  const talks = new Map(data ? timeline(data.projects) : []);
  const spoken = new Map((api.data?.days ?? []).map((d) => [d.day, d]));
  const days = [...new Set([...talks.keys(), ...spoken.keys()])].sort().reverse();
  return (
    <>
      <SearchBox query={query} setQuery={setQuery} label="Chercher dans tout ce qui a été dit" />
      {query.trim().length > 1 ? <Results pairing={pairing} query={query} open={open} /> : (
        <>
          {api.error && <Text style={s.stale}>{api.error}</Text>}
          {!days.length && !api.error && <Text style={s.empty}>{api.loading ? 'Chargement…' : 'Rien encore. Enregistre une minute : le texte arrive ici quelques minutes après.'}</Text>}
          {days.map((day) => (
            <View key={day}>
              <DayHead day={day} info={spoken.get(day)} open={open} />
              {(talks.get(day) ?? []).map(({ e, p }) => (
                <Episode key={p.id + e.start + e.title} e={e} color={p.color} projectName={p.name}
                  onRead={spoken.has(day) ? () => open({ day, from: `${e.start}:59` }) : undefined} />
              ))}
            </View>
          ))}
        </>
      )}
    </>
  );
}

const People = ({ data, open }) => !data.projects.length ? <Text style={s.empty}>{NOTHING}</Text> : peopleOf(data.projects).map((x) => (
  <Pressable key={x.name} onPress={() => open({ person: x.name })} style={({ pressed }) => [s.person, pressed && s.pressed]} accessibilityRole="button">
    <Avatar name={x.name} size={40} />
    <View style={s.flex}><Text style={s.strong}>{x.name}</Text><Text style={s.meta} numberOfLines={1}>{x.projects.map((p) => p.name).join(', ')}</Text></View>
    <Text style={s.meta}>{x.episodes.length} échange{x.episodes.length > 1 ? 's' : ''}</Text>
  </Pressable>
));

function Person({ data, name, open }) {
  const x = peopleOf(data.projects).find((q) => q.name === name);
  if (!x) return <Text style={s.empty}>Personne introuvable.</Text>;
  return (
    <>
      <View style={[s.line, s.gapBelow]}><Avatar name={name} size={48} /><Text style={s.title}>{name}</Text></View>
      <View style={s.chips}>{x.projects.map((p) => (
        <Pressable key={p.id} onPress={() => open({ project: p.id })} style={s.chip} accessibilityRole="button"><Dot color={p.color} /><Text style={s.chipText}>{p.name}</Text></Pressable>
      ))}</View>
      <Heading>Ce que tu attends</Heading>
      {!x.awaited.length && <Text style={s.meta}>Rien pour le moment.</Text>}
      {x.awaited.map(({ t, p }) => <View key={t.what} style={[s.decision, { borderColor: p.color }]}><Text style={s.body}>{t.what}</Text><Text style={s.meta}>{p.name}</Text></View>)}
      <Heading count={x.episodes.length}>Échanges</Heading>
      {x.episodes.map(({ e, p }) => <View key={e.date + e.start + e.title}><Text style={s.day}>{dayLabel(e.date)}</Text><Episode e={e} color={p.color} projectName={p.name} /></View>)}
    </>
  );
}

const TITLES = { projects: 'Projets', todo: 'À faire', activity: 'Journées', people: 'Personnes' };

// `trail`: pages opened from the tab (a project, a person), last one on screen.
export default function Dashboard({ tab, trail, setTrail, store, pairing, onPair, onAi }) {
  const { data, done, toggle, error, loading, load } = store;
  const paired = !!pairing;
  const [query, setQuery] = useState('');
  const [words, setWords] = useState('');
  const api = useApi(pairing, 'days');
  const scroll = useRef(null);
  const page = trail.at(-1);
  const project = useMemo(() => data?.projects.find((p) => p.id === page?.project), [data, page]);
  const open = (next) => setTrail([...trail, next]);

  useEffect(() => { scroll.current?.scrollTo({ y: 0, animated: false }); }, [tab, page]);
  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      if (!trail.length) return false;
      setTrail(trail.slice(0, -1));
      return true;
    });
    return () => sub.remove();
  }, [trail, setTrail]);

  if (page?.day) return <Day key={page.day + (page.from ?? '')} pairing={pairing} date={page.day} from={page.from} onBack={() => setTrail(trail.slice(0, -1))} />;
  return (
    <ScrollView ref={scroll} style={s.flex} contentContainerStyle={s.content} keyboardShouldPersistTaps="handled"
      refreshControl={<RefreshControl refreshing={(loading && !!data) || (api.loading && !!api.data)} onRefresh={() => { load(); api.load(); }} tintColor={C.dim} colors={[C.accent]} progressBackgroundColor={C.raised} />}>
      {page ? (
        <Pressable onPress={() => setTrail(trail.slice(0, -1))} style={s.back} hitSlop={12} accessibilityRole="button"><Text style={s.link}>‹ Retour</Text></Pressable>
      ) : (
        <Text style={[s.title, s.gapBelow]} accessibilityRole="header">{TITLES[tab]}</Text>
      )}
      {error && data && tab !== 'activity' && <Text style={s.stale}>{error} {data.updated ? `Dernière version du ${shortDate(data.updated.slice(0, 10))}.` : ''}</Text>}

      {!page && tab !== 'activity' && data && ['missing', 'refused'].includes(data.ai) && (
        <Pressable onPress={onAi} style={({ pressed }) => [s.connect, pressed && s.pressed]} accessibilityRole="button">
          <Text style={s.strong}>{data.ai === 'missing' ? 'Branche ton IA' : 'Ton IA ne répond plus'}</Text>
          <Text style={s.body}>{data.ai === 'missing' ? 'Elle lit tes textes et remplit cette page. Il te faut ton propre compte Claude ou une clé API.' : 'Ta clé est refusée ou n’a plus de crédit.'}</Text>
          <Text style={s.link}>{data.ai === 'missing' ? 'Brancher' : 'Corriger'}</Text>
        </Pressable>
      )}
      {!page && tab === 'activity' && paired ? (
        <Days data={data} api={api} pairing={pairing} query={words} setQuery={setWords} open={open} />
      ) : !data ? (
        <View style={s.welcome}>
          <Text style={s.lead}>{!paired ? 'Relie BigBro à ton PC pour voir tes projets, tes tâches et tes discussions.' : loading ? 'Chargement…' : error}</Text>
          {!loading && <Pressable onPress={paired ? load : onPair} style={s.primary} accessibilityRole="button"><Text style={s.primaryText}>{paired ? 'Réessayer' : 'Relier un PC'}</Text></Pressable>}
        </View>
      ) : page ? (
        project ? <Project key={project.id} p={project} done={done} toggle={toggle} open={open} /> : <Person data={data} name={page.person} open={open} />
      ) : (
        <>
          {tab === 'projects' && (
            <>
              <TextInput value={query} onChangeText={setQuery} placeholder="Chercher un projet, une personne, un mot"
                placeholderTextColor={C.dim} style={s.search} clearButtonMode="while-editing" autoCorrect={false} accessibilityLabel="Chercher" />
              <Projects data={data} done={done} query={query} open={open} />
              {!!data.updated && <Text style={s.updated}>À jour des discussions du {shortDate(data.updated.slice(0, 10))}, {data.updated.slice(11, 16)}</Text>}
            </>
          )}
          {tab === 'todo' && <Todo data={data} done={done} toggle={toggle} open={open} />}
          {tab === 'people' && <People data={data} open={open} />}
        </>
      )}
    </ScrollView>
  );
}

const s = StyleSheet.create({
  flex: { flex: 1 },
  content: { paddingTop: 16, paddingHorizontal: 20, paddingBottom: 40 },
  title: { color: C.text, fontSize: 30, fontWeight: '700', letterSpacing: -0.6, flexShrink: 1 },
  gapBelow: { marginBottom: 14 },
  line: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  back: { alignSelf: 'flex-start', paddingVertical: 6, marginBottom: 12 },
  link: { color: C.link, fontSize: 16, fontWeight: '500' },
  textButton: { paddingVertical: 12 },
  search: { height: 42, borderRadius: 10, backgroundColor: C.raised, color: C.text, fontSize: 16, paddingHorizontal: 14, marginBottom: 6 },
  project: { paddingVertical: 18, gap: 10, borderBottomWidth: StyleSheet.hairlineWidth, borderColor: C.line2 },
  pressed: { opacity: 0.6 },
  projectName: { flex: 1, color: C.text, fontSize: 18, fontWeight: '600', letterSpacing: -0.2 },
  state: { color: C.soft, fontSize: 15, lineHeight: 22 },
  figures: { flex: 1, color: C.dim, fontSize: 14 },
  figure: { color: C.text, fontWeight: '600', fontVariant: ['tabular-nums'] },
  pill: { borderRadius: 6, paddingHorizontal: 8, paddingVertical: 3 },
  pillText: { fontSize: 13, fontWeight: '600' },
  stack: { flexDirection: 'row', alignItems: 'center' },
  avatar: { alignItems: 'center', justifyContent: 'center' },
  overlap: { marginLeft: -6, borderWidth: 2, borderColor: C.bg, width: 28, height: 28, borderRadius: 14 },
  more: { color: C.dim, fontSize: 13, marginLeft: 6 },
  lead: { color: C.text, fontSize: 17, lineHeight: 25, marginTop: 14 },
  blocker: { marginTop: 18, padding: 14, borderRadius: 10, backgroundColor: '#2a1515', gap: 4 },
  blockerTitle: { color: C.red, fontSize: 15, fontWeight: '600' },
  heading: { color: C.text, fontSize: 19, fontWeight: '600', marginTop: 34, marginBottom: 8 },
  count: { color: C.dim, fontWeight: '400' },
  body: { color: C.soft, fontSize: 16, lineHeight: 23 },
  strong: { color: C.text, fontSize: 16, lineHeight: 22, fontWeight: '600' },
  meta: { color: C.dim, fontSize: 14, lineHeight: 20 },
  task: { flexDirection: 'row', gap: 12, paddingVertical: 11, minHeight: 44 },
  box: { width: 22, height: 22, borderRadius: 6, borderWidth: 1.5, borderColor: C.line3, marginTop: 1, alignItems: 'center', justifyContent: 'center' },
  boxOn: { backgroundColor: C.accent, borderColor: C.accent },
  tick: { color: '#fff', fontSize: 14, fontWeight: '700', lineHeight: 17 },
  struck: { color: C.dim, textDecorationLine: 'line-through' },
  waiting: { flexDirection: 'row', gap: 12, paddingVertical: 10 },
  decision: { borderLeftWidth: 3, paddingLeft: 14, marginVertical: 8 },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 36, paddingHorizontal: 12, borderRadius: 18, backgroundColor: C.raised },
  chipText: { color: C.soft, fontSize: 15 },
  day: { color: C.dim, fontSize: 15, fontWeight: '500', marginTop: 20, marginBottom: 4 },
  episode: { flexDirection: 'row', gap: 12, paddingVertical: 10 },
  time: { color: C.dim, fontSize: 14, lineHeight: 21, width: 42, fontVariant: ['tabular-nums'] },
  rail: { width: 3, borderRadius: 2 },
  blocking: { color: C.red, fontSize: 14, marginTop: 2 },
  opened: { marginTop: 8, gap: 10 },
  quote: { backgroundColor: C.raised, borderRadius: 10, padding: 12 },
  group: { marginBottom: 26 },
  groupName: { flex: 1, color: C.text, fontSize: 18, fontWeight: '600' },
  person: { flexDirection: 'row', alignItems: 'center', gap: 14, paddingVertical: 12 },
  stale: { color: C.amber, fontSize: 14, lineHeight: 20, marginBottom: 12 },
  updated: { color: C.dim, fontSize: 13, marginTop: 20, textAlign: 'center' },
  empty: { color: C.dim, fontSize: 16, marginTop: 24 },
  connect: { backgroundColor: C.raised, borderRadius: 14, padding: 16, gap: 6, marginBottom: 12 },
  welcome: { marginTop: 20, gap: 24 },
  primary: { backgroundColor: C.accent, borderRadius: 12, paddingVertical: 15, alignItems: 'center' },
  primaryText: { color: '#fff', fontSize: 17, fontWeight: '600' },
});
