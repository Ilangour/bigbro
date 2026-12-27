// The days: a search over everything that was said, the discussions of the dashboard if there is one,
// and the full text of each day. Read from the PC (/api, see rag/app_api.py); days already opened stay
// in the phone's cache, which the system does not back up.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AccessibilityInfo, BackHandler, FlatList, Keyboard, Platform, Pressable, StyleSheet, Text, TextInput, useWindowDimensions, View } from 'react-native';
import { File } from 'expo-file-system';
import { accountDir, cacheDir, eraseDir, partsIn, queueDir } from './account';
import { accountId, basicAuth, dayLabel, NO_PC, speakerName, spoken } from './logic';
import {
  answerTo, asksSomething, bestLine, daysIn, locate, markedText, momentsOf, nameOf, peopleIn, pieces, proofOf, questionFile, showsWho, wordsOf,
} from './search';
import { bornOn, coverLabel, isAmber, lengths, missingOf, onPhone, rowsOf, seconds, stripOf, summedUpTo, talksOf, withPhone } from './story';
import { C, SELECTION, T } from './theme';

const cached = (pairing, path) => new File(cacheDir(pairing), `api-${path.replace(/[^a-z0-9-]/g, '_')}.json`);
const readCache = (pairing, path) => { try { const f = cached(pairing, path); return f.exists ? JSON.parse(f.textSync()) : null; } catch { return null; } };

// Erasures of each account. An answer asked before one, or before the PC knows of it, can hold the erased words: not kept.
const erasures = new Map();
const mayKeep = (pairing, before) => { try { return erasures.get(accountId(pairing)) === before && !eraseDir(pairing).list().length; } catch { return false; } };
export function forgetDays(pairing, days) {
  const id = accountId(pairing);
  erasures.set(id, (erasures.get(id) ?? 0) + 1);
  for (const path of ['days', ...days.map((d) => `day/${d}`)]) try { const f = cached(pairing, path); if (f.exists) f.delete(); } catch { /* the rest is erased all the same */ }
}

export async function ask(pairing, path, { keep = true } = {}) {
  // The address of a guest ends with their folder: /api is at the top.
  const base = pairing.url.match(/^https?:\/\/[^/]+/)[0];
  const before = erasures.get(accountId(pairing));
  const keeps = keep && mayKeep(pairing, before);
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), 30000);
  try {
    const r = await fetch(`${base}/api/${path}`, { headers: { Authorization: basicAuth(pairing.user, pairing.password) }, signal: abort.signal });
    if (!r.ok) throw new Error(r.status === 401 ? 'Identifiant refusé : relie à nouveau ton PC.' : r.status === 404 ? 'Le PC doit être mis à jour pour montrer les textes.' : `Le PC ne répond pas correctement (${r.status}).`);
    const text = await r.text();
    const d = JSON.parse(text);
    if (keeps && mayKeep(pairing, before)) try { cached(pairing, path).writeSync(text); } catch { /* phone full: shown all the same */ }
    return d;
  } catch (e) {
    throw /PC/.test(e.message) ? e : new Error(NO_PC);
  } finally {
    clearTimeout(timer);
  }
}

const queued = (pairing) => partsIn(queueDir(pairing));

// The answer of the PC, without calling lost a part that waits in the queue of this account.
function notLost(pairing, path, data) {
  if (!data || !/^days?\b/.test(path)) return data;
  const names = queued(pairing); // once for the whole list
  if (!names.length) return data;
  if (path !== 'days') return { ...data, cover: withPhone(data.cover, names, data.date, readCache(pairing, 'days')?.upload_problems) };
  const all = (days) => days?.map((d) => ({ ...d, cover: withPhone(d.cover, names, d.day, data.upload_problems) }));
  return { ...data, days: all(data.days), silent_days: all(data.silent_days) };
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
  const data = useMemo(() => notLost(pairing, path, state.data), [pairing, path, state.data]);
  return { ...state, data, load };
}

// A search field. Android has no clearButtonMode: the cross is drawn here. The field keeps the value it opened with, as
// one sent back at each letter loses some: it is emptied through `field`, a ref.
// Its style must not depend on `query`: a change of layout makes Android write the first value back over the emptied field.
export function SearchBox({ field, query, setQuery, label, style }) {
  const start = useRef(query).current;
  const cross = Platform.OS === 'android' && !!query;
  return (
    <View>
      <TextInput ref={field} defaultValue={start} onChangeText={setQuery} placeholder={label} placeholderTextColor={C.dim} style={[s.search, style, Platform.OS === 'android' && s.besideCross]}
        clearButtonMode="while-editing" returnKeyType="search" autoCorrect={false} cursorColor={C.text} selectionColor={SELECTION} accessibilityLabel={label} />
      {cross && (
        <Pressable onPress={() => { field.current?.clear(); setQuery(''); }} style={s.cross} accessibilityRole="button" accessibilityLabel="Effacer la recherche">
          {({ pressed }) => <Text style={[s.crossText, pressed && s.crossOn]}>✕</Text>}
        </Pressable>
      )}
    </View>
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
    const words = wordsOf([data.searched ?? state.q, ...(data.also ?? [])].join(' ')); // also: a name as it was heard
    return momentsOf(data).map((m) => ({ m, line: bestLine(m, words) })).filter((x) => x.line)
      .map(({ m, line }) => ({ m, line, parts: pieces(line.text, words) }));
  }, [data]);
  useEffect(() => { // each finished search gives a new `data`. A period alone shows its days instead
    const n = moments.length;
    if (data && (n || !data.period || data.searched !== '')) AccessibilityInfo.announceForAccessibility(n ? `${n} passage${n > 1 ? 's trouvés' : ' trouvé'}` : 'Rien trouvé');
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
          {state.q === q && !loading && !!data.passages?.length && asksSomething(data.searched ?? q) && (
            <Answer key={`${q}|${off}`} pairing={pairing} question={q} data={data} open={open} />
          )}
          {data.period && data.searched === '' ? <PeriodDays pairing={pairing} period={data.period} open={open} />
            : !moments.length && !error && (
              <View>
                <Text style={s.meta}>Rien trouvé pour « {data.period ? data.searched : state.q} »{data.period ? `, ${data.period.label[0].toLowerCase()}${data.period.label.slice(1).replace(/\.$/, '')}` : ''}.</Text>
                {period && <Action label="Chercher sans la date" onPress={() => setEverywhere({ q })} />}
              </View>
            )}
          {moments.map(({ m, line, parts }) => (
            <Moment key={m.file + m.start} m={m} line={line} parts={parts} me={data.me} names={data.names} open={open} />
          ))}
        </View>
      )}
    </View>
  );
}

function Moment({ m, line, parts, me, names, open }) {
  const day = line.start.slice(0, 10), people = peopleIn(m.speakers, me, names);
  return (
    <Pressable onPress={() => open({ day, from: line.start.slice(11), find: line.text })} style={({ pressed }) => [s.result, pressed && s.faded]} accessibilityRole="button">
      <Text style={s.when}>{dayLabel(day)}, {line.start.slice(11, 16)}</Text>
      {!!people && <Text style={s.meta} numberOfLines={1}>{people}</Text>}
      <Text style={s.body} numberOfLines={3}>
        {showsWho(line.who, m.speakers) && `${nameOf(line.who, me, names)} : `}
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

// Seen, but said by the element around it.
const SILENT = { accessibilityElementsHidden: true, importantForAccessibility: 'no-hide-descendants' };

// What was recorded, from the first to the last hour, on one line; then a sentence for each kind of missing part.
function Cover({ cover, faint, silent }) {
  const { fontScale } = useWindowDimensions();
  const strip = useMemo(() => stripOf(cover), [cover]);
  if (!strip) return null;
  const half = 24 * fontScale;
  return (
    <View {...(silent ? SILENT : { accessible: true, accessibilityLabel: coverLabel(cover, faint) })} style={s.cover}>
      <View style={s.strip}>
        {strip.parts.map(({ state, size }, i) => <View key={i} style={[{ flexGrow: size, flexBasis: 0 }, s[state], isAmber(state) && s.seen]} />)}
      </View>
      <View style={s.hours}>
        <Text style={s.meta}>{strip.from}</Text>
        {strip.hour && fontScale < 1.6 && <Text style={[s.meta, s.hour, { left: `${strip.hour.at * 100}%`, width: 2 * half, marginLeft: -half }]}>{strip.hour.text}</Text>}
        <Text style={s.meta}>{strip.to}</Text>
      </View>
      {missingOf(cover).map(({ state, text }) => <Text key={state} style={isAmber(state) ? s.amber : s.meta}>{text}</Text>)}
    </View>
  );
}

// Not a heading: it has a ground, as the TextButton of Dashboard.js.
const Action = ({ label, onPress }) => <Pressable onPress={onPress} style={({ pressed }) => [s.action, pressed && s.actionOn]} accessibilityRole="button"><Text style={s.actionText}>{label}</Text></Pressable>;

// A button when there is something to open, plain text otherwise.
const Row = ({ onPress, style, children, ...rest }) => (onPress
  ? <Pressable onPress={onPress} style={({ pressed }) => [style, pressed && s.faded]} accessibilityRole="button" {...rest}>{children}</Pressable>
  : <View style={style} accessible {...rest}>{children}</View>);

// `info`: the day as the PC lists it. A silent day (silent_days) opens nothing; an older PC only gives the speech.
export function DayHead({ day, info, open }) {
  const facts = info && lengths(info), told = facts || info?.cover?.length, reads = info?.speech_seconds > 0;
  const label = told && [`${dayLabel(day)}${facts ? `, ${facts}` : ''}.`, coverLabel(info.cover), reads && 'Lire.'].filter(Boolean).join(' ');
  return (
    <Row onPress={reads ? () => open({ day }) : undefined} style={s.dayBlock} accessibilityLabel={label || undefined} {...(!info && { accessibilityRole: 'header' })}>
      <View style={s.dayHead}>
        <Text style={s.day}>{dayLabel(day)}</Text>
        {reads && <Text style={s.link}>{told ? 'Lire ›' : `${spoken(info.speech_seconds)}, lire ›`}</Text>}
      </View>
      {!!facts && <Text style={s.meta}>{facts}</Text>}
      {!!told && <Cover cover={info.cover} silent />}
    </Row>
  );
}

// What was decided, or is to do, since that day: a tap opens the sentence. `now`: what replaced it.
const Born = ({ title, items, go }) => items.length > 0 && (
  <>
    <Text style={s.heading} accessibilityRole="header">{title}</Text>
    {items.map(({ text, source, now }, i) => {
      const said = source?.date && source?.time;
      return (
        <Row key={i} onPress={said ? () => go(source) : undefined} style={s.entry} accessibilityHint={said ? 'Ouvre la phrase' : undefined}>
          <Text style={s.item}>{text}</Text>
          {said && <Text style={s.meta}>{source.time.slice(0, 5)} ›</Text>}
          {!!now && <Text style={s.meta} numberOfLines={2}>Changé depuis : {now}</Text>}
        </Row>
      );
    })}
  </>
);

const LEAD = 90; // characters kept before a sentence deep in what someone was saying: it must be on the screen
const shortened = (before) => (before.length > LEAD + 30 ? `… ${before.slice(before.indexOf(' ', before.length - LEAD) + 1)}` : before);

// Where the page starts: { first: row, marks: [{ i, a, b }] of the sentence, opened: turn to show when there is none }.
function startOf(rows, turns, talks, place) {
  const none = { first: 0, marks: [], opened: -1 };
  if (!place || !rows.length) return none;
  const rowOf = (test) => Math.max(0, rows.findIndex(test));
  if (place.talk) return { ...none, first: rowOf((r) => r.talk?.id === place.talk) };
  const at = seconds(place.from), marks = locate(turns, place.from, place.find);
  const talk = !marks.length && talks.find((x) => seconds(x.e.start) === at);
  if (talk) return { ...none, first: rowOf((r) => r.talk === talk) };
  const opened = marks.length ? marks[0].i : Math.max(0, turns.findLastIndex((t) => seconds(t[0]) <= at));
  const first = rowOf((r) => r.i === opened);
  return { first: rows[first - 1]?.kind === 'talk' ? first - 1 : first, marks, opened: marks.length ? -1 : opened };
}

// A day: what was recorded, its discussions, what came out of it, then the full text. Opened `from` a time, or on
// a sentence (`find`), the list starts there: the height of far rows is unknown, a jump could land elsewhere.
export function Day({ pairing, date, from, find, board, open, onBack }) {
  const { data, error, loading, load } = useApi(pairing, `day/${date}`);
  const [place, setPlace] = useState(from ? { from, find } : null); // or { talk }; `inside`: reached from this page
  const turns = data?.turns ?? [];
  const listed = useMemo(() => readCache(pairing, 'days')?.days?.find((d) => d.day === date), [data]);
  const waiting = useMemo(() => (data?.cover?.length ? null : onPhone(queued(pairing), date)), [data]); // else the cover says it
  const talks = useMemo(() => talksOf(board, date), [board, date]);
  const { decided, todo } = useMemo(() => bornOn(board, date), [board, date]);
  const rows = useMemo(() => rowsOf(turns, { ...data, talks }), [data, talks]);
  const { first, marks, opened } = useMemo(() => startOf(rows, turns, talks, place), [rows, place]);
  const shown = useMemo(() => rows.slice(first), [rows, first]);
  const summed = summedUpTo(board, date, turns);

  // Back from a discussion or a sentence, the page is where it was left.
  const reached = useRef(0);
  const offset = useMemo(() => ({ x: 0, y: place ? 0 : reached.current }), [place]);
  const back = place?.inside ? () => setPlace(null) : onBack;
  useEffect(() => { // added after the one of the dashboard, so called first
    if (!place?.inside) return undefined;
    const sub = BackHandler.addEventListener('hardwareBackPress', () => { setPlace(null); return true; });
    return () => sub.remove();
  }, [place]);
  const go = (source) => (source.date === date ? setPlace({ from: source.time, find: source.text, inside: true })
    : open?.({ day: source.date, from: source.time, find: source.text }));

  const facts = data && lengths({ ...data, speech_seconds: listed?.speech_seconds });
  const summary = rows.length > 0 && (
    <>
      {talks.length > 0 && <Text style={s.heading} accessibilityRole="header">Discussions</Text>}
      {talks.map(({ id, e, hours }) => {
        const others = (e.people ?? []).filter((n) => n.toLowerCase() !== data.me).map((n) => speakerName(n));
        return (
          <Row key={id} onPress={() => setPlace({ talk: id, inside: true })} style={s.entry}>
            <Text style={s.strong}>{e.title}</Text>
            <Text style={s.meta}>{hours}{others.length > 0 && `, avec ${others.join(', ')}`}</Text>
          </Row>
        );
      })}
      <Born title="Décidé" items={decided} go={go} />
      <Born title="À faire" items={todo} go={go} />
      {summed && <Text style={s.note}>Résumé jusqu’à {summed}.{['missing', 'refused'].includes(board.ai) ? '' : ' La suite arrive.'}</Text>}
      {talks.length > 0 && <Text style={s.note}>Tout n’est pas résumé : les bavardages et le privé restent seulement dans le texte.</Text>}
      {talks.length + decided.length + todo.length > 0 && <Text style={s.heading} accessibilityRole="header">Tout le texte</Text>}
    </>
  );
  return (
    <FlatList key={place ? place.talk ?? `${place.from}${place.find ?? ''}` : 'day'} data={shown} keyExtractor={(row, i) => `${row.kind}${row.i ?? `-${first + i}`}`}
      contentContainerStyle={s.content} refreshing={loading && !!data} onRefresh={load} initialNumToRender={20}
      contentOffset={offset} scrollEventThrottle={16} onScroll={(e) => { if (!place) reached.current = e.nativeEvent.contentOffset.y; }}
      ListHeaderComponent={
        <View>
          <Pressable onPress={back} style={s.back} accessibilityRole="button"><Text style={s.link}>‹ Retour</Text></Pressable>
          <Text style={s.title} accessibilityRole="header">{dayLabel(date)}</Text>
          {error && <Text style={s.warn}>{error}</Text>}
          {place ? <Action label="Voir toute la journée" onPress={() => setPlace(null)} /> : (
            <>
              {!!facts && <Text style={s.meta}>{facts}</Text>}
              <Cover cover={data?.cover} faint={data?.faint} />
              {waiting && <Text style={s.amber}>{waiting}</Text>}
              {summary}
            </>
          )}
          <Text style={s.meta}>Texte automatique : des mots et des noms peuvent être faux.</Text>
        </View>
      }
      ListEmptyComponent={!error && <Text style={s.nothing}>{loading ? 'Chargement…' : 'Aucune parole ce jour-là.'}</Text>}
      renderItem={({ item, index }) => {
        if (item.kind === 'gap') return <Text style={[isAmber(item.state) ? s.amber : s.meta, s.gap]}>{item.text}</Text>;
        if (item.kind === 'talk') return <View style={s.talk}><Text style={s.head} accessibilityRole="header">{item.talk.e.title}</Text><Text style={s.meta}>{item.talk.hours}</Text></View>;
        const [time, who, text] = item.turn, mark = marks.find((x) => x.i === item.i), name = nameOf(who, data.me, data.names);
        return (
          <View style={[s.turn, (mark || item.i === opened) && s.opened]}>
            <Text style={s.meta}><Text style={name === 'Toi' ? s.me : s.who}>{name}</Text>  {time.slice(0, 5)}</Text>
            <Text style={s.body} selectable>
              {mark ? <>{index < 2 ? shortened(text.slice(0, mark.a)) : text.slice(0, mark.a)}<Text style={s.mark}>{text.slice(mark.a, mark.b)}</Text>{text.slice(mark.b)}</> : text}
            </Text>
          </View>
        );
      }} />
  );
}

// --- "Répondre à ma question" ----------------------------------------------------------------
const ANSWER_MS = 60000;
const NO_REPLY = 'Ton PC n’a pas répondu. Il doit être allumé et à jour.';
const REFUSALS = {
  missing: 'Aucune IA n’est branchée. Branche la tienne dans Profil, Mon IA.',
  refused: 'Ton IA refuse : clé invalide ou plus de crédit.',
  limit: 'Ton IA a atteint sa limite pour le moment. Réessaie plus tard.',
  failed: 'Ton IA n’a pas réussi à répondre. Réessaie.',
};

// A file in the folder of the account on the PC. Without an answer: status null.
async function folder(pairing, method, name, { body, ms = 10000 } = {}) {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), ms);
  try {
    const r = await fetch(pairing.url + name, {
      method, body, signal: abort.signal, headers: { Authorization: basicAuth(pairing.user, pairing.password), 'Cache-Control': 'no-cache' },
    });
    return { ok: r.ok, status: r.status, text: r.ok && method === 'GET' ? await r.text() : '' };
  } catch {
    return { ok: false, status: null, text: '' };
  } finally {
    clearTimeout(timer);
  }
}

// Nothing of a question stays on the PC once it is over. The next question waits for that: it would be erased too.
let cleaned = Promise.resolve();
const clean = (pairing) => { cleaned = cleaned.then(() => Promise.all(['question.json', 'answer.json'].map((name) => folder(pairing, 'DELETE', name)))); };

// The PC gives the passages to the AI of the person, which answers with the lines that prove it.
// Only on request, and never kept on the phone. Unmounted (new query, other account): cancelled.
function Answer({ pairing, question, data, open }) {
  const [state, setState] = useState({}); // { waiting } | { note } | { none } | { text, sources }
  const asked = new File(accountDir(pairing), 'asked');
  const [used, setUsed] = useState(() => asked.exists);
  const running = useRef(null); // the id of the question under way
  const stop = () => { if (running.current) clean(pairing); running.current = null; };
  useEffect(() => stop, []);

  const send = async () => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`, mine = () => running.current === id;
    Keyboard.dismiss();
    running.current = id;
    setState({ waiting: true });
    if (!used) { asked.writeSync(''); setUsed(true); }
    await cleaned;
    if (!mine()) return;
    const until = Date.now() + ANSWER_MS;
    const put = await folder(pairing, 'PUT', 'question.json', { body: questionFile(id, question, data) });
    let answer = put.ok ? null : { note: put.status === 401 ? 'Identifiant refusé : relie à nouveau ton PC.' : NO_REPLY };
    while (mine() && !answer) {
      await new Promise((r) => setTimeout(r, 1000));
      const got = mine() ? await folder(pairing, 'GET', 'answer.json', { ms: Math.max(1000, until - Date.now()) }) : {};
      answer = (got.ok && answerTo(id, got.text)) || (Date.now() > until ? { note: NO_REPLY } : null);
    }
    if (!mine()) return;
    stop();
    setState(answer.error ? { note: REFUSALS[answer.error] ?? REFUSALS.failed }
      : { ...answer, sources: answer.sources?.map((x) => ({ ...x, said: proofOf(answer, x) })) });
  };

  const { waiting, note, none, text, sources } = state;
  const marked = text ? markedText(state) : [];
  return (
    <View style={s.answer} accessibilityLiveRegion="polite">
      {waiting && <Text style={s.item}>Ton IA lit ces passages…</Text>}
      {note && <Text style={s.amber}>{note}</Text>}
      {none && <Text style={s.item}>Je ne l’ai pas trouvé dans tes enregistrements.</Text>}
      {text && (
        <>
          <Text style={s.lead} selectable accessibilityLabel={marked.map((x) => x.text ?? ` (source ${x.n})`).join('')}>
            {marked.map((x, i) => x.text ?? <Text key={i} style={s.number}> [{x.n}]</Text>)}
          </Text>
          {sources.map(({ n, start, who, said }) => (
            <Row key={n} onPress={() => open({ day: start.slice(0, 10), from: start.slice(11), find: said })} style={s.source} accessibilityHint="Ouvre la phrase">
              <Text style={s.meta}><Text style={s.number}>[{n}]</Text> {nameOf(who, data.me, data.names)}, {dayLabel(start.slice(0, 10)).toLowerCase()}, {start.slice(11, 16)}</Text>
              <Text style={s.item} numberOfLines={3}>{said}</Text>
            </Row>
          ))}
          <Text style={s.meta}>Réponse automatique : vérifie la phrase.</Text>
        </>
      )}
      {!waiting && !none && !text && (
        <>
          <Row onPress={send} style={s.button}><Text style={s.link}>{note ? 'Réessayer' : 'Répondre à ma question'}</Text></Row>
          {!used && <Text style={s.meta}>Ta question et ces passages partent chez ton IA.</Text>}
        </>
      )}
    </View>
  );
}

const s = StyleSheet.create({
  content: { paddingTop: 16, paddingHorizontal: 20, paddingBottom: 40 },
  title: { ...T.title, color: C.text, marginBottom: 4 },
  heading: { ...T.head, color: C.text, marginTop: 20, marginBottom: 4 },
  head: { ...T.head, color: C.text },
  back: { alignSelf: 'flex-start', minHeight: 44, justifyContent: 'center', paddingRight: 16 },
  link: { ...T.body, color: C.text, fontWeight: '600' },
  search: { minHeight: 44, paddingVertical: 9, borderRadius: 10, borderWidth: 1, borderColor: C.box, backgroundColor: C.raised, color: C.text, fontSize: T.body.fontSize, paddingHorizontal: 13 },
  besideCross: { paddingRight: 44 },
  cross: { position: 'absolute', top: 0, bottom: 0, right: 0, width: 44, alignItems: 'center', justifyContent: 'center' },
  crossText: { ...T.body, color: C.soft },
  crossOn: { color: C.dim },
  result: { paddingVertical: 14, gap: 4, borderBottomWidth: StyleSheet.hairlineWidth, borderColor: C.line2 },
  when: { ...T.body, color: C.text, fontWeight: '600' },
  hit: { color: C.text, fontWeight: '600' },
  action: { alignSelf: 'flex-start', minHeight: 44, justifyContent: 'center', marginVertical: 8, paddingHorizontal: 16, borderRadius: 22, backgroundColor: C.raised },
  actionOn: { backgroundColor: C.line3 },
  actionText: { ...T.small, color: C.soft },
  chip: { flexDirection: 'row', alignItems: 'center', alignSelf: 'flex-start', maxWidth: '100%', marginVertical: 6, borderRadius: 10, backgroundColor: C.raised, paddingLeft: 14 },
  chipText: { ...T.body, color: C.text, fontWeight: '500', flexShrink: 1 },
  chipOff: { minWidth: 44, minHeight: 44, alignItems: 'center', justifyContent: 'center' },
  chipCross: { ...T.small, color: C.dim },
  dayBlock: { marginTop: 14, minHeight: 44, justifyContent: 'center' },
  dayHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', gap: 12 },
  day: { ...T.head, color: C.text, flexShrink: 1 },
  cover: { marginTop: 8, marginBottom: 4 },
  strip: { flexDirection: 'row', height: 12 },
  // The states of the strip. Nothing for 'off': it stays empty.
  voice: { backgroundColor: C.soft },
  quiet: { backgroundColor: C.line3 },
  missing: { backgroundColor: C.amber },
  failed: { backgroundColor: C.amber },
  empty: { backgroundColor: C.amber },
  waiting: { borderWidth: 1.5, borderColor: C.amber },
  phone: { borderWidth: 1.5, borderColor: C.amber },
  seen: { minWidth: 4 },
  hours: { flexDirection: 'row', justifyContent: 'space-between', marginTop: 2 },
  hour: { position: 'absolute', textAlign: 'center' },
  entry: { minHeight: 44, paddingVertical: 6, justifyContent: 'center' },
  strong: { ...T.body, color: C.text, fontWeight: '600' },
  item: { ...T.body, color: C.soft },
  lead: { ...T.body, color: C.text },
  note: { ...T.small, color: C.dim, marginTop: 12 },
  gap: { paddingVertical: 12 },
  talk: { marginTop: 20, paddingBottom: 4 },
  turn: { paddingVertical: 10, gap: 2 },
  opened: { marginLeft: -12, paddingLeft: 10, borderLeftWidth: 2, borderColor: C.text },
  mark: { color: C.text, fontWeight: '600', backgroundColor: C.line2 },
  who: { color: C.soft, fontWeight: '600' },
  me: { color: C.text, fontWeight: '600' },
  body: { ...T.body, color: C.soft, lineHeight: 24 },
  meta: { ...T.small, color: C.dim },
  amber: { ...T.small, color: C.amber },
  warn: { ...T.small, color: C.amber, marginVertical: 8 },
  nothing: { ...T.body, color: C.dim, marginTop: 24 },
  answer: { marginTop: 8, marginBottom: 4, gap: 8 },
  number: { color: C.dim, fontWeight: '600' },
  source: { minHeight: 44, justifyContent: 'center', borderLeftWidth: 2, borderColor: C.line3, paddingLeft: 12, paddingVertical: 4 },
  button: { alignSelf: 'flex-start', minHeight: 44, justifyContent: 'center', borderWidth: 1, borderColor: C.box, borderRadius: 10, paddingHorizontal: 16, paddingVertical: 8 },
  faded: { opacity: 0.6 },
});
