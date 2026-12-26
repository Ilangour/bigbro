import { Appearance } from 'react-native';
import { registerRootComponent } from 'expo';

import App from './App';

// Android ignores userInterfaceStyle (app.json): without this the system dialogs are white on a phone in the light theme.
Appearance.setColorScheme('dark');

// registerRootComponent calls AppRegistry.registerComponent('main', () => App);
// It also ensures that whether you load the app in Expo Go or in a native build,
// the environment is set up appropriately
registerRootComponent(App);
