// Vigora for citizens: the phone app. Runs in Expo Go against the same backend as the web apps.

import { useEffect, useState } from "react";
import { ActivityIndicator, View } from "react-native";
import { StatusBar } from "expo-status-bar";
import { SafeAreaProvider } from "react-native-safe-area-context";
import { Onest_400Regular, Onest_500Medium, Onest_600SemiBold, Onest_700Bold, useFonts } from "@expo-google-fonts/onest";
import { Unbounded_600SemiBold } from "@expo-google-fonts/unbounded";
import { Oswald_600SemiBold, Oswald_700Bold } from "@expo-google-fonts/oswald";

import * as api from "./src/api";
import { loadLanguage, onLanguage } from "./src/i18n";
import HomeScreen from "./src/HomeScreen";
import LoginScreen from "./src/LoginScreen";
import OperatorScreen from "./src/OperatorScreen";
import { colors, createStyles, isLight, loadAppearance, onAppearance } from "./src/theme";
import { Backdrop } from "./src/ui";

export default function App() {
  const [fontsLoaded] = useFonts({
    Onest_400Regular,
    Onest_500Medium,
    Onest_600SemiBold,
    Onest_700Bold,
    Unbounded_600SemiBold,
    Oswald_600SemiBold,
    Oswald_700Bold,
  });
  const [ready, setReady] = useState(false);
  const [session, setSession] = useState(null);
  // Bumped when the theme, the text size or the language changes: everything is drawn again
  // with the new styles and texts (nothing is remounted, so open screens, typed text and
  // connections stay).
  const [, setAppearance] = useState(0);

  useEffect(() => {
    // The saved theme and text size are read before the first screen is drawn.
    // The saved language too.
    Promise.all([api.loadStored(), loadAppearance(), loadLanguage()]).then(([stored]) => {
      setSession(stored);
      setReady(true);
    });
    // An expired login sends the citizen back to the login screen.
    api.setOnExpired(() => setSession(null));
    const offAppearance = onAppearance(() => setAppearance((n) => n + 1));
    const offLanguage = onLanguage(() => setAppearance((n) => n + 1));
    return () => {
      offAppearance();
      offLanguage();
    };
  }, []);

  // Logged in (now or from before): the phone and the profile agree on the language.
  const userId = session?.user?.id;
  useEffect(() => {
    if (userId) api.syncLanguage();
  }, [userId]);

  return (
    <SafeAreaProvider>
      <View style={styles.root}>
        <StatusBar style={isLight() ? "dark" : "light"} />
        <Backdrop />
        {!fontsLoaded || !ready ? (
          <View style={styles.center}>
            <ActivityIndicator color={colors.orange} size="large" />
          </View>
        ) : session && session.user.role === "operator" ? (
          <OperatorScreen key={session.user.id} onLogout={() => setSession(null)} />
        ) : session ? (
          <HomeScreen key={session.user.id} session={session} onLogout={() => setSession(null)} />
        ) : (
          <LoginScreen onLogin={setSession} />
        )}
      </View>
    </SafeAreaProvider>
  );
}

const styles = createStyles(() => ({
  root: { flex: 1, backgroundColor: colors.canvas },
  center: { flex: 1, alignItems: "center", justifyContent: "center" },
}));
