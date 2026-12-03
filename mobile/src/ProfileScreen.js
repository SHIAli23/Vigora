// The profile and settings, the same as in the web apps: account, activity (citizens),
// settings, security and the privacy note. A full-screen panel, opened from the initials
// button in the header of HomeScreen and OperatorScreen.

import { useEffect, useRef, useState } from "react";
import { KeyboardAvoidingView, Modal, Platform, Pressable, ScrollView, Switch, Text, TextInput, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import * as api from "./api";
import { statusName, timeAgo, typeName } from "./format";
import { formatDate as formatDay, label, lang, languageSaved, setLanguage, t } from "./i18n";
import { colors, createStyles, fonts, getPrefs, onAppearance, setAppearance } from "./theme";
import { Button, Eyebrow, ICONS, LineIcon, Toast, deviceReducesMotion, text, useReducedMotion } from "./ui";

const PASSWORD_MIN = 8;
const DEFAULT_SETTINGS = { witness_questions: true, language: "bg" };

// "Иван Петров" -> "ИП"; "Пожарна 1 — Център" -> "П1".
export function initialsOf(user) {
  const words = (user?.full_name || "").replace(/[—–-].*$/, "").trim().split(/\s+/).filter(Boolean);
  const letters = words.slice(0, 2).map((w) => w.charAt(0)).join("");
  return (letters || (user?.username || "?").charAt(0)).toUpperCase();
}

// The profile button in a header: the user's initials in a circle.
export function ProfileButton({ user, onPress }) {
  return (
    <Pressable
      onPress={onPress}
      style={({ pressed }) => [styles.avatarBtn, pressed && { borderColor: colors.orange }]}
      accessibilityRole="button"
      accessibilityLabel={t("profile.title")}
      hitSlop={4}
    >
      <Text style={styles.avatarBtnText}>{initialsOf(user)}</Text>
    </Pressable>
  );
}

function formatDate(value) {
  return (value && formatDay(value)) || "—";
}

function roleLabel(profile) {
  if (profile.role === "team" && profile.team_name) return t("role.teamNamed", { name: profile.team_name });
  return label("role", profile.role, profile.role);
}

// An eyebrow with an orange step number.
function Step({ number, children }) {
  return (
    <View style={styles.step}>
      <View style={styles.stepDot} />
      <Text style={styles.stepNum}>{number}</Text>
      <Text style={styles.stepText} accessibilityRole="header">
        {children}
      </Text>
    </View>
  );
}

// One setting: a label and a hint, with a Switch. The whole row can be tapped.
function SettingRow({ title, hint, value, onChange, disabled, first }) {
  return (
    <Pressable
      onPress={() => !disabled && onChange(!value)}
      disabled={disabled}
      style={[styles.setting, !first && styles.settingLine]}
      accessibilityRole="switch"
      accessibilityLabel={title}
      accessibilityHint={hint}
      accessibilityState={{ checked: value, disabled: !!disabled }}
    >
      <View style={{ flex: 1 }}>
        <Text style={[styles.settingTitle, disabled && { color: colors.inkFaint }]}>{title}</Text>
        {!!hint && <Text style={styles.settingHint}>{hint}</Text>}
      </View>
      <Switch
        value={value}
        onValueChange={onChange}
        disabled={disabled}
        trackColor={{ false: colors.well, true: colors.orange }}
        thumbColor="#ffffff"
        ios_backgroundColor={colors.well}
        accessibilityLabel={title}
      />
    </Pressable>
  );
}

// A choice of pill buttons that work as radio buttons.
function Choice({ label, options, value, onChange, disabled, note }) {
  return (
    <View style={styles.choiceGroup} accessibilityRole="radiogroup" accessibilityLabel={label}>
      <View style={styles.choiceHead}>
        <Text style={styles.choiceLabel}>{label}</Text>
        {!!note && (
          <View style={styles.soon}>
            <Text style={styles.soonText}>{note}</Text>
          </View>
        )}
      </View>
      <View style={styles.choiceRow}>
        {options.map((option) => {
          const checked = option.value === value;
          return (
            <Pressable
              key={option.value}
              onPress={() => onChange(option.value)}
              disabled={disabled}
              style={[styles.choice, checked && styles.choiceOn, disabled && { opacity: 0.5 }]}
              accessibilityRole="radio"
              accessibilityLabel={option.label}
              accessibilityState={{ checked, disabled: !!disabled }}
            >
              <Text style={[styles.choiceText, checked && { color: colors.onOrange }]}>{option.label}</Text>
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}

function PasswordField({ label, value, onChange, error, hint, autoComplete, inputRef }) {
  return (
    <View style={styles.field}>
      <Text style={text.label}>{label}</Text>
      <TextInput
        ref={inputRef}
        value={value}
        onChangeText={onChange}
        secureTextEntry
        autoCapitalize="none"
        autoCorrect={false}
        autoComplete={autoComplete}
        textContentType={autoComplete === "current-password" ? "password" : "newPassword"}
        maxLength={100}
        selectionColor={colors.orange}
        style={[styles.input, !!error && { borderColor: colors.red }]}
        accessibilityLabel={label}
        accessibilityHint={error || hint}
      />
      {!!hint && !error && <Text style={[text.hint, { marginTop: 6 }]}>{hint}</Text>}
      {!!error && (
        <Text style={[text.error, { marginTop: 6 }]} accessibilityLiveRegion="polite">
          {error}
        </Text>
      )}
    </View>
  );
}

// visible: shown or not. onSettings(settings): after the settings are loaded or changed.
export default function ProfileScreen({ visible, onClose, onLogout, onSettings }) {
  const insets = useSafeAreaInsets();
  const reduce = useReducedMotion();
  const user = api.getSession()?.user;
  const citizen = user?.role === "citizen";

  const [profile, setProfile] = useState(null);
  const [error, setError] = useState("");
  const [settings, setSettings] = useState(DEFAULT_SETTINGS);
  const [prefs, setPrefs] = useState(getPrefs());
  const [toast, setToast] = useState(null);
  const showToast = (message, tone) => setToast({ text: message, tone, id: Date.now() });

  const [pw, setPw] = useState({ current: "", next: "", repeat: "" });
  const [pwErrors, setPwErrors] = useState({});
  const [pwBusy, setPwBusy] = useState(false);
  const [pwDone, setPwDone] = useState(false);
  const refs = { current: useRef(null), next: useRef(null), repeat: useRef(null) };

  useEffect(() => onAppearance((next) => setPrefs(next)), []);

  useEffect(() => {
    if (!visible) return;
    setError("");
    setPw({ current: "", next: "", repeat: "" });
    setPwErrors({});
    setPwDone(false);
    let alive = true;
    api
      .request("/api/me/profile")
      .then((data) => {
        if (!alive) return;
        setProfile(data);
        setSettings(data.settings);
        if (onSettings) onSettings(data.settings);
      })
      .catch((e) => alive && setError(e.message));
    return () => {
      alive = false;
    };
  }, [visible]);

  async function saveSettings(change) {
    const before = settings;
    setSettings({ ...settings, ...change }); // at once; back if the server refuses
    try {
      const saved = await api.request("/api/me/settings", { method: "PATCH", json: change });
      setSettings(saved);
      if (onSettings) onSettings(saved);
      showToast(t("profile.saved"));
    } catch (e) {
      setSettings(before);
      showToast(e.message, "error");
    }
  }

  // The language: switched at once on the phone, then saved in the profile, so the server
  // writes in it too. If saving fails, the phone keeps it and the next start tries again.
  async function chooseLanguage(language) {
    if (language === lang()) return;
    await setLanguage(language);
    setSettings((old) => ({ ...old, language }));
    try {
      const saved = await api.saveLanguage(language);
      setSettings(saved);
      if (onSettings) onSettings(saved);
      languageSaved();
      showToast(t("profile.saved"));
    } catch (e) {
      showToast(e.message, "error");
    }
  }

  function setField(name, value) {
    setPw((old) => ({ ...old, [name]: value }));
    setPwErrors((old) => ({ ...old, [name]: "" }));
    setPwDone(false);
  }

  async function changePassword() {
    const errors = {};
    if (!pw.current) errors.current = t("profile.pw.needCurrent");
    if (pw.next.length < PASSWORD_MIN) errors.next = t("profile.pw.short", { min: PASSWORD_MIN });
    else if (pw.current && pw.next === pw.current) errors.next = t("profile.pw.same");
    if (!errors.next && pw.repeat !== pw.next) errors.repeat = t("profile.pw.mismatch");
    setPwErrors(errors);
    const first = ["current", "next", "repeat"].find((name) => errors[name]);
    if (first) {
      refs[first].current?.focus();
      return;
    }
    setPwBusy(true);
    try {
      await api.request("/api/me/password", {
        method: "POST",
        json: { current_password: pw.current, new_password: pw.next },
      });
      setPw({ current: "", next: "", repeat: "" });
      setPwDone(true);
    } catch (e) {
      // Length and sameness are checked above, so a 400 here means the current password is wrong.
      if (e.status === 400) {
        setPwErrors({ current: t("profile.pw.wrongCurrent") });
        refs.current.current?.focus();
      } else {
        setPwErrors({ form: e.message });
      }
    } finally {
      setPwBusy(false);
    }
  }

  const activity = profile?.activity;
  const last = activity?.last_report;
  const settingsNumber = citizen ? "03" : "02";
  const securityNumber = citizen ? "04" : "03";
  const lessMotion = prefs.lessMotion === null || prefs.lessMotion === undefined ? deviceReducesMotion() : prefs.lessMotion;

  return (
    <Modal visible={visible} animationType={reduce ? "none" : "slide"} onRequestClose={onClose} statusBarTranslucent>
      <KeyboardAvoidingView behavior={Platform.OS === "ios" ? "padding" : undefined} style={styles.screen}>
        <View style={[styles.bar, { paddingTop: insets.top + 10 }]}>
          <Eyebrow style={{ marginBottom: 0 }}>{t("profile.title")}</Eyebrow>
          <Pressable onPress={onClose} style={styles.close} accessibilityRole="button" accessibilityLabel={t("profile.close")}>
            <LineIcon {...ICONS.close} size={20} strokeWidth={2.2} color={colors.inkSoft} />
          </Pressable>
        </View>

        <ScrollView
          contentContainerStyle={[styles.body, { paddingBottom: insets.bottom + 40 }]}
          keyboardShouldPersistTaps="handled"
        >
          {/* Name */}
          <View style={styles.hero}>
            <View style={styles.avatarLg}>
              <Text style={styles.avatarLgText}>{initialsOf(user)}</Text>
            </View>
            <View style={{ flex: 1 }}>
              <Text style={[text.title, styles.name]} accessibilityRole="header">
                {profile?.full_name || user?.full_name || user?.username}
              </Text>
              <Text style={text.hint}>
                {profile?.team_kind ? label("teamKind", profile.team_kind, profile.team_kind_label) : "@" + (profile?.username || user?.username || "")}
              </Text>
            </View>
          </View>
          {!!error && <Text style={[text.error, { marginTop: 8 }]}>{error}</Text>}

          {/* 01 Account */}
          <View style={styles.section}>
            <Step number="01">{t("profile.account")}</Step>
            {[
              [t("profile.name"), profile?.full_name || "—"],
              [t("profile.username"), profile?.username || "—"],
              [t("profile.role"), profile ? roleLabel(profile) : "—"],
              [t("profile.since"), formatDate(profile?.created_at)],
            ].map(([label, value]) => (
              <View key={label} style={styles.fact} accessible accessibilityLabel={label + ": " + value}>
                <Text style={styles.factLabel}>{label.toUpperCase()}</Text>
                <Text style={styles.factValue}>{value}</Text>
              </View>
            ))}
          </View>

          {/* 02 Activity */}
          {citizen && (
            <View style={styles.section}>
              <Step number="02">{t("profile.activity")}</Step>
              <View style={styles.stats}>
                {[
                  [activity?.reports_sent ?? 0, t("profile.sent")],
                  [activity?.reports_confirmed ?? 0, t("profile.confirmed")],
                  [activity?.witness_answers ?? 0, t("profile.answers")],
                ].map(([value, label]) => (
                  <View key={label} style={styles.stat} accessible accessibilityLabel={value + " " + label}>
                    <Text style={[text.number, styles.statValue]}>{value}</Text>
                    <Text style={styles.statLabel}>{label}</Text>
                  </View>
                ))}
              </View>
              <Text style={styles.last}>
                {last ? (
                  <>
                    <Text style={styles.factLabel}>{t("profile.lastReport").toUpperCase()}{"\n"}</Text>
                    <Text style={{ color: colors.ink, fontFamily: fonts.semibold }}>{typeName(last.type, last.type_label)}</Text>
                    {" · " + statusName(last.status, last.status_label) + " · " + timeAgo(last.created_at)}
                  </>
                ) : (
                  t("profile.noReports")
                )}
              </Text>
            </View>
          )}

          {/* Settings */}
          <View style={styles.section}>
            <Step number={settingsNumber}>{t("profile.settings")}</Step>
            <Choice
              label={t("profile.theme")}
              value={prefs.theme}
              onChange={(theme) => setAppearance({ theme })}
              options={[
                { value: "dark", label: t("profile.theme.dark") },
                { value: "light", label: t("profile.theme.light") },
                { value: "system", label: t("profile.theme.system") },
              ]}
            />
            <View style={styles.settings}>
              <SettingRow
                first
                title={t("profile.notify")}
                hint={t(citizen ? "m.notify.citizen" : "m.notify.other")}
                value={false}
                onChange={() => {}}
                disabled
              />
              {citizen && (
                <SettingRow
                  title={t("profile.witness")}
                  hint={t("profile.witness.hint")}
                  value={settings.witness_questions}
                  onChange={(on) => saveSettings({ witness_questions: on })}
                />
              )}
              <SettingRow
                title={t("profile.large")}
                hint={t("profile.large.hint")}
                value={prefs.large}
                onChange={(large) => setAppearance({ large })}
              />
              <SettingRow
                title={t("profile.motion")}
                hint={t("m.motion.hint")}
                value={lessMotion}
                onChange={(on) => setAppearance({ lessMotion: on })}
              />
            </View>
            {/* The language of the app: on the phone at once, and in the profile. Each name is in its own language. */}
            <Choice
              label={t("profile.language")}
              value={lang()}
              onChange={chooseLanguage}
              options={[
                { value: "bg", label: t("lang.bg") },
                { value: "en", label: t("lang.en") },
              ]}
            />
          </View>

          {/* Security */}
          <View style={styles.section}>
            <Step number={securityNumber}>{t("profile.security")}</Step>
            <PasswordField
              label={t("profile.pw.current")}
              value={pw.current}
              onChange={(v) => setField("current", v)}
              error={pwErrors.current}
              autoComplete="current-password"
              inputRef={refs.current}
            />
            <PasswordField
              label={t("profile.pw.new")}
              value={pw.next}
              onChange={(v) => setField("next", v)}
              error={pwErrors.next}
              hint={t("profile.pw.newHint")}
              autoComplete="new-password"
              inputRef={refs.next}
            />
            <PasswordField
              label={t("profile.pw.repeat")}
              value={pw.repeat}
              onChange={(v) => setField("repeat", v)}
              error={pwErrors.repeat}
              autoComplete="new-password"
              inputRef={refs.repeat}
            />
            {!!pwErrors.form && <Text style={[text.error, { marginBottom: 12 }]}>{pwErrors.form}</Text>}
            {pwDone && (
              <Text style={styles.done} accessibilityLiveRegion="polite">
                {t("profile.pw.done")}
              </Text>
            )}
            <Button title={t(pwBusy ? "profile.pw.busy" : "profile.pw.submit")} onPress={changePassword} busy={pwBusy} />
            <Button variant="ghost" title={t("profile.logout")} onPress={onLogout} style={{ marginTop: 12 }} />
          </View>

          {/* Privacy */}
          <View style={styles.privacy}>
            <Eyebrow>{t("profile.privacy")}</Eyebrow>
            <Text style={styles.privacyText}>{t("profile.privacy.text")}</Text>
          </View>
        </ScrollView>
        <Toast toast={toast} top={insets.top + 64} />
      </KeyboardAvoidingView>
    </Modal>
  );
}

const styles = createStyles(() => ({
  avatarBtn: {
    width: 48,
    height: 48,
    marginLeft: 4,
    borderRadius: 24,
    borderWidth: 1,
    borderColor: colors.orangeLine,
    backgroundColor: colors.orangeSoft,
    alignItems: "center",
    justifyContent: "center",
  },
  avatarBtnText: { color: colors.orangeBright, fontFamily: fonts.number, fontSize: 16, letterSpacing: 0.5 },

  screen: { flex: 1, backgroundColor: colors.canvas },
  bar: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: 16,
    paddingBottom: 10,
    borderBottomWidth: 1,
    borderBottomColor: colors.line,
    backgroundColor: colors.headerBg,
  },
  close: {
    width: 48,
    height: 48,
    borderRadius: 24,
    borderWidth: 1,
    borderColor: colors.line,
    backgroundColor: colors.tint,
    alignItems: "center",
    justifyContent: "center",
  },
  body: { paddingHorizontal: 18, paddingTop: 24 },

  hero: { flexDirection: "row", alignItems: "center", gap: 16 },
  avatarLg: {
    width: 64,
    height: 64,
    borderRadius: 32,
    borderWidth: 1,
    borderColor: colors.orangeLineStrong,
    backgroundColor: colors.orangeSoft,
    alignItems: "center",
    justifyContent: "center",
  },
  avatarLgText: { color: colors.orangeBright, fontFamily: fonts.number, fontSize: 26 },
  name: { fontSize: 32, lineHeight: 36 },

  section: { paddingTop: 28, paddingBottom: 8, borderBottomWidth: 1, borderBottomColor: colors.line },
  step: { flexDirection: "row", alignItems: "center", gap: 10, marginBottom: 14 },
  stepDot: { width: 8, height: 8, borderRadius: 4, backgroundColor: colors.orange },
  stepNum: { color: colors.orangeBright, fontFamily: fonts.number, fontSize: 15 },
  stepText: { color: colors.inkFaint, fontFamily: fonts.medium, fontSize: 13, letterSpacing: 2.6, textTransform: "uppercase" },

  fact: { paddingVertical: 10, paddingHorizontal: 14, marginBottom: 8, borderRadius: 12, borderWidth: 1, borderColor: colors.line },
  factLabel: { color: colors.inkFaint, fontFamily: fonts.medium, fontSize: 11, letterSpacing: 1.6 },
  factValue: { color: colors.ink, fontFamily: fonts.semibold, fontSize: 16, marginTop: 3 },

  stats: { flexDirection: "row", gap: 8 },
  stat: { flex: 1, padding: 12, borderRadius: 14, borderWidth: 1, borderColor: colors.line, backgroundColor: colors.surface },
  statValue: { color: colors.orangeBright, fontSize: 32, lineHeight: 36 },
  statLabel: { color: colors.inkSoft, fontFamily: fonts.regular, fontSize: 12, lineHeight: 16, marginTop: 2 },
  last: { color: colors.inkSoft, fontFamily: fonts.regular, fontSize: 15, lineHeight: 22, marginTop: 12, marginBottom: 12 },

  choiceGroup: { marginBottom: 18 },
  choiceHead: { flexDirection: "row", alignItems: "center", gap: 8, marginBottom: 8 },
  choiceLabel: { color: colors.inkSoft, fontFamily: fonts.semibold, fontSize: 14 },
  choiceRow: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  choice: {
    minHeight: 48,
    paddingHorizontal: 18,
    borderRadius: 999,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    alignItems: "center",
    justifyContent: "center",
  },
  choiceOn: { borderColor: colors.orange, backgroundColor: colors.orange },
  choiceText: { color: colors.inkSoft, fontFamily: fonts.semibold, fontSize: 15 },
  soon: { paddingHorizontal: 8, paddingVertical: 2, borderRadius: 999, borderWidth: 1, borderColor: colors.orangeLine },
  soonText: { color: colors.orangeBright, fontFamily: fonts.semibold, fontSize: 11, letterSpacing: 1.3, textTransform: "uppercase" },

  settings: { marginBottom: 18, borderRadius: 16, borderWidth: 1, borderColor: colors.line, backgroundColor: colors.surface, overflow: "hidden" },
  setting: { flexDirection: "row", alignItems: "center", gap: 14, minHeight: 64, paddingVertical: 12, paddingHorizontal: 16 },
  settingLine: { borderTopWidth: 1, borderTopColor: colors.line },
  settingTitle: { color: colors.ink, fontFamily: fonts.semibold, fontSize: 16 },
  settingHint: { color: colors.inkFaint, fontFamily: fonts.regular, fontSize: 13, lineHeight: 18, marginTop: 2 },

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
  done: { color: colors.orangeBright, fontFamily: fonts.semibold, fontSize: 15, marginBottom: 12 },

  privacy: { paddingTop: 26 },
  privacyText: { color: colors.inkSoft, fontFamily: fonts.regular, fontSize: 14, lineHeight: 21 },
}));
