// What every screen shares: colours, text sizes, buttons. The interface is neutral; a colour always means
// something: a project, a state (green, amber, red) or the microphone (rec).
import { useEffect, useRef } from 'react';
import { AccessibilityInfo, Animated, Platform, Pressable, StatusBar, StyleSheet, Text } from 'react-native';

export const C = {
  bg: '#121211', raised: '#1d1c1b', line2: '#2d2b29', line3: '#4d4a46', box: '#77736c', // box: 3.9:1 on bg, for the edge of a control
  text: '#f4f2ee', soft: '#d2cec7', dim: '#9a958d',
  green: '#5fb987', amber: '#e8b84a', red: '#f47a70',
  redBg: '#2a1515', // behind what blocks a project
  rec: '#e5484d', recOn: '#c9363b', // recOn: under the clock (text on it: 4.6:1)
};
// The only text sizes of the app, with the clock of the recorder.
export const T = {
  title: { fontSize: 26, lineHeight: 32, fontWeight: '700', letterSpacing: -0.4 },
  head: { fontSize: 16, lineHeight: 22, fontWeight: '600' },
  body: { fontSize: 16, lineHeight: 22 },
  small: { fontSize: 14, lineHeight: 20 },
  tab: { fontSize: 12, lineHeight: 16 },
};
// iOS draws the cursor in this colour and lightens it for the background; Android paints it behind the text as it is.
export const SELECTION = Platform.OS === 'ios' ? C.text : C.line3;
export const HEALTH = {
  on: { label: 'En bonne voie', color: C.green },
  risk: { label: 'À surveiller', color: C.amber },
  off: { label: 'Bloqué', color: C.red },
};
export const TOP = Platform.OS === 'ios' ? 50 : StatusBar.currentHeight ?? 24; // status bar
export const BOTTOM = Platform.OS === 'ios' ? 26 : 30;

// Gives way a little under the finger; stays still if the person asked the phone for less motion.
// `outer`: the area that can be touched, when it is larger than what is seen.
export function Press({ style, outer, children, ...props }) {
  const scale = useRef(new Animated.Value(1)).current;
  const still = useRef(false);
  useEffect(() => {
    const set = (on) => { still.current = on; };
    AccessibilityInfo.isReduceMotionEnabled().then(set);
    const sub = AccessibilityInfo.addEventListener('reduceMotionChanged', set);
    return () => sub.remove();
  }, []);
  const to = (toValue) => Animated.timing(scale, { toValue: still.current ? 1 : toValue, duration: 100, useNativeDriver: true }).start();
  return (
    <Pressable accessibilityRole="button" onPressIn={() => to(0.97)} onPressOut={() => to(1)} {...props} style={outer}>
      <Animated.View style={[style, { transform: [{ scale }] }]}>{children}</Animated.View>
    </Pressable>
  );
}

// Filled, or `quiet`: text only. `opens`: leads to another page or app. `back`: returns to the page before.
export function Button({ label, onPress, quiet, opens, back, erase, off, style }) {
  const common = { onPress, disabled: off, accessibilityRole: 'button', accessibilityLabel: label, accessibilityState: { disabled: !!off } };
  if (!quiet && !back) {
    return <Press {...common} outer={style} style={[s.button, off && s.off]}><Text style={[s.label, off && s.offLabel]}>{label}</Text></Press>;
  }
  return (
    <Pressable {...common} style={({ pressed }) => [s.quiet, style, pressed && s.pressed]}>
      <Text style={[s.quietLabel, erase && s.erase]}>{back ? '‹ ' : ''}{label}{opens ? ' ›' : ''}</Text>
    </Pressable>
  );
}

const s = StyleSheet.create({
  button: { minHeight: 48, borderRadius: 12, paddingVertical: 13, paddingHorizontal: 16, alignItems: 'center', backgroundColor: C.text },
  label: { ...T.head, color: C.bg, textAlign: 'center' },
  off: { backgroundColor: C.bg, borderWidth: 1, borderColor: C.line3 }, // not the ground of a text field
  offLabel: { color: C.dim },
  quiet: { alignSelf: 'flex-start', minHeight: 44, paddingVertical: 11, paddingHorizontal: 8, marginHorizontal: -8, borderRadius: 8 },
  quietLabel: { ...T.head, color: C.text },
  erase: { color: C.red },
  pressed: { backgroundColor: C.raised },
});
