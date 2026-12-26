import { Platform, StatusBar } from 'react-native';

export const C = {
  bg: '#0f1011', raised: '#1a1b1e', line2: '#2a2c31', line3: '#4a4d55', box: '#6b7079', // box: 3.8:1 on bg, for the edge of a control
  text: '#f7f8f8', soft: '#d0d6e0', dim: '#8a8f98',
  accent: '#5e6ad2', link: '#8f98ee', green: '#4cb782', amber: '#f2c94c', red: '#f06a6a',
};
// The only text sizes of the dashboard.
export const T = {
  title: { fontSize: 30, lineHeight: 36, fontWeight: '700', letterSpacing: -0.6 },
  head: { fontSize: 18, lineHeight: 24, fontWeight: '600' },
  body: { fontSize: 16, lineHeight: 22 },
  small: { fontSize: 14, lineHeight: 20 },
};
export const HEALTH = {
  on: { label: 'En bonne voie', color: C.green },
  risk: { label: 'À surveiller', color: C.amber },
  off: { label: 'Bloqué', color: C.red },
};
export const TOP = Platform.OS === 'ios' ? 50 : StatusBar.currentHeight ?? 24; // status bar
export const BOTTOM = Platform.OS === 'ios' ? 26 : 30;
