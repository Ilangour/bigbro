// The dashboard: projects, to-dos, activity, people. Reads dashboard.json, written on the PC next
// to the inbox; the last copy received stays on the phone, so it also opens without the network.
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  AccessibilityInfo, Animated, AppState, BackHandler, Image, Keyboard, Linking, Platform, Pressable, RefreshControl, ScrollView, StyleSheet, Text, TextInput, useWindowDimensions, View,
} from 'react-native';
import { Directory, File } from 'expo-file-system';
import { accountDir } from './account';
import { applyActs, editAct, fromTicks, nameAct, newActs, stateAct, toSend, unheard } from './actions';
import {
  accountId, agenda, awaitedFrom, basicAuth, dayLabel, daysTo, dueChoices, dueLabel, dueShort, matches, news, NO_PC, openMark, outcome, peopleOf, saidLabel, shortDate, snapshot, speakerName, timeline, typedDay, uploadUrl,
} from './logic';
import { tagOf, unchanged } from './kept';
import { Day, DayHead, Results, SearchBox, useApi } from './Days';
import { C, HEALTH, SELECTION, T } from './theme';

const LIVE_MS = 60 * 1000; // the PC updates the dashboard as the day goes
const UNDO_MS = 6000, UNDO_READER_MS = 20000; // time to undo a tick; longer with a screen reader
const boardFile = (p) => new File(accountDir(p), 'dashboard.json');
const ticksFile = (p) => new File(accountDir(p), 'done.json'); // of the versions that kept the ticks here only
const lastFile = (p) => new File(accountDir(p), 'last-act.json'); // the hour of the last decision; there once those ticks are taken
const seenFile = (p) => new File(accountDir(p), 'seen.json');
const readJson = (f, fallback) => { try { return f.exists ? JSON.parse(f.textSync()) : fallback; } catch { return fallback; } };

// The decisions of the person, one file each, kept until the board of the PC has heard them (see actions.js).
const actsDir = (p) => { const dir = new Directory(accountDir(p), 'acts'); dir.create({ intermediates: true, idempotent: true }); return dir; };
const actFile = (p, a) => new File(actsDir(p), `act-${a.id}.json`);
const readActs = (p) => actsDir(p).list().filter((f) => f instanceof File).map((f) => readJson(f, null)).filter((a) => a?.id && a.at);
function writeActs(p, list) {
  const acts = newActs(list, readJson(lastFile(p), null));
  for (const a of acts) actFile(p, a).writeSync(JSON.stringify(a));
  if (acts.length) lastFile(p).writeSync(JSON.stringify(acts.at(-1).at));
  return acts;
}

// Sent once per launch: the PC may have it and not have read it yet.
const accepted = new Set(), sending = new Set();
async function sendActs(p, shown) { // shown(): is p still the account shown? Reading its folder would bring it back once it has left
  const id = accountId(p);
  if (sending.has(id)) return; // it reads the folder again before it ends
  sending.add(id);
  try {
    for (let acts; (acts = toSend(readActs(p), accepted)).length;) {
      for (const a of acts) {
        const abort = new AbortController();
        const timer = setTimeout(() => abort.abort(), 15000);
        try {
          const r = await fetch(uploadUrl(p.url, `act-${a.id}.json`), {
            method: 'PUT', body: JSON.stringify(a), signal: abort.signal,
            headers: { Authorization: basicAuth(p.user, p.password), 'Content-Type': 'application/json' },
          });
          if (!outcome(r.status).done) return; // in order, or not at all: at the next load
          accepted.add(a.id);
          if (!shown()) return;
        } finally { clearTimeout(timer); }
      }
    }
  } catch { // PC unreachable: at the next load
  } finally { sending.delete(id); }
}

export function useDashboard(pairing) {
  // What is shown carries the account it belongs to: after a change of account, nothing of the previous one
  // is shown, not even an answer that arrives late.
  const id = pairing && accountId(pairing);
  // `etag`: of the board shown, once it is also saved on the phone.
  const [state, setState] = useState({ id: null, data: null, acts: [], seen: null, error: null });
  const latest = useRef(state), current = useRef(id);
  latest.current = state;
  current.current = id;
  const { data, acts, seen, error } = state.id === id ? state : { data: null, acts: [], seen: null, error: null };
  const [loading, setLoading] = useState(false);
  const send = () => sendActs(pairing, () => current.current === id);

  const load = useCallback(async (quiet) => {
    if (!pairing) return;
    const setError = (error) => setState((s) => (s.id === id && s.error !== error ? { ...s, error } : s));
    if (quiet !== true) setLoading(true); // no spinner when it refreshes by itself
    send();
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), 15000);
    try {
      const known = tagOf(latest.current, id);
      const r = await fetch(`${pairing.url}dashboard.json`, {
        headers: { Authorization: basicAuth(pairing.user, pairing.password), 'Cache-Control': 'no-cache', ...(known && { 'If-None-Match': known }) },
        signal: abort.signal,
      });
      const etag = r.headers.get('etag');
      if (unchanged(r.status, etag, known)) { setError(null); return; }
      if (r.status === 401) throw new Error('Identifiant refusé : rescanne le QR du PC.');
      if (!r.ok && r.status !== 404) throw new Error(`Le PC a répondu ${r.status}.`);
      const text = r.ok ? await r.text() : '{"updated":"","projects":[],"none":true}'; // 404: nothing on the PC fills it, as far as we know
      const d = JSON.parse(text);
      if (current.current !== id) return; // another account since: writing would bring back the folder of one that left
      let saved = r.ok;
      try {
        boardFile(pairing).writeSync(text);
        const waiting = new Set(unheard(d, readActs(pairing)).map((a) => a.id)); // after the board: a cut in between loses nothing
        for (const f of actsDir(pairing).list()) if (d.heard?.length && !waiting.has(f.name.slice(4, -5))) f.delete();
      } catch { saved = false; } // phone full: shown all the same, the decisions stay on the phone, and the next load reads everything
      setState((s) => (s.id === id ? { ...s, data: d, acts: unheard(d, s.acts), error: null, etag: saved ? etag : null } : s));
    } catch (e) {
      setError(/^(Le PC|Identifiant)/.test(e.message) ? e.message : NO_PC);
    } finally {
      clearTimeout(timer);
      setLoading(false);
    }
  }, [pairing]);

  useEffect(() => {
    if (pairing) setState((s) => (s.id === id ? s : { id, data: readJson(boardFile(pairing), null), acts: readActs(pairing), seen: readJson(seenFile(pairing), null), error: null }));
    load();
    const sub = AppState.addEventListener('change', (st) => { if (st === 'active') load(); });
    const live = setInterval(() => { if (AppState.currentState === 'active') load(true); }, LIVE_MS);
    return () => { sub.remove(); clearInterval(live); };
  }, [load]);

  // Writes what the person decides, shows it, sends it. Returns the decisions, or null if they could not be kept.
  const act = (list) => {
    if (!pairing || state.id !== id) return null;
    try {
      const acts = writeActs(pairing, list);
      setState((s) => (s.id === id ? { ...s, acts: [...s.acts, ...acts] } : s));
      send();
      return acts;
    } catch {
      setState((s) => (s.id === id ? { ...s, error: 'Ton choix n’a pas pu être gardé. Vérifie la place libre sur ce téléphone.' } : s));
      return null;
    }
  };
  // The ticks kept on the phone only, sent once.
  useEffect(() => { if (data?.projects.length && !lastFile(pairing).exists && act(fromTicks(readJson(ticksFile(pairing), {}), data))?.length === 0) try { lastFile(pairing).writeSync('null'); } catch { /* phone full: at the next launch */ } }, [data]);

  // "Tout est vu". The first board ever received counts as seen: otherwise all of it would be new.
  const setSeen = (now) => {
    setState((s) => (s.id === id ? { ...s, seen: now } : s));
    try { seenFile(pairing).writeSync(JSON.stringify(now)); } catch { /* phone full: until the app is closed */ }
  };
  const markSeen = () => setSeen(snapshot(applyActs(data, acts)));
  // "Remettre": back among the open tasks, where it is not news.
  const putBack = (p, t) => { if (act([stateAct(p, t, 'open')]) && seen) setSeen({ ...seen, entries: [...seen.entries, openMark(p, t)] }); };
  useEffect(() => { if (data && !seen) markSeen(); }, [data, seen]);
  // The same object as long as nothing changed: App.js does not draw the board again. `load` changes with `pairing`.
  return useMemo(() => ({ id, data, acts, act, putBack, seen, markSeen, error, loading, load }), [state, loading, load]);
}

const rowKey = (p, t) => `${p.id}|${t.id ?? ''}|${t.was ?? t.what}`;
// Corrections being typed, by account and rowKey: a new board can move the row, which is then mounted again. Only what the
// person touched: { what, day, other }, then the last field that had the keyboard, `field`, and its `name`.
const drafts = new Map();
const draftKey = (id, p, t) => `${id}|${rowKey(p, t)}`;

const phone = { still: false, reader: false }; // reduced motion, screen reader

// A decision is saved at once, but its row stays, struck through, as long as it can be undone from the bar.
// `fresh`: what was decided since the bar is up; those rows leave together.
function useTicks({ id, act, putBack, data }) {
  const [fresh, setFresh] = useState([]);
  const now = useRef([]); // two ticks can come before the next render
  const timer = useRef(null);
  const fade = useRef(new Animated.Value(1)).current;

  useEffect(() => {
    const still = (on) => { phone.still = on; }, reader = (on) => { phone.reader = on; };
    AccessibilityInfo.isReduceMotionEnabled().then(still);
    AccessibilityInfo.isScreenReaderEnabled().then(reader);
    const subs = [AccessibilityInfo.addEventListener('reduceMotionChanged', still), AccessibilityInfo.addEventListener('screenReaderChanged', reader)];
    return () => { clearTimeout(timer.current); subs.forEach((x) => x.remove()); };
  }, []);

  const show = (list) => {
    now.current = list;
    setFresh(list);
  };
  const keep = (list) => {
    clearTimeout(timer.current);
    fade.stopAnimation();
    fade.setValue(1);
    show(list);
    if (!list.length) return;
    timer.current = setTimeout(() => {
      if (phone.still) show([]);
      else Animated.timing(fade, { toValue: 0, duration: 200, useNativeDriver: true }).start(({ finished }) => finished && show([]));
    }, phone.reader ? UNDO_READER_MS : UNDO_MS);
  };
  const decide = (p, t, to) => {
    const key = rowKey(p, t);
    const again = now.current.some((x) => x.key === key);
    const made = act([stateAct(p, t, again ? 'open' : to)]);
    if (!made) return;
    if (again) { keep(now.current.filter((x) => x.key !== key)); return; }
    keep([...now.current, { key, p, t, to, id: made[0].id }]);
    AccessibilityInfo.announceForAccessibility(`${to === 'done' ? 'C’est fait' : 'Écarté'}. Le bouton Annuler est en bas de l’écran.`);
  };
  const undo = () => {
    if (!act(now.current.map(({ p, t }) => stateAct(p, t, 'open')))) return;
    keep([]);
    AccessibilityInfo.announceForAccessibility('Annulé.');
  };
  // Only if the PC understands it: an older one would take the correction, say so, and lose it.
  const correct = data?.can?.includes('edit') && ((change) => {
    if (!act([change])) return false;
    AccessibilityInfo.announceForAccessibility('Corrigé.');
    return true;
  });
  return { id, fresh, fade, decide, undo, putBack, correct, of: (p, t) => fresh.find((x) => x.key === rowKey(p, t))?.to };
}

const undoLabel = (fresh) => {
  const n = fresh.length, done = fresh.filter((x) => x.to === 'done').length;
  if (done === n) return n > 1 ? `${n} tâches faites` : 'C’est fait';
  return done ? `${n} changements` : n > 1 ? `${n} tâches écartées` : 'Écarté';
};

const hue = (name) => [...name].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7);

function Avatar({ name, size = 24, overlap }) {
  const h = hue(name);
  return (
    <View {...SILENT} style={[s.avatar, { width: size, height: size, borderRadius: size / 2, backgroundColor: `hsl(${h}, 26%, 24%)` }, overlap && s.overlap]}>
      <Text style={{ color: `hsl(${h}, 50%, 82%)`, fontSize: size * 0.42, fontWeight: '600' }}>{name[0].toUpperCase()}</Text>
    </View>
  );
}

const Health = ({ value }) => (
  <View style={[s.pill, { backgroundColor: `${HEALTH[value].color}22` }]}>
    <Text style={[s.pillText, { color: HEALTH[value].color }]}>{HEALTH[value].label}</Text>
  </View>
);

// The same answer to a finger everywhere: a lighter ground, at once. `on`: for what already has a ground.
const Tap = ({ style, on, children, ...rest }) => (
  <Pressable accessibilityRole="button" style={({ pressed }) => [style, on && pressed && s.touchedOn]} {...rest}>
    {({ pressed }) => <>{pressed && !on && <View style={s.touched} />}{children}</>}
  </Pressable>
);
// A ground, or it would pass for a heading; not where a chevron already tells that it leads to another page.
const TextButton = ({ label, style, ...rest }) => {
  const chevron = /^‹|›$/.test(label);
  return <Tap on={!chevron} style={[!chevron && s.chip, s.textButton, style]} {...rest}><Text style={chevron ? s.link : s.chipText}>{label}</Text></Tap>;
};

const Dot = ({ color, size = 8 }) => <View style={{ width: size, height: size, borderRadius: size / 2, backgroundColor: color }} />;

// Seen, but left to the element that covers them: a screen reader reads one element, not each text.
const SILENT = { pointerEvents: 'none', accessibilityElementsHidden: true, importantForAccessibility: 'no-hide-descendants' };

function Box({ checked }) {
  const grow = useRef(new Animated.Value(1)).current;
  useLayoutEffect(() => {
    if (!checked || phone.still) return;
    grow.setValue(0.8);
    Animated.timing(grow, { toValue: 1, duration: 120, useNativeDriver: true }).start();
  }, [checked]);
  return <View {...SILENT} style={[s.box, checked && s.boxOn]}>{checked && <Animated.Text style={[s.tick, { transform: [{ scale: grow }] }]}>✓</Animated.Text>}</View>;
}

// What was said, a link to these words.
function Said({ text, source, open, style }) {
  const { fontScale } = useWindowDimensions();
  const size = 12 * Math.min(fontScale, 1.6);
  return (
    <Tap onPress={() => open({ day: source.date, from: source.time, find: source.text })} style={[s.source, style]} accessibilityRole="link" accessibilityLabel={`${text}, lire ce qui a été dit`}>
      <Image source={require('./assets/icons/quote-on.png')} style={[{ width: size, height: size }, middle(size, fontScale)]} tintColor={C.dim} fadeDuration={0} {...SILENT} />
      <Text style={[s.meta, s.shrink]}>{text}</Text>
    </Tap>
  );
}
const middle = (size, fontScale) => ({ marginTop: Math.max(0, (T.small.lineHeight * fontScale - size) / 2) }); // of the first line
const canRead = (source) => !!(source?.date && source.time);

// What a decision replaced.
function Earlier({ b, open }) {
  const text = `${saidLabel(b, b.lean ? 'Avant, dit' : 'Avant, décidé')} : ${b.text}`;
  return canRead(b.source) ? <Said text={text} source={b.source} open={open} style={s.earlier} /> : <Text style={[s.meta, s.earlierText]}>{text}</Text>;
}

// A task, an awaited item, a decision. First line: its text, and alone at the right when it is due. Second line: where
// it comes from (project, `kind`), and at the right when it was said, a link to these words: two dates that never look alike.
// The row and the link are two separate targets, side by side for a screen reader. `more`: opens the other choices;
// `edit(close)`: what takes the place of the row to correct it, `draft`: its key in `drafts`.
function Item({ text, p, kind, due, said, source, open, onPress, role = 'button', lead, checked, struck, lines, wrap, more, edit, draft, right, spoken, style }) {
  const [choosing, setChoosing] = useState(false);
  const [editing, setEditing] = useState(drafts.has(draft));
  const { fontScale } = useWindowDimensions();
  const large = fontScale > 1.15; // then everything is stacked
  const whole = large || wrap; // the second line is never cut
  const below = large || due?.long; // the due date
  const quiet = onPress ? SILENT : {};
  const when = due && <View {...quiet} style={!below && s.due}><Text style={[s.dueText, due.late && s.late, below && s.stacked]} accessibilityLabel={due.spoken}>{due.text}</Text></View>;
  const facts = (p || kind) && (
    <View {...quiet} style={[s.facts, !large && s.flex]}>
      {p && <View style={[s.dot, middle(8, fontScale)]}><Dot color={p.color} /></View>}
      <Text style={[s.meta, s.shrink]} numberOfLines={whole ? undefined : 1}>{(whole ? [p?.name, kind] : [p?.name ?? kind]).filter(Boolean).join(', ')}</Text>
      {p && kind && !whole && <Text style={s.meta}>, {kind}</Text>}
    </View>
  );
  if (editing && edit && !struck) return edit(() => { drafts.delete(draft); setEditing(false); });
  return (
    <Animated.View style={style}>
      <View style={s.item}>
        {onPress && (
          <Pressable onPress={onPress} style={({ pressed }) => pressed ? s.touched : s.target} accessibilityRole={role}
            accessibilityState={role === 'checkbox' ? { checked: !!checked } : undefined} accessibilityLabel={[text, p?.name, kind, due?.spoken, spoken].filter(Boolean).join(', ')} />
        )}
        {lead}
        <View style={s.flex} pointerEvents="box-none">
          <View style={s.top} pointerEvents="box-none">
            <View {...quiet} style={s.flex}><Text style={[s.itemText, struck && s.struck]} numberOfLines={lines}>{text}</Text></View>
            {!below && when}
          </View>
          {below && when}
          <View style={large ? s.stack : [s.under, right && s.level]} pointerEvents="box-none">
            {facts}
            {right ? <View>{right}</View> : (canRead(source) ? <Said text={said} source={source} open={open} /> : !!said && <View {...quiet} style={s.unlinked}><Text style={s.meta}>{said}</Text></View>)}
          </View>
        </View>
        {more && struck && <View style={s.more} />}
        {more && !struck && (
          <Pressable onPress={() => setChoosing(!choosing)} style={({ pressed }) => [s.more, pressed && s.moreOn]} accessibilityRole="button"
            accessibilityLabel={`Autres choix pour ${text}`} accessibilityState={{ expanded: choosing }}>
            {[0, 1, 2].map((i) => <View key={i} style={s.moreDot} />)}
          </Pressable>
        )}
      </View>
      {choosing && more && !struck && (
        <View style={s.choices}>
          {[['done', 'C’est fait'], ['refused', 'Pas pour moi']].map(([to, label]) => (
            <Tap key={to} on onPress={() => { setChoosing(false); more(to); }} style={s.chip}><Text style={s.chipText}>{label}</Text></Tap>
          ))}
          {edit && <Tap on onPress={() => { setChoosing(false); drafts.set(draft, {}); setEditing(true); }} style={s.chip}><Text style={s.chipText}>Corriger</Text></Tap>}
        </View>
      )}
    </Animated.View>
  );
}

// The words and the due date of a task, in the place of its row. The fields keep the value they opened with: a value
// sent back at each letter loses some.
function Correct({ t, p, draft, save, onClose }) {
  const { fontScale } = useWindowDimensions();
  const soon = dueChoices(), dated = daysTo(t.due_on) !== null, far = dated && !soon.some(([d]) => d === t.due_on);
  const [touched, setTouched] = useState(() => drafts.get(draft) ?? {});
  const touch = (x) => { if (drafts.has(draft)) { drafts.set(draft, { ...drafts.get(draft), ...x }); setTouched(drafts.get(draft)); } }; // else just closed
  const farDay = far ? t.due_on.split('-').slice(1).reverse().join('/') : '';
  const { what: typed = t.what, other = farDay } = touched;
  const day = 'day' in touched ? touched.day : dated && !far ? t.due_on : t.due && !dated ? undefined : null; // undefined: the words of the PC, "mardi"
  const start = useRef({ what: typed, other, goesOn: touched.field && touched.field === TextInput.State.currentlyFocusedInput() && touched.name }).current; // the row moved while typing
  const field = useRef(null);
  const typing = (name) => ({ defaultValue: start[name], onChangeText: (x) => touch({ [name]: x }), autoFocus: start.goesOn === name, onFocus: () => touch({ name, field: TextInput.State.currentlyFocusedInput() }) });
  const due = !other.trim() ? day : other === farDay ? t.due_on : typedDay(other); // the date of the field first
  const wrong = !!other.trim() && !due;
  const change = wrong || !typed.trim() ? null : editAct(p, t, typed, due);
  const choose = (d) => { touch({ day: d, other: '' }); field.current?.clear(); };
  const choices = [...(t.due && !dated ? [[undefined, t.due]] : []), [null, 'Sans date'], ...soon];
  return (
    <View style={s.correct}>
      <TextInput {...typing('what')} style={s.search} multiline submitBehavior="blurAndSubmit" returnKeyType="done" maxLength={300}
        cursorColor={C.text} selectionColor={SELECTION} accessibilityLabel="Ce qu’il y a à faire" />
      <Text style={s.meta}>Pour quand ?</Text>
      <View style={s.chips} accessibilityRole="radiogroup">
        {choices.map(([d, label]) => {
          const on = !other.trim() && d === day;
          return <Tap key={String(d)} on onPress={() => choose(d)} style={[s.chip, on && s.chipOn]} accessibilityRole="radio" accessibilityState={{ checked: on }}><Text style={[s.chipText, on && s.chipTextOn]}>{label}</Text></Tap>;
        })}
      </View>
      {/* The field is wide enough for its hint and a whole date: one that changes width at the first letter loses it. */}
      <View style={s.otherDay}>
        <Text style={s.meta}>Autre date</Text>
        <TextInput ref={field} {...typing('other')} placeholder="ex. 12/01" placeholderTextColor={C.dim} selectTextOnFocus={start.goesOn !== 'other'} style={[s.search, { minWidth: 140 * Math.max(1, fontScale / 1.3) }]} keyboardType="numbers-and-punctuation" maxLength={10}
          autoCorrect={false} returnKeyType="done" cursorColor={C.text} selectionColor={SELECTION} accessibilityLabel="Autre date, le jour puis le mois" />
        <Text style={[s.meta, s.shrink, wrong && s.wrong]} accessibilityLiveRegion="polite">{due && other.trim() ? dueLabel(due) : wrong && other.trim().length > 4 ? 'Cette date n’existe pas.' : ''}</Text>
      </View>
      <View style={s.line}>
        <Pressable disabled={!change} onPress={() => { Keyboard.dismiss(); if (save(change)) onClose(); }} style={({ pressed }) => [s.save, pressed && s.primaryOn, !change && s.saveOff]}
          accessibilityRole="button" accessibilityState={{ disabled: !change }}><Text style={[s.primaryText, !change && s.off]}>Enregistrer</Text></Pressable>
        <TextButton label="Annuler" onPress={() => { Keyboard.dismiss(); onClose(); }} style={s.cancel} />
      </View>
    </View>
  );
}

// A task to do, or awaited from someone (`face`: shown in place of the box). `within`: on the page of its project,
// which is not named again. `today`: the section already says it is due today.
function Task({ t, p, ticks, open, within, today, face }) {
  const to = ticks.of(p, t), due = dueShort(t), awaited = !!t.from, draft = draftKey(ticks.id, p, t);
  return (
    <Item text={t.what} p={within ? undefined : p} due={today && !due?.late ? null : due} said={saidLabel(t)} source={t.source} open={open}
      lead={awaited ? face && <View style={s.face}><Avatar name={t.from} size={24} /></View> : <Box checked={to === 'done'} />}
      kind={awaited && face ? awaitedFrom(t) : undefined} spoken={today && !due?.late ? 'aujourd’hui' : undefined}
      role={awaited ? undefined : 'checkbox'} checked={to === 'done'} struck={!!to} onPress={awaited ? undefined : () => ticks.decide(p, t, 'done')}
      more={(choice) => ticks.decide(p, t, choice)} draft={draft} edit={ticks.correct ? (close) => <Correct t={t} p={p} draft={draft} save={ticks.correct} onClose={close} /> : undefined} style={to && { opacity: ticks.fade }} />
  );
}

const PutBack = ({ p, t, ticks }) => (
  <TextButton label="Remettre" onPress={() => ticks.putBack(p, t)} style={s.putBack} accessibilityLabel={`Remettre ${t.what}`} />
);

// What left the lists, done or refused. items: [{ t, p }], the latest first; `older`: how many the PC keeps to itself
function Gone({ items, older, label, verb, ticks, within }) {
  const [shown, setShown] = useState(false);
  if (!items.length) return null;
  return (
    <>
      <TextButton label={`${shown ? 'Masquer' : 'Voir'} ${label} (${items.length + older})`} onPress={() => setShown(!shown)} style={s.gone} accessibilityState={{ expanded: shown }} />
      {shown && items.map(({ t, p }, i) => ( // the finished tasks of older PCs have only a text and a date: they stay
        <Item key={rowKey(p, t) + i} text={t.what} struck p={within ? undefined : p} kind={saidLabel({ date: t.date }, verb)}
          right={t.since && <PutBack p={p} t={t} ticks={ticks} />} />
      ))}
      {shown && older > 0 && <Text style={[s.meta, s.rest]}>Les plus anciens restent sur ton PC.</Text>}
    </>
  );
}
const goneOf = (projects, list) => projects.flatMap((p) => p[list].map((t) => ({ t, p }))).sort((a, b) => (b.t.at ?? b.t.date).localeCompare(a.t.at ?? a.t.date));
const olderOf = (projects, list) => projects.reduce((n, p) => n + (p.older?.[list] ?? 0), 0);
const GoneLists = ({ projects, ticks, within }) => (
  <>
    <Gone items={goneOf(projects, 'done')} older={olderOf(projects, 'done')} label="ce qui est fini" verb="fini" ticks={ticks} within={within} />
    <Gone items={goneOf(projects, 'refused')} older={olderOf(projects, 'refused')} label="ce qui est écarté" verb="écarté" ticks={ticks} within={within} />
  </>
);

// `reading`: { me, known (days with a text), open }
function Episode({ e, color, projectName, reading }) {
  const [shown, setShown] = useState(false);
  const { me, known, open } = reading;
  return (
    <View style={s.episode}>
      <View style={[s.rail, { backgroundColor: color }]} />
      <View style={s.flex}>
        <Tap onPress={() => setShown(!shown)} style={s.talk} accessibilityState={{ expanded: shown }}>
          <Text style={[s.meta, s.time]}>{e.start} à {e.end}{projectName ? `, ${projectName}` : ''}</Text>
          <Text style={s.strong}>{e.title}</Text>
          <Text style={s.meta}>{e.kind}{e.people.length ? ` avec ${e.people.join(', ')}` : ''}</Text>
          {e.block && <Text style={s.blocking}>Point bloquant</Text>}
        </Tap>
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
              <TextButton label="Lire le texte complet ›" onPress={() => open({ day: e.date, from: `${e.start}:00` })} />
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

const HELP = 'https://github.com/Ilangour/bigbro#live-dashboard';
const Nothing = ({ data }) => (data.none ? (
  <View style={s.welcome}>
    <Text style={s.lead}>Tes textes arrivent dans Journées. Les projets et les tâches demandent une étape de plus sur ton PC.</Text>
    <Pressable onPress={() => Linking.openURL(HELP).catch(() => {})} style={({ pressed }) => [s.primary, pressed && s.primaryOn]} accessibilityRole="link"><Text style={s.primaryText}>Voir comment faire</Text></Pressable>
  </View>
) : <Text style={s.empty}>Rien encore. Enregistre ta journée : cette page se remplit toute seule, au fil des discussions.</Text>);

// What matters in the morning, above the projects: what is due, and what is new since "Tout est vu".
function Morning({ data, seen, markSeen, ticks, open }) {
  const [all, setAll] = useState(false);
  const due = agenda(data.projects, () => true).filter((x) => x.items[0].days <= 0 && x.items[0].days !== null).flatMap((x) => x.items);
  const today = due.slice(0, 3), others = due.length - today.length;
  const above = new Set(today.map(({ t }) => t));
  const fresh = news(data, seen).filter(({ p, x }) => !above.has(x) && !ticks.of(p, x));
  const few = Math.min(5, 6 - today.length); // both blocks fit on one screen
  const room = all || fresh.length === few + 1 ? fresh.length : few; // a link instead of a single line saves nothing
  return (
    <>
      {today.length > 0 && <Heading>Pour aujourd’hui</Heading>}
      {today.map(({ t, p }) => <Task key={rowKey(p, t)} t={t} p={p} ticks={ticks} open={open} today />)}
      {others > 0 && <Text style={[s.meta, s.rest]}>et {others} autre{others > 1 ? 's' : ''} dans À faire</Text>}
      {fresh.length > 0 && (
        <View style={[s.line, s.newHead]}>
          <Text style={[s.heading, s.flex, s.flat]} accessibilityRole="header">Du nouveau</Text>
          <TextButton label="Tout est vu" onPress={() => { setAll(false); markSeen(); }} />
        </View>
      )}
      {fresh.slice(0, room).map(({ p, x, kind, text, mark }) => (
        x.by === 'ai' ? ( // closed by the AI: it can be wrong
          <Item key={mark} text={text} lines={2} p={p} kind={kind[0].toLowerCase() + kind.slice(1)} wrap right={<PutBack p={p} t={x} ticks={ticks} />} onPress={() => open({ project: p.id })} />
        ) : (
          <Item key={mark} text={text} lines={2} p={p} kind={kind[0].toLowerCase() + kind.slice(1)} said={x.source && saidLabel(x)} source={x.source} open={open} onPress={() => open({ project: p.id })} />
        )
      ))}
      {fresh.length > room && (
        <TextButton label={`Voir les ${fresh.length} nouveautés`} onPress={() => setAll(true)} />
      )}
      {(today.length > 0 || fresh.length > 0) && <Heading>Tous les projets</Heading>}
    </>
  );
}

function Projects({ data, ticks, query, open }) {
  if (!data.projects.length) return <Nothing data={data} />;
  const shown = data.projects.filter((p) => matches(p, query));
  if (!shown.length) return <Text style={s.empty}>Aucun projet ne correspond à « {query} ».</Text>;
  return shown.map((p) => {
    const todo = p.mine.filter((t) => !ticks.of(p, t)).length, awaited = p.theirs.filter((t) => !ticks.of(p, t)).length;
    const { people } = p;
    const summary = (p.health === 'off' && p.blocker) || p.state; // empty for "Autre" at first
    const figures = [todo && `${todo} à faire`, awaited && `${awaited} attendu${awaited > 1 ? 's' : ''}`].filter(Boolean).join(', ');
    return (
      <Tap key={p.id} onPress={() => open({ project: p.id })} style={s.project}>
        <View style={s.line}>
          <Dot color={p.color} size={10} />
          <Text style={s.projectName} numberOfLines={1}>{p.name}</Text>
          {p.health !== 'on' && <Health value={p.health} />}
        </View>
        {!!summary && <Text style={s.state} numberOfLines={2}>{summary}</Text>}
        <View style={s.line}>
          <Text style={[s.meta, s.flex]}>{figures || 'Rien en attente'}</Text>
          <View {...SILENT} style={s.faces}>{people.slice(0, 4).map((n, i) => <Avatar key={n} name={n} size={20} overlap={i > 0} />)}
            {people.length > 4 && <Text style={s.others}>+{people.length - 4}</Text>}</View>
        </View>
      </Tap>
    );
  });
}

// A long list opens on its latest items, the others on request. How many are shown is kept like the scroll position
// (`places`), and with it, or the page would come back too short.
const rooms = new Map();
const FIRST_ITEMS = 14, MORE_ITEMS = 30;
function useRoom(place, all) {
  const [room, setRoom] = useState(rooms.get(place) ?? FIRST_ITEMS);
  const more = () => { rooms.set(place, room + MORE_ITEMS); setRoom(room + MORE_ITEMS); };
  return [all.slice(0, room), (label) => all.length > room && <TextButton label={label} onPress={more} style={s.before} />];
}

function Project({ p, ticks, reading }) {
  const { open, place } = reading;
  const [latest, before] = useRoom(`${place}|${p.id}`, timeline([p]));
  const left = agenda([p], () => true).flatMap((x) => x.items);
  const stuck = p.health === 'off' && p.blocker; // said once, by the block
  return (
    <>
      <View style={[s.line, s.gapBelow]}><Dot color={p.color} size={14} /><Text style={s.title} accessibilityRole="header">{p.name}</Text></View>
      {p.health !== 'on' && !stuck && <View style={[s.line, s.gapBelow]}><Health value={p.health} /></View>}
      {p.blocker && <View style={s.blocker}><Text style={s.blockerTitle}>{stuck ? 'Bloqué' : 'Bloquant'}</Text><Text style={s.lead}>{p.blocker}</Text></View>}
      {!!p.state && <Text style={p.blocker ? s.body : s.lead}>{p.state}</Text>}

      <Heading count={left.length}>À faire par toi</Heading>
      {!left.length && <Text style={s.meta}>Rien en attente de ton côté.</Text>}
      {left.map(({ t }) => <Task key={rowKey(p, t)} t={t} p={p} ticks={ticks} open={open} within />)}

      {p.theirs.length > 0 && <Heading count={p.theirs.length}>Attendu des autres</Heading>}
      {p.theirs.map((t) => <Task key={rowKey(p, t)} t={t} p={p} ticks={ticks} open={open} within face />)}
      <GoneLists projects={[p]} ticks={ticks} within />

      {p.decisions.length > 0 && <Heading count={p.decisions.length}>Décisions</Heading>}
      {p.decisions.map((d) => (
        <View key={d.date + d.text}>
          <Item text={d.text} said={saidLabel(d, d.lean ? 'pas encore tranché, dit' : 'décidé')} source={d.source} open={open} />
          {d.before?.map((b, i) => <Earlier key={i} b={b} open={open} />)}
        </View>
      ))}

      {p.people.length > 0 && <Heading>Personnes</Heading>}
      <View style={s.chips}>{p.people.map((n) => (
        <Tap key={n} on onPress={() => open({ person: n })} style={s.chip}><Avatar name={n} size={20} /><Text style={s.chipText}>{n}</Text></Tap>
      ))}</View>

      {p.episodes.length > 0 && <Heading count={p.episodes.length}>Discussions</Heading>}
      {latest.map(([day, eps]) => (
        <View key={day}><Text style={s.day}>{dayLabel(day)}</Text>
          {eps.map(({ e }) => <Episode key={e.start + e.title} e={e} color={p.color} reading={reading} />)}</View>
      ))}
      {before('Voir les discussions d’avant')}
    </>
  );
}

function Todo({ data, ticks, open }) {
  if (!data.projects.length) return <Nothing data={data} />;
  const sections = agenda(data.projects, () => true);
  return (
    <>
      {!sections.length && <Text style={s.empty}>Tout est fait.</Text>}
      {sections.map(({ title, items }) => (
        <View key={title}>
          <Heading count={items.length}>{title}</Heading>
          {items.map(({ t, p }) => <Task key={rowKey(p, t)} t={t} p={p} ticks={ticks} open={open} today={title === 'Aujourd’hui'} />)}
        </View>
      ))}
      <GoneLists projects={data.projects} ticks={ticks} />
    </>
  );
}

const FULL_DAYS = 3; // the latest days show their discussions, the others only how many there are

function Talks({ talks, folded, reading }) {
  const [shown, setShown] = useState(false);
  if (folded && !shown) return <TextButton label={`${talks.length} discussion${talks.length > 1 ? 's' : ''}`} onPress={() => setShown(true)} style={s.folded} accessibilityState={{ expanded: false }} />;
  return talks.map(({ e, p }) => <Episode key={p.id + e.start + e.title} e={e} color={p.color} projectName={p.name} reading={reading} />);
}

// Every day with speech, or with a discussion in the dashboard, latest first.
function Days({ data, api, pairing, field, query, setQuery, reading }) {
  const { open, place } = reading;
  const talks = new Map(data ? timeline(data.projects) : []);
  const spoken = new Map([...(api.data?.days ?? []), ...(api.data?.silent_days ?? [])].map((d) => [d.day, d]));
  const days = [...new Set([...talks.keys(), ...spoken.keys()])].sort().reverse();
  const [latest, before] = useRoom(place, days);
  return (
    <>
      <View style={s.searchDays}><SearchBox field={field} query={query} setQuery={setQuery} label="Chercher dans tout ce qui a été dit" /></View>
      {query.trim().length > 1 ? <Results pairing={pairing} query={query} open={open} /> : (
        <>
          {api.error && <Text style={s.stale}>{api.error}</Text>}
          {!days.length && !api.error && <Text style={s.empty}>{api.loading ? 'Chargement…' : 'Rien encore. Enregistre une minute : le texte arrive ici quelques minutes après.'}</Text>}
          {latest.map((day, i) => (
            <View key={day}>
              <DayHead day={day} info={spoken.get(day)} open={open} />
              {talks.has(day) && <Talks talks={talks.get(day)} folded={i >= FULL_DAYS} reading={reading} />}
            </View>
          ))}
          {before('Voir les jours d’avant')}
        </>
      )}
    </>
  );
}

const People = ({ data, open }) => !data.projects.length ? <Nothing data={data} /> : peopleOf(data.projects).map((x) => (
  <Tap key={x.name} onPress={() => open({ person: x.name })} style={s.person}>
    <Avatar name={x.name} size={40} />
    <View style={s.flex}><Text style={s.strong}>{x.name}</Text><Text style={s.meta} numberOfLines={1}>{x.projects.map((p) => p.name).join(', ')}</Text></View>
    {x.episodes.length > 0 && <Text style={s.meta}>{x.episodes.length} échange{x.episodes.length > 1 ? 's' : ''}</Text>}
  </Tap>
));

const sameName = (a, b) => a.toLowerCase() === b.toLowerCase();

// The name was misheard, or this is someone already known under another name. `rename(to)`.
function CorrectName({ name, others, rename }) {
  const [typed, setTyped] = useState(null); // null: closed
  const [asking, setAsking] = useState(null); // the known person it would become
  const start = useRef(name); // in the field when it opens. Fixed while typing: a value sent back at each letter loses some
  const next = (typed ?? '').trim().replace(/\s+/g, ' ');
  const save = () => {
    const known = others.find((n) => sameName(n, next));
    if (known) { Keyboard.dismiss(); start.current = next; setAsking(known); } else rename(next);
  };
  if (typed === null) return <TextButton label="Corriger le nom" onPress={() => { start.current = name; setTyped(name); }} style={s.apart} />;
  if (asking) {
    return (
      <View style={s.correct}>
        <Text style={s.lead} accessibilityLiveRegion="polite">{name} et {asking} sont la même personne ?</Text>
        <View style={s.chips}>
          <Tap on onPress={() => rename(asking)} style={s.chip}><Text style={s.chipText}>Oui, la même</Text></Tap>
          <Tap on onPress={() => setAsking(null)} style={s.chip}><Text style={s.chipText}>Non</Text></Tap>
        </View>
      </View>
    );
  }
  return (
    <View style={s.correct}>
      <TextInput defaultValue={start.current} onChangeText={setTyped} style={s.search} autoFocus autoCorrect={false} autoCapitalize="words" maxLength={60} returnKeyType="done"
        onSubmitEditing={() => next && next !== name && save()} cursorColor={C.text} selectionColor={SELECTION} accessibilityLabel={`Vrai nom de ${name}`} />
      <View style={s.chips}>
        <Tap on disabled={!next || next === name} onPress={save} style={s.chip} accessibilityState={{ disabled: !next || next === name }}><Text style={[s.chipText, (!next || next === name) && s.off]}>Enregistrer</Text></Tap>
        <Tap on onPress={() => setTyped(null)} style={s.chip}><Text style={s.chipText}>Annuler</Text></Tap>
      </View>
    </View>
  );
}

function Person({ data, name, ticks, act, rename, reading }) {
  const { open, place } = reading;
  const all = peopleOf(data.projects), x = all.find((q) => sameName(q.name, name));
  const [latest, before] = useRoom(`${place}|${name}`, x?.episodes ?? []);
  if (!x) return <Text style={s.empty}>Personne introuvable.</Text>;
  const heard = Object.keys(data.names).filter((n) => sameName(data.names[n], x.name));
  return (
    <>
      <View style={[s.line, s.gapBelow]}><Avatar name={x.name} size={48} /><Text style={s.title} accessibilityRole="header">{x.name}</Text></View>
      {heard.map((n) => (
        <View key={n} style={[s.line, s.apart]}>
          <Text style={[s.meta, s.shrink]}>Aussi entendu : {n}</Text>
          <TextButton label="Séparer" onPress={() => act([nameAct(n, null)])} accessibilityLabel={`Séparer ${n} de ${x.name}`} />
        </View>
      ))}
      {data.apart.filter(({ was }) => sameName(was, x.name)).map(({ heard: n }) => <Text key={n} style={s.meta}>{n} : à part dès que ton PC aura répondu.</Text>)}
      <CorrectName key={x.name} name={x.name} others={all.map((q) => q.name).filter((n) => !sameName(n, x.name))} rename={(to) => act([nameAct(x.name, to)]) && rename(to)} />
      <View style={s.chips}>{x.projects.map((p) => (
        <Tap key={p.id} on onPress={() => open({ project: p.id })} style={s.chip}><Dot color={p.color} /><Text style={s.chipText}>{p.name}</Text></Tap>
      ))}</View>
      <Heading>Ce que tu attends</Heading>
      {!x.awaited.length && <Text style={s.meta}>Rien pour le moment.</Text>}
      {x.awaited.map(({ t, p }) => <Task key={rowKey(p, t)} t={t} p={p} ticks={ticks} open={open} />)}
      {x.episodes.length > 0 && <Heading count={x.episodes.length}>Échanges</Heading>}
      {latest.map(({ e, p }, i) => <View key={e.date + e.start + e.title}>{e.date !== latest[i - 1]?.e.date && <Text style={s.day}>{dayLabel(e.date)}</Text>}<Episode e={e} color={p.color} projectName={p.name} reading={reading} /></View>)}
      {before('Voir les échanges d’avant')}
    </>
  );
}


const places = new Map(); // where each tab was scrolled to, kept when the recorder replaces this screen

// `trail`: pages opened from the tab (a project, a person, a day), last one on screen. A day covers the page it
// was opened from, which stays as it was. The title of a tab is drawn above, by App.js.
export default function Dashboard({ tab, trail, setTrail, store, pairing, onPair, onAi }) {
  const { id, act, acts, seen, markSeen, error, loading, load } = store;
  const paired = !!pairing;
  const [query, setQuery] = useState('');
  const [words, setWords] = useState('');
  const field = useRef(null); // of the search on screen
  const [pulled, setPulled] = useState(false);
  const api = useApi(pairing, 'days');
  const ticks = useTicks(store);
  // What the bar can still undo is not applied yet: its row stays in place.
  const data = useMemo(() => {
    const held = new Set(ticks.fresh.map((x) => x.id));
    return store.data && applyActs(store.data, acts.filter((a) => !held.has(a.id)));
  }, [store.data, acts, ticks.fresh]);
  useEffect(() => { // done, refused or gone from the board: nothing left to correct
    if (!data || data.none) return;
    const left = new Set(data.projects.flatMap((p) => [...p.mine, ...p.theirs].map((t) => draftKey(id, p, t))));
    for (const key of drafts.keys()) if (key.startsWith(`${id}|`) && !left.has(key)) drafts.delete(key);
  }, [data]);
  const scroll = useRef(null);
  const day = trail.at(-1)?.day ? trail.at(-1) : null;
  const under = day ? trail.slice(0, -1) : trail;
  const page = under.at(-1);
  const project = useMemo(() => data?.projects.find((p) => p.id === page?.project), [data, page]);
  // A day covers the search field without removing it: the keyboard would stay over the text.
  const open = (next) => { Keyboard.dismiss(); setTrail([...trail, next]); };
  const place = `${id}|${tab}|${under.length}`;
  const reading = { me: api.data?.me, known: new Set((api.data?.days ?? []).map((d) => d.day)), open, place };

  // A new page starts at the top; going back, or to another tab, returns to where it was. Tapping the active
  // tab gives a new empty trail: to the top.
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
  const toWanted = () => { if (wanted.current) scroll.current?.scrollTo({ y: wanted.current, animated: false }); };
  const onGrown = () => { toWanted(); requestAnimationFrame(toWanted); }; // Android can tell the new height before it accepts to scroll there
  const onScroll = ({ nativeEvent: { contentOffset: { y } } }) => {
    // The title leaves when a day opens: the page gets taller, and Android pulls its end down. Undone by onLayout at the return.
    if (day) { wanted.current = places.get(place); return; }
    places.set(at.current.place, y);
    if (Math.abs(y - wanted.current) < 1) wanted.current = null;
  };
  // Android draws the keyboard over the page (iOS: automaticallyAdjustKeyboardInsets): makes room under it, and brings
  // a field it would hide near the top, with what follows it.
  const [covered, setCovered] = useState(0);
  useEffect(() => {
    if (Platform.OS !== 'android') return undefined;
    const subs = [
      Keyboard.addListener('keyboardDidShow', ({ endCoordinates: { height, screenY } }) => {
        setCovered(height);
        TextInput.State.currentlyFocusedInput()?.measureInWindow((x, y, w, h) => {
          if (y + h < screenY - 24) return;
          wanted.current = (places.get(at.current.place) ?? 0) + y - 120;
          scroll.current?.scrollTo({ y: wanted.current }); // and again once the page has grown
        });
      }),
      Keyboard.addListener('keyboardDidHide', () => setCovered(0)),
    ];
    return () => subs.forEach((x) => x.remove());
  }, []);
  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      if (trail.length) { back(); return true; }
      const [typed, setTyped] = { activity: [words, setWords], projects: [query, setQuery] }[tab] ?? [];
      if (!typed) return false;
      field.current?.clear();
      setTyped('');
      scroll.current?.scrollTo({ y: 0, animated: false }); // the results could be scrolled far
      return true;
    });
    return () => sub.remove();
  }, [trail, setTrail, tab, words, query]);

  // The board moved: there may be a new day to read.
  const updated = useRef(data?.updated);
  useEffect(() => { if (updated.current !== data?.updated) { updated.current = data?.updated; api.load(); } }, [data?.updated]);
  useEffect(() => { if (!api.loading) setPulled(false); }, [api.loading]);

  return (
    <View style={s.flex}>
      <ScrollView ref={scroll} style={s.flex} contentContainerStyle={[s.content, page && s.page, covered > 0 && { paddingBottom: covered + 24 }]} keyboardShouldPersistTaps="handled" automaticallyAdjustKeyboardInsets
        onScroll={onScroll} onMomentumScrollEnd={onScroll} scrollEventThrottle={16} onContentSizeChange={onGrown} onLayout={onGrown} onScrollBeginDrag={() => { wanted.current = null; }}
        accessibilityElementsHidden={!!day} importantForAccessibility={day ? 'no-hide-descendants' : 'auto'}
        refreshControl={<RefreshControl refreshing={(loading && !!data) || (pulled && api.loading)} onRefresh={() => { setPulled(true); load(); api.load(); }} tintColor={C.dim} colors={[C.text]} progressBackgroundColor={C.raised} />}>
        {page && <TextButton label="‹ Retour" onPress={back} style={s.back} />}
        {error && data && tab !== 'activity' && <Text style={s.stale}>{error} {data.updated ? `Dernière version du ${shortDate(data.updated.slice(0, 10)).replace(/\.?$/, '.')}` : ''}</Text>}

        {!page && tab !== 'activity' && data && ['missing', 'refused'].includes(data.ai) && (
          <Tap on onPress={onAi} style={s.connect}>
            <Text style={s.strong}>{data.ai === 'missing' ? 'Branche ton IA' : 'Ton IA ne répond plus'}</Text>
            <Text style={s.body}>{data.ai === 'missing' ? 'Elle lit tes textes et remplit cette page. Il te faut ton propre compte Claude ou une clé API.' : 'Ta clé est refusée ou n’a plus de crédit.'}</Text>
            <Text style={s.link}>{data.ai === 'missing' ? 'Brancher ›' : 'Corriger ›'}</Text>
          </Tap>
        )}
        {!page && tab === 'activity' && paired ? (
          <Days data={data} api={api} pairing={pairing} field={field} query={words} setQuery={setWords} reading={reading} />
        ) : !data ? (
          <View style={s.welcome}>
            <Text style={s.lead}>{!paired ? 'Relie BigBro à ton PC pour voir tes projets, tes tâches et tes discussions.' : loading ? 'Chargement…' : error}</Text>
            {!loading && <Pressable onPress={paired ? load : onPair} style={({ pressed }) => [s.primary, pressed && s.primaryOn]} accessibilityRole="button"><Text style={s.primaryText}>{paired ? 'Réessayer' : 'Relier un PC'}</Text></Pressable>}
          </View>
        ) : page ? (
          project ? <Project key={project.id} p={project} ticks={ticks} reading={reading} /> : (
            <Person key={page.person} data={data} name={page.person} ticks={ticks} act={act} rename={(to) => setTrail([...trail.slice(0, -1), { person: to }])} reading={reading} />
          )
        ) : (
          <>
            {tab === 'projects' && (
              <>
                {data.projects.length > 0 && <SearchBox field={field} query={query} setQuery={setQuery} label="Chercher un projet, une personne, un mot" style={s.search} />}
                {!query.trim() && <Morning data={data} seen={seen} markSeen={markSeen} ticks={ticks} open={open} />}
                <Projects data={data} ticks={ticks} query={query} open={open} />
                {!!data.updated && <Text style={s.updated}>À jour des discussions du {shortDate(data.updated.slice(0, 10))}, {data.updated.slice(11, 16)}</Text>}
              </>
            )}
            {tab === 'todo' && <Todo data={data} ticks={ticks} open={open} />}
            {tab === 'people' && <People data={data} open={open} />}
          </>
        )}
      </ScrollView>
      {day && <View style={s.over} accessibilityViewIsModal><Day key={day.day + (day.from ?? '') + (day.find ?? '')} pairing={pairing} date={day.day} from={day.from} find={day.find} board={data} open={open} onBack={back} /></View>}
      {ticks.fresh.length > 0 && (
        <View style={s.bar}>
          <Text style={[s.body, s.flex]}>{undoLabel(ticks.fresh)}</Text>
          <Tap on onPress={ticks.undo} style={s.undo}><Text style={s.link}>Annuler</Text></Tap>
        </View>
      )}
    </View>
  );
}

// Spacing: 4, 8, 12, 16, 24, 32. Text: the four sizes of T.
const s = StyleSheet.create({
  flex: { flex: 1 },
  content: { paddingTop: 8, paddingHorizontal: 20, paddingBottom: 88 }, // the undo bar never hides the end
  page: { paddingTop: 16 },
  over: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0, backgroundColor: C.bg },
  bar: { position: 'absolute', left: 12, right: 12, bottom: 12, flexDirection: 'row', alignItems: 'center', paddingLeft: 16, borderRadius: 12, backgroundColor: C.line2 },
  undo: { minHeight: 48, justifyContent: 'center', paddingHorizontal: 16, borderRadius: 12 },
  title: { ...T.title, color: C.text, flexShrink: 1 },
  gapBelow: { marginBottom: 12 },
  line: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  back: { paddingRight: 16, marginBottom: 4 },
  link: { ...T.body, color: C.text, fontWeight: '600' },
  textButton: { alignSelf: 'flex-start', minHeight: 44, justifyContent: 'center' },
  before: { marginTop: 16 },
  gone: { marginTop: 8 },
  folded: { marginTop: 4 },
  apart: { marginBottom: 8 },
  searchDays: { marginBottom: 6 },
  search: { minHeight: 44, borderRadius: 10, borderWidth: 1, borderColor: C.box, backgroundColor: C.raised, color: C.text, fontSize: T.body.fontSize, paddingHorizontal: 15, paddingVertical: 7 },
  project: { paddingVertical: 12, gap: 4, borderBottomWidth: StyleSheet.hairlineWidth, borderColor: C.line2 },
  target: { position: 'absolute', top: 0, bottom: 0, left: -8, right: -8 },
  touched: { position: 'absolute', top: 0, bottom: 0, left: -8, right: -8, borderRadius: 8, backgroundColor: C.raised },
  touchedOn: { backgroundColor: C.line3 },
  projectName: { ...T.body, flex: 1, color: C.text, fontWeight: '600' },
  state: { ...T.small, color: C.soft },
  pill: { borderRadius: 6, paddingHorizontal: 8, paddingVertical: 2 },
  pillText: { ...T.small, fontWeight: '600' },
  faces: { flexDirection: 'row', alignItems: 'center' },
  avatar: { alignItems: 'center', justifyContent: 'center' },
  overlap: { marginLeft: -4, borderWidth: 1.5, borderColor: C.bg, width: 23, height: 23, borderRadius: 12 },
  lead: { ...T.body, color: C.text },
  blocker: { marginBottom: 12, padding: 16, borderRadius: 12, backgroundColor: C.redBg, gap: 4 },
  blockerTitle: { ...T.small, color: C.red, fontWeight: '600' },
  heading: { ...T.head, color: C.text, marginTop: 24, marginBottom: 4 },
  flat: { marginTop: 0, marginBottom: 0 },
  newHead: { marginTop: 12 },
  others: { ...T.small, color: C.dim, marginLeft: 4 },
  count: { color: C.dim, fontWeight: '400' },
  body: { ...T.body, color: C.soft },
  strong: { ...T.body, color: C.text, fontWeight: '600' },
  meta: { ...T.small, color: C.dim },
  late: { color: C.red },
  off: { color: C.dim },
  rest: { marginLeft: 34 },
  item: { flexDirection: 'row', gap: 12, paddingTop: 8, minHeight: 44 },
  itemText: { ...T.body, color: C.text },
  top: { flexDirection: 'row', gap: 12 },
  due: { maxWidth: '45%', marginTop: 1 },
  dueText: { ...T.small, color: C.soft, textAlign: 'right' },
  stacked: { textAlign: 'left', marginTop: 2 },
  under: { flexDirection: 'row', columnGap: 12 },
  stack: { alignItems: 'flex-start' },
  dot: { marginRight: 8 },
  facts: { flexDirection: 'row', paddingTop: 2, paddingBottom: 8 },
  shrink: { flexShrink: 1 },
  source: { flexDirection: 'row', gap: 4, minWidth: 44, minHeight: 44, marginTop: -8, paddingTop: 10 }, // the target is larger than the text, mostly below it
  unlinked: { paddingTop: 2, paddingBottom: 8 },
  earlier: { paddingBottom: 14 }, // the room it has on one line
  earlierText: { marginTop: 2, paddingBottom: 14 }, // at the same place, without a link
  level: { alignItems: 'center' },
  putBack: { marginBottom: 6 }, // level with the words beside it
  more: { width: 44, height: 44, marginTop: -8, marginLeft: -12, marginRight: -20, paddingTop: 11, alignItems: 'center', gap: 3, borderRadius: 8 },
  moreOn: { backgroundColor: C.raised },
  moreDot: { width: 4.5, height: 4.5, borderRadius: 2.25, backgroundColor: C.soft },
  choices: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginLeft: 34, paddingBottom: 12 },
  correct: { gap: 12, marginVertical: 12 },
  box: { width: 22, height: 22, borderRadius: 6, borderWidth: 1.5, borderColor: C.box, alignItems: 'center', justifyContent: 'center' },
  boxOn: { backgroundColor: C.text, borderColor: C.text },
  tick: { color: C.bg, fontSize: 14, fontWeight: '700', lineHeight: 17 },
  struck: { color: C.dim, textDecorationLine: 'line-through' },
  face: { marginTop: -1 },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: { flexDirection: 'row', alignItems: 'center', gap: 8, maxWidth: '100%', minHeight: 44, paddingVertical: 4, paddingHorizontal: 16, borderRadius: 22, backgroundColor: C.raised },
  chipText: { ...T.small, color: C.soft, flexShrink: 1 },
  chipOn: { backgroundColor: C.text }, // as a ticked box
  chipTextOn: { color: C.bg, fontWeight: '600' },
  otherDay: { flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center', gap: 12 },
  wrong: { color: C.amber },
  save: { minHeight: 44, justifyContent: 'center', paddingHorizontal: 20, borderRadius: 12, backgroundColor: C.text },
  saveOff: { backgroundColor: C.raised },
  cancel: { borderRadius: 12 }, // as the button beside it
  day: { ...T.small, color: C.dim, fontWeight: '500', marginTop: 16, marginBottom: 4 },
  episode: { flexDirection: 'row', gap: 12, paddingVertical: 8 },
  time: { fontVariant: ['tabular-nums'] },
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
  primary: { backgroundColor: C.text, borderRadius: 12, paddingVertical: 16, alignItems: 'center' },
  primaryOn: { backgroundColor: C.soft },
  primaryText: { ...T.body, color: C.bg, fontWeight: '600' },
});
