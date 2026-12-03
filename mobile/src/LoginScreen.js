// Login and registration for citizens (and the demo operator).

import { useState } from "react";
import { KeyboardAvoidingView, Platform, Pressable, ScrollView, Text, TextInput, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import * as api from "./api";
import { t } from "./i18n";
import { colors, createStyles, fonts, fs } from "./theme";
import { Button, Eyebrow, GiantWordmark, Radar, Rise, Wordmark, text } from "./ui";

const DEMO = [
  ["citizen1", "Иван"],
  ["citizen2", "Мария"],
  ["citizen3", "Георги"],
  ["citizen4", "Елена"],
  ["citizen5", "Николай"],
];

function Field({ label, ...props }) {
  const [focused, setFocused] = useState(false);
  return (
    <View style={styles.field}>
      <Text style={text.label}>{label}</Text>
      <TextInput
        placeholderTextColor={colors.inkFaint}
        selectionColor={colors.orange}
        onFocus={() => setFocused(true)}
        onBlur={() => setFocused(false)}
        style={[styles.input, focused && styles.inputFocused]}
        {...props}
      />
    </View>
  );
}

export default function LoginScreen({ onLogin }) {
  const insets = useSafeAreaInsets();
  const [registering, setRegistering] = useState(false);
  const [fullName, setFullName] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [editingServer, setEditingServer] = useState(false);
  const [server, setServerText] = useState(api.getServer());

  async function submit(user = username, pass = password) {
    if (busy) return;
    setError("");
    if (!user.trim() || !pass) {
      setError(t("login.missing"));
      return;
    }
    if (registering && fullName.trim().length < 2) {
      setError(t("login.register.needName"));
      return;
    }
    setBusy(true);
    try {
      await api.setServer(server);
      const result = registering
        ? await api.register(fullName.trim(), user.trim(), pass)
        : await api.login(user.trim(), pass);
      onLogin(result);
    } catch (e) {
      // Wrong login and a taken name by their status, in the app's language.
      if (e.status === 401 && !registering) setError(t("login.wrong"));
      else if (e.status === 409 && registering) setError(t("login.register.taken"));
      else setError(e.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <KeyboardAvoidingView behavior={Platform.OS === "ios" ? "padding" : undefined} style={{ flex: 1 }}>
      <GiantWordmark />
      <ScrollView
        contentContainerStyle={[styles.page, { paddingTop: insets.top + 32, paddingBottom: insets.bottom + 24 }]}
        keyboardShouldPersistTaps="handled"
      >
        <View style={styles.card}>
          <View style={styles.cardLine} />
          <View style={styles.radar}>
            <Radar size={150} />
          </View>
          <Wordmark size={26} />
          <Rise index={0} style={styles.head}>
            <Eyebrow>{t("login.citizen.app")}</Eyebrow>
            <Text style={[text.title, styles.title]} accessibilityRole="header">
              {registering ? t("login.register.title") : t("login.citizen.title")}
            </Text>
          </Rise>

          <Rise index={1}>
          {registering && (
            <Field label={t("login.fullName")} value={fullName} onChangeText={setFullName} autoComplete="name" maxLength={100} />
          )}
          <Field
            label={t("login.username")}
            value={username}
            onChangeText={setUsername}
            autoCapitalize="none"
            autoCorrect={false}
            autoComplete="username"
          />
          <Field
            label={t("login.password")}
            value={password}
            onChangeText={setPassword}
            secureTextEntry
            autoComplete={registering ? "new-password" : "password"}
            onSubmitEditing={() => submit()}
            returnKeyType="go"
          />

          {!!error && <Text style={[text.error, { marginBottom: 12 }]}>{error}</Text>}

          <Button title={registering ? t("login.register.submit") : t("login.submit")} onPress={() => submit()} busy={busy} style={{ marginTop: 4 }} />
          <Button
            variant="ghost"
            title={registering ? t("m.login.toLogin") : t("login.toRegister")}
            onPress={() => {
              setRegistering(!registering);
              setError("");
            }}
            style={{ marginTop: 10 }}
            textStyle={{ fontSize: fs(15) }}
          />
          </Rise>

          {!registering && (
            <Rise index={2} style={styles.demo}>
              <Text style={text.hint}>{t("m.login.demo")}</Text>
              <View style={styles.demoList}>
                {DEMO.map(([user, name]) => (
                  <Pressable
                    key={user}
                    style={({ pressed }) => [styles.chip, pressed && { borderColor: colors.orange, backgroundColor: colors.orangeSoft }]}
                    onPress={() => {
                      setUsername(user);
                      setPassword("citizen123");
                      submit(user, "citizen123");
                    }}
                  >
                    <Text style={styles.chipText}>{name}</Text>
                  </Pressable>
                ))}
              </View>
              <Text style={[text.hint, { marginTop: 16 }]}>{t("m.login.operator")}</Text>
              <View style={styles.demoList}>
                <Pressable
                  style={({ pressed }) => [styles.chip, pressed && { borderColor: colors.orange, backgroundColor: colors.orangeSoft }]}
                  onPress={() => {
                    setUsername("operator");
                    setPassword("operator123");
                    submit("operator", "operator123");
                  }}
                >
                  <Text style={styles.chipText}>{t("role.operator")}</Text>
                </Pressable>
              </View>
            </Rise>
          )}
        </View>

        {/* Where the backend runs. Found automatically, can be changed by hand. */}
        <View style={styles.server}>
          {editingServer ? (
            <TextInput
              value={server}
              onChangeText={setServerText}
              onBlur={() => setEditingServer(false)}
              autoFocus
              autoCapitalize="none"
              autoCorrect={false}
              keyboardType="url"
              selectionColor={colors.orange}
              style={[styles.input, { flex: 1 }]}
            />
          ) : (
            <Pressable onPress={() => setEditingServer(true)} hitSlop={8}>
              <Text style={text.hint}>
                {t("m.login.server")} <Text style={{ color: colors.inkSoft }}>{server}</Text>  ·  <Text style={{ color: colors.orangeBright }}>{t("m.login.change")}</Text>
              </Text>
            </Pressable>
          )}
        </View>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const styles = createStyles(() => ({
  page: { flexGrow: 1, justifyContent: "center", paddingHorizontal: 16 },
  card: {
    padding: 24,
    paddingTop: 20,
    borderRadius: 24,
    borderWidth: 1,
    borderColor: colors.line,
    backgroundColor: colors.toastBg,
    shadowColor: colors.orange,
    shadowOpacity: 0.25,
    shadowRadius: 40,
    shadowOffset: { width: 0, height: 24 },
    elevation: 10,
  },
  cardLine: { position: "absolute", top: -1, left: "22%", right: "22%", height: 1, backgroundColor: colors.orangeLineStrong },
  radar: { marginLeft: -20, marginBottom: 2 },
  head: { marginTop: 26, marginBottom: 24 },
  title: { fontSize: 44, lineHeight: 46 },
  field: { marginBottom: 14 },
  input: {
    minHeight: 50,
    paddingHorizontal: 14,
    borderRadius: 14,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: colors.inputBg,
    color: colors.ink,
    fontFamily: fonts.regular,
    fontSize: 16,
  },
  inputFocused: { borderColor: colors.orange, backgroundColor: colors.orangeSoft },
  demo: { marginTop: 20, paddingTop: 18, borderTopWidth: 1, borderTopColor: colors.line },
  demoList: { flexDirection: "row", flexWrap: "wrap", gap: 8, marginTop: 12 },
  // Demo accounts as small outlined chips.
  chip: {
    minHeight: 36,
    justifyContent: "center",
    paddingHorizontal: 14,
    borderRadius: 999,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: "transparent",
  },
  chipText: { color: colors.ink, fontFamily: fonts.medium, fontSize: 14 },
  server: { flexDirection: "row", justifyContent: "center", marginTop: 18 },
}));
