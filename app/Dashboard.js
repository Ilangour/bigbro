// The dashboard: projects, to-dos, activity, people. Reads dashboard.json, written on the PC next
// to the inbox; the last copy received stays on the phone, so it also opens without the network.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  AccessibilityInfo, Animated, AppState, BackHandler, Keyboard, Pressable, RefreshControl, ScrollView, StyleSheet, Text, TextInput, useWindowDimensions, View,
} from 'react-native';
import { File } from 'expo-file-system';
import { accountDir } from './account';
import {
  accountId, agenda, basicAuth, dayLabel, daysTo, dueLabel, matches, news, peopleOf, shortDate, snapshot, speakerName, taskKey, timeline,
} from './logic';
import { Day, DayHead, Results, SearchBox, useApi } from './Days';
import { C, HEALTH, T } from './theme';

const LIVE_MS = 60 * 1000; // the PC updates the dashboard as the day goes
const UNDO_MS = 6000, UNDO_READER_MS = 20000; // time to undo a tick; longer with a screen reader
const boardFile = (p) => new File(accountDir(p), 'dashboard.json');
const doneFile = (p) => new File(accountDir(p), 'done.json');
const seenFile = (p) => new File(accountDir(p), 'seen.json');
const readJson = (f, fallback) => { try { return f.exists ? JSON.parse(f.textSync()) : fallback; } catch { return fallback; } };

export function useDashboard(pairing) {
  // What is shown carries the account it belongs to: after a change of account, nothing of the previous one
  // is shown, not even an answer that arrives late.
  const id = pairing && accountId(pairing);
  const [state, setState] = useState({ id: null, data: null, done: {}, seen: null, error: null });
  const { data, done, seen, error } = state.id === id ? state : { data: null, done: {}, seen: null, error: null };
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
    if (pairing) setState((s) => (s.id === id ? s : { id, data: readJson(boardFile(pairing), null), done: readJson(doneFile(pairing), {}), seen: readJson(seenFile(pairing), null), error: null }));
    load();
    const sub = AppState.addEventListener('change', (st) => { if (st === 'active') load(); });
    const live = setInterval(() => { if (AppState.currentState === 'active') load(true); }, LIVE_MS);
    return () => { sub.remove(); clearInterval(live); };
  }, [load]);

  const latest = useRef(done); // two ticks can come before the next render
  latest.current = done;
  const toggle = (key) => {
    if (!pairing || state.id !== id) return;
    const next = { ...latest.current };
    if (next[key]) delete next[key]; else next[key] = true;
    latest.current = next;
    setState((s) => ({ ...s, done: next }));
    doneFile(pairing).writeSync(JSON.stringify(next));
    return !!next[key];
  };

  // "Tout est vu". The first board ever received counts as seen: otherwise all of it would be new.
  const markSeen = () => {
    const now = snapshot(data);
    setState((s) => (s.id === id ? { ...s, seen: now } : s));
    seenFile(pairing).writeSync(JSON.stringify(now));
  };
  useEffect(() => { if (data && !seen) markSeen(); }, [data, seen]);
  return { data, done, toggle, seen, markSeen, error, loading, load };
}

// Ticks are saved at once, but the row stays, struck through, as long as it can be undone from the bar.
// `fresh`: the tasks ticked since the bar is up; they leave together.
function useTicks(done, toggle) {
  const [fresh, setFresh] = useState([]);
  const now = useRef([]);
  const timer = useRef(null);
  const fade = useRef(new Animated.Value(1)).current;
  const phone = useRef({ still: false, reader: false }).current;

  useEffect(() => {
    const still = (on) => { phone.still = on; }, reader = (on) => { phone.reader = on; };
    AccessibilityInfo.isReduceMotionEnabled().then(still);
    AccessibilityInfo.isScreenReaderEnabled().then(reader);
    const subs = [AccessibilityInfo.addEventListener('reduceMotionChanged', still), AccessibilityInfo.addEventListener('screenReaderChanged', reader)];
    return () => { clearTimeout(timer.current); subs.forEach((x) => x.remove()); };
  }, []);

  const show = (keys) => {
    now.current = keys;
    setFresh(keys);
  };
  const keep = (keys) => {
    clearTimeout(timer.current);
    fade.stopAnimation();
    fade.setValue(1);
    show(keys);
    if (!keys.length) return;
    timer.current = setTimeout(() => {
      if (phone.still) show([]);
      else Animated.timing(fade, { toValue: 0, duration: 200, useNativeDriver: true }).start(({ finished }) => finished && show([]));
    }, phone.reader ? UNDO_READER_MS : UNDO_MS);
  };
  const tick = (key) => {
    if (!toggle(key)) { keep(now.current.filter((k) => k !== key)); return; }
    keep([...now.current, key]);
    AccessibilityInfo.announceForAccessibility('C’est fait. Le bouton Annuler est en bas de l’écran.');
  };
  const undo = () => {
    now.current.forEach(toggle);
    keep([]);
    AccessibilityInfo.announceForAccessibility('Annulé.');
  };
  return { done, fresh, fade, tick, undo, open: (key) => !done[key] || fresh.includes(key) };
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

// Seen, but left to the element that covers them: a screen reader reads one element, not each text.
const SILENT = { pointerEvents: 'none', accessibilityElementsHidden: true, importantForAccessibility: 'no-hide-descendants' };

const spokenAt = ({ date, time }) => `${daysTo(date) > -2 ? dayLabel(date) : shortDate(date)}, ${time.slice(0, 5)}`;

// A task, an awaited item, a decision: its text, then a line with its project, `when`, and the link to what
// was said. The row and the link are two separate targets, side by side for a screen reader.
function Item({ text, p, when, late, source, open, onPress, role = 'button', checked, box, lines, style }) {
  const quiet = onPress || box ? SILENT : {};
  const linked = source?.date && source?.time;
  const large = useWindowDimensions().fontScale > 1.15; // then the link goes under the rest
  return (
    <Animated.View style={[s.item, style]}>
      {(onPress || box) && (
        <Pressable onPress={onPress} disabled={!onPress} style={({ pressed }) => [StyleSheet.absoluteFill, pressed && s.touched]} accessibilityRole={role}
          accessibilityState={box ? { checked: !!checked, disabled: !onPress } : undefined} accessibilityLabel={[text, p?.name, when].filter(Boolean).join(', ')} />
      )}
      {box && <View {...SILENT} style={[s.box, checked && s.boxOn]}>{checked && <Text style={s.tick}>✓</Text>}</View>}
      <View style={s.flex} pointerEvents="box-none">
        <View {...quiet}><Text style={[s.body, checked && s.struck]} numberOfLines={lines}>{text}</Text></View>
        <View style={[s.under, large && s.wrap]} pointerEvents="box-none">
          {(p || when) && (
            <View {...quiet} style={s.facts}>
              {p && <Dot color={p.color} />}
              {p && <Text style={[s.meta, s.from]} numberOfLines={1}>{p.name}</Text>}
              {when && <Text style={[s.meta, late && s.late]}>{when}</Text>}
            </View>
          )}
          {linked && (
            <Pressable onPress={() => open({ day: source.date, from: source.time })} style={({ pressed }) => [s.source, pressed && s.pressed]}
              accessibilityRole="link" accessibilityLabel={`${spokenAt(source)}, lire ce qui a été dit`}>
              <Text style={s.sourceText}>{spokenAt(source)}</Text>
            </Pressable>
          )}
        </View>
      </View>
    </Animated.View>
  );
}

// { when, late } of a task or an awaited item. Without a real date, the words of the PC.
const dates = (t) => {
  const days = daysTo(t.due_on);
  return days === null ? { when: t.due ? `Pour ${t.due}` : `Depuis le ${shortDate(t.since)}` } : { when: dueLabel(t.due_on), late: days < 0 };
};

// `within`: on the page of its project, which is not named again.
function Task({ t, p, ticks, open, within }) {
  const key = taskKey(p, t);
  return (
    <Item text={t.what} p={within ? undefined : p} {...dates(t)} source={t.source} open={open} box role="checkbox" checked={ticks.done[key]}
      onPress={() => ticks.tick(key)} style={ticks.fresh.includes(key) && { opacity: ticks.fade }} />
  );
}

// What is finished: ticked here (can be unticked), or closed by the PC. items: [{ t, p }]
function Finished({ items, ticks, within }) {
  const [shown, setShown] = useState(false);
  if (!items.length) return null;
  return (
    <>
      <Pressable onPress={() => setShown(!shown)} style={s.textButton} accessibilityRole="button" accessibilityState={{ expanded: shown }}>
        <Text style={s.link}>{shown ? 'Masquer' : 'Voir'} ce qui est fini ({items.length})</Text>
      </Pressable>
      {shown && items.map(({ t, p }, i) => (
        <Item key={`${p.id}${t.what}${i}`} text={t.what} p={within ? undefined : p} when={t.date && `Fini le ${shortDate(t.date)}`} box role="checkbox" checked
          onPress={t.date ? undefined : () => ticks.tick(taskKey(p, t))} />
      ))}
    </>
  );
}
const finishedOf = (p, ticks) => [...p.mine.filter((t) => !ticks.open(taskKey(p, t))), ...(p.done ?? [])].map((t) => ({ t, p }));

// `reading`: { me, known (days with a text), open }
function Episode({ e, color, projectName, reading }) {
  const [shown, setShown] = useState(false);
  const { me, known, open } = reading;
  return (
    <View style={s.episode}>
      <Text style={s.time}>{e.start}</Text>
      <View style={[s.rail, { backgroundColor: color }]} />
      <View style={s.flex}>
        <Pressable onPress={() => setShown(!shown)} style={s.talk} accessibilityRole="button" accessibilityState={{ expanded: shown }}>
          {projectName && <Text style={s.meta}>{projectName}</Text>}
          <Text style={s.strong}>{e.title}</Text>
          <Text style={s.meta}>{e.kind}{e.people.length ? ` avec ${e.people.join(', ')}` : ''}</Text>
          {e.block && <Text style={s.blocking}>Point bloquant</Text>}
        </Pressable>
        {shown && (
          <View style={s.opened}>
            <Text style={s.body}>{e.summary}</Text>
            {(e.excerpt ?? []).map(([t, who, text], i) => (
              <View key={i} style={s.quote}>
                <Text style={s.meta}>{me ? speakerName(who, me) : who}, {t.slice(0, 5)}</Text>
                <Text style={s.body}>{text}</Text>
              </View>
            ))}
            {known.has(e.date) && (
              <Pressable onPress={() => open({ day: e.date, from: `${e.start}:00` })} style={s.textButton} accessibilityRole="button"><Text style={s.link}>Lire le texte complet</Text></Pressable>
            )}
          </View>
        )}
      </View>
    </View>
  );
}

const Heading = ({ children, count }) => (
  <Text style={s.heading} accessibilityRole="header">{children}{count != null && <Text style={s.count}>  {count}</Text>}</Text>
);

const NOTHING = 'Rien encore. Enregistre ta journée : cette page se remplit toute seule, au fil des discussions.';

// What matters in the morning, above the projects: what is due, and what is new since "Tout est vu".
function Morning({ data, seen, markSeen, ticks, open }) {
  const [all, setAll] = useState(false);
  const due = agenda(data.projects, (p, t) => ticks.open(taskKey(p, t))).filter((x) => x.items[0].days <= 0 && x.items[0].days !== null).flatMap((x) => x.items);
  const today = due.slice(0, 3), others = due.length - today.length;
  const above = new Set(today.map(({ t }) => t));
  const fresh = news(data, seen).filter(({ p, x }) => !above.has(x) && !(p.mine.includes(x) && ticks.done[taskKey(p, x)]));
  const few = Math.min(5, 6 - today.length); // both blocks fit on one screen
  const room = all || fresh.length === few + 1 ? fresh.length : few; // a link instead of a single line saves nothing
  return (
    <>
      {today.length > 0 && <Heading>Pour aujourd’hui</Heading>}
      {today.map(({ t, p }) => <Task key={taskKey(p, t)} t={t} p={p} ticks={ticks} open={open} />)}
      {others > 0 && <Text style={s.others}>et {others} autre{others > 1 ? 's' : ''} dans À faire</Text>}
      {fresh.length > 0 && (
        <View style={[s.line, s.newHead]}>
          <Text style={[s.heading, s.flex, s.flat]} accessibilityRole="header">Du nouveau</Text>
          <Pressable onPress={() => { setAll(false); markSeen(); }} style={s.textButton} accessibilityRole="button"><Text style={s.link}>Tout est vu</Text></Pressable>
        </View>
      )}
      {fresh.slice(0, room).map(({ p, x, kind, text, mark }) => (
        <Item key={mark} text={text} lines={2} p={p} when={kind} source={x.source} open={open} onPress={() => open({ project: p.id })} />
      ))}
      {fresh.length > room && (
        <Pressable onPress={() => setAll(true)} style={s.textButton} accessibilityRole="button"><Text style={s.link}>Voir les {fresh.length} nouveautés</Text></Pressable>
      )}
      {(today.length > 0 || fresh.length > 0) && <Heading>Tous les projets</Heading>}
    </>
  );
}

function Projects({ data, done, query, open }) {
  if (!data.projects.length) return <Text style={s.empty}>{NOTHING}</Text>;
  const shown = data.projects.filter((p) => matches(p, query));
  if (!shown.length) return <Text style={s.empty}>Aucun projet ne correspond à « {query} ».</Text>;
  return shown.map((p) => {
    const todo = p.mine.filter((t) => !done[taskKey(p, t)]).length;
    const people = [...new Set(p.people)];
    const summary = (p.health === 'off' && p.blocker) || p.state; // empty for "Autre" at first
    const figures = [todo && `${todo} à faire`, p.theirs.length && `${p.theirs.length} attendu${p.theirs.length > 1 ? 's' : ''}`].filter(Boolean).join(', ');
    return (
      <Pressable key={p.id} onPress={() => open({ project: p.id })} style={({ pressed }) => [s.project, pressed && s.pressed]} accessibilityRole="button">
        <View style={s.line}>
          <Dot color={p.color} size={10} />
          <Text style={s.projectName} numberOfLines={1}>{p.name}</Text>
          {p.health !== 'on' && <Health value={p.health} />}
        </View>
        {!!summary && <Text style={s.state} numberOfLines={2}>{summary}</Text>}
        <View style={s.line}>
          <Text style={[s.meta, s.flex]}>{figures || 'Rien en attente'}</Text>
          <View style={s.stack}>{people.slice(0, 4).map((n, i) => <Avatar key={n} name={n} size={20} overlap={i > 0} />)}
            {people.length > 4 && <Text style={s.more}>+{people.length - 4}</Text>}</View>
        </View>
      </Pressable>
    );
  });
}

function Project({ p, ticks, reading }) {
  const { open } = reading;
  const left = agenda([p], (q, t) => ticks.open(taskKey(q, t))).flatMap((x) => x.items);
  const stuck = p.health === 'off' && p.blocker; // said once, by the block
  return (
    <>
      <View style={[s.line, s.gapBelow]}><Dot color={p.color} size={14} /><Text style={s.title} accessibilityRole="header">{p.name}</Text></View>
      {p.health !== 'on' && !stuck && <View style={[s.line, s.gapBelow]}><Health value={p.health} /></View>}
      {p.blocker && <View style={s.blocker}><Text style={s.blockerTitle}>{stuck ? 'Bloqué' : 'Bloquant'}</Text><Text style={s.lead}>{p.blocker}</Text></View>}
      {!!p.state && <Text style={p.blocker ? s.body : s.lead}>{p.state}</Text>}

      <Heading count={left.length}>À faire par toi</Heading>
      {!left.length && <Text style={s.meta}>Rien en attente de ton côté.</Text>}
      {left.map(({ t }) => <Task key={t.what} t={t} p={p} ticks={ticks} open={open} within />)}
      <Finished items={finishedOf(p, ticks)} ticks={ticks} within />

      {p.theirs.length > 0 && <Heading count={p.theirs.length}>Attendu des autres</Heading>}
      {p.theirs.map((t) => {
        const { when, late } = dates(t);
        return (
          <View key={t.from + t.what} style={s.waiting}><View style={s.face}><Avatar name={t.from} size={24} /></View>
            <Item text={t.what} when={`${t.from}, ${when[0].toLowerCase()}${when.slice(1)}`} late={late} source={t.source} open={open} style={s.flex} /></View>
        );
      })}

      {p.decisions.length > 0 && <Heading count={p.decisions.length}>Décisions</Heading>}
      {p.decisions.map((d) => (
        <Item key={d.date + d.text} text={d.text} when={`${d.lean ? 'Pas encore tranché' : 'Décidé'}, le ${shortDate(d.date)}`} source={d.source} open={open}
          style={[s.decision, { borderColor: d.lean ? C.line2 : p.color }]} />
      ))}

      {p.people.length > 0 && <Heading>Personnes</Heading>}
      <View style={s.chips}>{[...new Set(p.people)].map((n) => (
        <Pressable key={n} onPress={() => open({ person: n })} style={s.chip} accessibilityRole="button"><Avatar name={n} size={20} /><Text style={s.chipText}>{n}</Text></Pressable>
      ))}</View>

      <Heading count={p.episodes.length}>Discussions</Heading>
      {timeline([p]).map(([day, eps]) => (
        <View key={day}><Text style={s.day}>{dayLabel(day)}</Text>
          {eps.map(({ e }) => <Episode key={e.start + e.title} e={e} color={p.color} reading={reading} />)}</View>
      ))}
    </>
  );
}

function Todo({ data, ticks, open }) {
  if (!data.projects.length) return <Text style={s.empty}>{NOTHING}</Text>;
  const sections = agenda(data.projects, (p, t) => ticks.open(taskKey(p, t)));
  return (
    <>
      {!sections.length && <Text style={s.empty}>Tout est fait.</Text>}
      {sections.map(({ title, items }) => (
        <View key={title}>
          <Heading count={items.length}>{title}</Heading>
          {items.map(({ t, p }) => <Task key={taskKey(p, t)} t={t} p={p} ticks={ticks} open={open} />)}
        </View>
      ))}
      <Finished items={data.projects.flatMap((p) => finishedOf(p, ticks)).sort((a, b) => (b.t.date ?? '9').localeCompare(a.t.date ?? '9'))} ticks={ticks} />
    </>
  );
}

// Every day with speech, or with a discussion in the dashboard, latest first.
function Days({ data, api, pairing, query, setQuery, reading }) {
  const { open } = reading;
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
                <Episode key={p.id + e.start + e.title} e={e} color={p.color} projectName={p.name} reading={reading} />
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

function Person({ data, name, reading }) {
  const { open } = reading;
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
      {x.awaited.map(({ t, p }) => <Item key={p.id + t.what} text={t.what} p={p} {...dates(t)} source={t.source} open={open} />)}
      <Heading count={x.episodes.length}>Échanges</Heading>
      {x.episodes.map(({ e, p }) => <View key={e.date + e.start + e.title}><Text style={s.day}>{dayLabel(e.date)}</Text><Episode e={e} color={p.color} projectName={p.name} reading={reading} /></View>)}
    </>
  );
}

const TITLES = { projects: 'Projets', todo: 'À faire', activity: 'Journées', people: 'Personnes' };

const places = new Map(); // where each tab was scrolled to, kept when the recorder replaces this screen

// `trail`: pages opened from the tab (a project, a person, a day), last one on screen. A day covers the page it
// was opened from, which stays as it was.
export default function Dashboard({ tab, trail, setTrail, store, pairing, onPair, onAi }) {
  const { data, done, toggle, seen, markSeen, error, loading, load } = store;
  const paired = !!pairing;
  const [query, setQuery] = useState('');
  const [words, setWords] = useState('');
  const [pulled, setPulled] = useState(false);
  const api = useApi(pairing, 'days');
  const ticks = useTicks(done, toggle);
  const scroll = useRef(null);
  const day = trail.at(-1)?.day ? trail.at(-1) : null;
  const under = day ? trail.slice(0, -1) : trail;
  const page = under.at(-1);
  const project = useMemo(() => data?.projects.find((p) => p.id === page?.project), [data, page]);
  // A day covers the search field without removing it: the keyboard would stay over the text.
  const open = (next) => { Keyboard.dismiss(); setTrail([...trail, next]); };
  const reading = { me: api.data?.me, known: new Set((api.data?.days ?? []).map((d) => d.day)), open };

  // A new page starts at the top; going back, or to another tab, returns to where it was. Tapping the active
  // tab gives a new empty trail: to the top.
  const place = `${pairing ? accountId(pairing) : ''}|${tab}|${under.length}`;
  const at = useRef(null); // { place, tab } on screen
  const returning = useRef(false);
  const wanted = useRef(null); // the page can still be too short when it is asked to scroll: again once it has grown
  const back = () => { returning.current = true; setTrail(trail.slice(0, -1)); };
  useLayoutEffect(() => {
    const was = at.current, returned = returning.current;
    at.current = { place, tab };
    returning.current = false;
    if (was?.place === place && (day || returned)) return; // a day was opened or closed over the page
    const y = !was || was.tab !== tab || returned ? places.get(place) ?? 0 : 0;
    places.set(place, y);
    wanted.current = y || null;
    scroll.current?.scrollTo({ y, animated: false });
  }, [tab, trail]);
  const onGrown = () => { if (wanted.current) scroll.current?.scrollTo({ y: wanted.current, animated: false }); };
  const onScroll = ({ nativeEvent: { contentOffset: { y } } }) => {
    places.set(at.current.place, y);
    if (Math.abs(y - wanted.current) < 1) wanted.current = null;
  };
  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      if (!trail.length) return false;
      back();
      return true;
    });
    return () => sub.remove();
  }, [trail, setTrail]);

  // The board moved: there may be a new day to read.
  const updated = useRef(data?.updated);
  useEffect(() => { if (updated.current !== data?.updated) { updated.current = data?.updated; api.load(); } }, [data?.updated]);
  useEffect(() => { if (!api.loading) setPulled(false); }, [api.loading]);

  return (
    <View style={s.flex}>
      <ScrollView ref={scroll} style={s.flex} contentContainerStyle={s.content} keyboardShouldPersistTaps="handled"
        onScroll={onScroll} onMomentumScrollEnd={onScroll} scrollEventThrottle={16} onContentSizeChange={onGrown} onScrollBeginDrag={() => { wanted.current = null; }}
        accessibilityElementsHidden={!!day} importantForAccessibility={day ? 'no-hide-descendants' : 'auto'}
        refreshControl={<RefreshControl refreshing={(loading && !!data) || (pulled && api.loading)} onRefresh={() => { setPulled(true); load(); api.load(); }} tintColor={C.dim} colors={[C.accent]} progressBackgroundColor={C.raised} />}>
        {page ? (
          <Pressable onPress={back} style={s.back} accessibilityRole="button"><Text style={s.link}>‹ Retour</Text></Pressable>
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
          <Days data={data} api={api} pairing={pairing} query={words} setQuery={setWords} reading={reading} />
        ) : !data ? (
          <View style={s.welcome}>
            <Text style={s.lead}>{!paired ? 'Relie BigBro à ton PC pour voir tes projets, tes tâches et tes discussions.' : loading ? 'Chargement…' : error}</Text>
            {!loading && <Pressable onPress={paired ? load : onPair} style={s.primary} accessibilityRole="button"><Text style={s.primaryText}>{paired ? 'Réessayer' : 'Relier un PC'}</Text></Pressable>}
          </View>
        ) : page ? (
          project ? <Project key={project.id} p={project} ticks={ticks} reading={reading} /> : <Person key={page.person} data={data} name={page.person} reading={reading} />
        ) : (
          <>
            {tab === 'projects' && (
              <>
                <TextInput value={query} onChangeText={setQuery} placeholder="Chercher un projet, une personne, un mot"
                  placeholderTextColor={C.dim} style={s.search} clearButtonMode="while-editing" autoCorrect={false} accessibilityLabel="Chercher" />
                {!query.trim() && <Morning data={data} seen={seen} markSeen={markSeen} ticks={ticks} open={open} />}
                <Projects data={data} done={done} query={query} open={open} />
                {!!data.updated && <Text style={s.updated}>À jour des discussions du {shortDate(data.updated.slice(0, 10))}, {data.updated.slice(11, 16)}</Text>}
              </>
            )}
            {tab === 'todo' && <Todo data={data} ticks={ticks} open={open} />}
            {tab === 'people' && <People data={data} open={open} />}
          </>
        )}
      </ScrollView>
      {day && <View style={s.over} accessibilityViewIsModal><Day key={day.day + (day.from ?? '')} pairing={pairing} date={day.day} from={day.from} onBack={back} /></View>}
      {ticks.fresh.length > 0 && (
        <View style={s.bar}>
          <Text style={[s.body, s.flex]}>{ticks.fresh.length > 1 ? `${ticks.fresh.length} tâches faites` : 'C’est fait'}</Text>
          <Pressable onPress={ticks.undo} style={({ pressed }) => [s.undo, pressed && s.pressed]} accessibilityRole="button"><Text style={s.link}>Annuler</Text></Pressable>
        </View>
      )}
    </View>
  );
}

// Spacing: 4, 8, 12, 16, 24, 32. Text: the four sizes of T.
const s = StyleSheet.create({
  flex: { flex: 1 },
  content: { paddingTop: 16, paddingHorizontal: 20, paddingBottom: 88 }, // the undo bar never hides the end
  over: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0, backgroundColor: C.bg },
  bar: { position: 'absolute', left: 12, right: 12, bottom: 12, flexDirection: 'row', alignItems: 'center', paddingLeft: 16, borderRadius: 12, backgroundColor: C.line2 },
  undo: { minHeight: 48, justifyContent: 'center', paddingHorizontal: 16 },
  title: { ...T.title, color: C.text, flexShrink: 1 },
  gapBelow: { marginBottom: 12 },
  line: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  back: { alignSelf: 'flex-start', minHeight: 44, justifyContent: 'center', paddingRight: 16, marginBottom: 4 },
  link: { ...T.body, color: C.link, fontWeight: '500' },
  textButton: { alignSelf: 'flex-start', minHeight: 44, justifyContent: 'center' },
  search: { minHeight: 44, borderRadius: 10, backgroundColor: C.raised, color: C.text, fontSize: T.body.fontSize, paddingHorizontal: 16, paddingVertical: 8 },
  project: { paddingVertical: 12, gap: 4, borderBottomWidth: StyleSheet.hairlineWidth, borderColor: C.line2 },
  pressed: { opacity: 0.6 },
  touched: { backgroundColor: C.raised, borderRadius: 8 },
  projectName: { ...T.body, flex: 1, color: C.text, fontWeight: '600' },
  state: { ...T.small, color: C.soft },
  pill: { borderRadius: 6, paddingHorizontal: 8, paddingVertical: 2 },
  pillText: { ...T.small, fontWeight: '600' },
  stack: { flexDirection: 'row', alignItems: 'center' },
  avatar: { alignItems: 'center', justifyContent: 'center' },
  overlap: { marginLeft: -4, borderWidth: 1.5, borderColor: C.bg, width: 23, height: 23, borderRadius: 12 },
  more: { ...T.small, color: C.dim, marginLeft: 4 },
  lead: { ...T.body, color: C.text },
  blocker: { marginBottom: 12, padding: 16, borderRadius: 12, backgroundColor: '#2a1515', gap: 4 },
  blockerTitle: { ...T.small, color: C.red, fontWeight: '600' },
  heading: { ...T.head, color: C.text, marginTop: 24, marginBottom: 4 },
  flat: { marginTop: 0, marginBottom: 0 },
  newHead: { marginTop: 12 },
  others: { ...T.small, color: C.dim, marginLeft: 34 },
  count: { color: C.dim, fontWeight: '400' },
  body: { ...T.body, color: C.soft },
  strong: { ...T.body, color: C.text, fontWeight: '600' },
  meta: { ...T.small, color: C.dim },
  late: { color: C.red },
  item: { flexDirection: 'row', gap: 12, paddingTop: 8, minHeight: 44 },
  under: { flexDirection: 'row', columnGap: 12 },
  wrap: { flexWrap: 'wrap' },
  facts: { flexDirection: 'row', alignItems: 'center', gap: 8, flexShrink: 1, alignSelf: 'flex-start', paddingTop: 2, paddingBottom: 8 },
  from: { flexShrink: 1 },
  source: { minWidth: 44, minHeight: 44, marginTop: -8, paddingTop: 10 }, // the target is larger than the text, mostly below it
  sourceText: { ...T.small, color: C.link, fontWeight: '500' },
  box: { width: 22, height: 22, borderRadius: 6, borderWidth: 1.5, borderColor: C.box, alignItems: 'center', justifyContent: 'center' },
  boxOn: { backgroundColor: C.accent, borderColor: C.accent },
  tick: { color: '#fff', fontSize: 14, fontWeight: '700', lineHeight: 17 },
  struck: { color: C.dim, textDecorationLine: 'line-through' },
  waiting: { flexDirection: 'row', gap: 12 },
  face: { marginTop: 7 },
  decision: { borderLeftWidth: 3, paddingLeft: 12, paddingTop: 0, marginVertical: 8 },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 44, paddingHorizontal: 16, borderRadius: 22, backgroundColor: C.raised },
  chipText: { ...T.small, color: C.soft },
  day: { ...T.small, color: C.dim, fontWeight: '500', marginTop: 16, marginBottom: 4 },
  episode: { flexDirection: 'row', gap: 12, paddingVertical: 8 },
  time: { ...T.small, color: C.dim, minWidth: 40, fontVariant: ['tabular-nums'] },
  rail: { width: 3, borderRadius: 2 },
  talk: { minHeight: 44 },
  blocking: { ...T.small, color: C.red },
  opened: { marginTop: 8, gap: 8 },
  quote: { backgroundColor: C.raised, borderRadius: 12, padding: 12 },
  person: { flexDirection: 'row', alignItems: 'center', gap: 12, paddingVertical: 12 },
  stale: { ...T.small, color: C.amber, marginBottom: 12 },
  updated: { ...T.small, color: C.dim, marginTop: 16, textAlign: 'center' },
  empty: { ...T.body, color: C.dim, marginTop: 24 },
  connect: { backgroundColor: C.raised, borderRadius: 12, padding: 16, gap: 4, marginBottom: 12 },
  welcome: { marginTop: 16, gap: 24 },
  primary: { backgroundColor: C.accent, borderRadius: 12, paddingVertical: 16, alignItems: 'center' },
  primaryText: { ...T.body, color: '#fff', fontWeight: '600' },
});
