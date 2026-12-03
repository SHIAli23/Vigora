// The citizen's home: send a report, help as a witness and follow the status of own reports.

import { useCallback, useEffect, useRef, useState } from "react";
import { Animated, Linking, Pressable, RefreshControl, ScrollView, Switch, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import { LinearGradient } from "expo-linear-gradient";
import * as Location from "expo-location";
import * as Haptics from "expo-haptics";
import * as SecureStore from "expo-secure-store";

import * as api from "./api";
import { formatDistance, people, statusName, timeAgo, toDate, typeName } from "./format";
import { t } from "./i18n";
import ProfileScreen, { ProfileButton } from "./ProfileScreen";
import { LocationSheet, QuestionSheet, ReportSheet, SentSheet } from "./sheets";
import { alpha, colors, createStyles, fonts, fs } from "./theme";
import { Button, EASE, Eyebrow, GlowCard, ICONS, LineIcon, Radar, Rise, StepLabel, Toast, TypeIcon, Wordmark, text, useReducedMotion, useSweep } from "./ui";

const WITNESS_KEY = "vigora.citizen.witness";
const SHARE_EVERY_MS = 60000;

// ---------- Type tile: a glow card ----------

// A thin border that turns orange while pressed, with a soft orange sweep. The tiles rise in
// one by one.
function TypeTile({ type, index, onPress }) {
  const sweep = useSweep();
  return (
    <Rise index={index} style={styles.tileWrap}>
      <Pressable
        onPress={onPress}
        onPressIn={() => {
          sweep.run();
          Haptics.impactAsync(Haptics.ImpactFeedbackStyle.Light).catch(() => {});
        }}
        accessibilityRole="button"
        accessibilityLabel={type.life_threatening ? t("m.tileUrgent", { type: typeName(type.key, type.label) }) : typeName(type.key, type.label)}
      >
        {({ pressed }) => (
          <View onLayout={sweep.onLayout} style={[styles.tile, pressed && styles.tilePressed]}>
            {sweep.band}
            <View style={styles.tileTop}>
              <TypeIcon type={type} />
              {type.life_threatening && (
                <View style={styles.urgent}>
                  <View style={styles.urgentDot} />
                  <Text style={styles.urgentText}>{t("c.urgent")}</Text>
                </View>
              )}
            </View>
            <Text style={styles.tileLabel}>{typeName(type.key, type.label)}</Text>
          </View>
        )}
      </Pressable>
    </Rise>
  );
}

// ---------- Report card with a progress track ----------

// Sent, assigned, accepted, on the way, resolved: five steps on a thin line. Finished steps
// are orange with a check, the current one is an orange ring.
const TRACK = ["new", "assigned", "accepted", "on_scene", "resolved"];
const DOT = 18;

function Track({ status }) {
  const stopped = status === "false_report";
  const resolved = status === "resolved";
  const reached = stopped ? 0 : Math.max(0, TRACK.indexOf(status));
  const progress = reached / (TRACK.length - 1);
  return (
    <View style={styles.track} accessibilityElementsHidden importantForAccessibility="no-hide-descendants">
      <View style={styles.trackLineWrap}>
        <View style={styles.trackLine} />
        <View style={[styles.trackLine, styles.trackLineDone, { width: progress * 100 + "%" }]} />
      </View>
      {TRACK.map((key, i) => {
        const done = !stopped && (i < reached || (resolved && i === reached));
        const current = !stopped && !resolved && i === reached;
        return (
          <View
            key={key}
            style={[
              styles.trackDot,
              done && styles.trackDotDone,
              current && styles.trackDotCurrent,
              stopped && i === 0 && styles.trackDotStopped,
            ]}
          >
            {done && <LineIcon {...ICONS.check} size={12} strokeWidth={3} color={colors.onOrange} />}
          </View>
        );
      })}
    </View>
  );
}

function pillColors(status) {
  if (status === "resolved") return [colors.orangeBright, colors.orangeSoft];
  if (status === "false_report") return [colors.redText, colors.redSoft];
  return [colors.blueText, colors.blueSoft];
}

// initial: part of the first list, so it rises in with the others. A report that comes later
// drops in with a short orange glow; a card whose status just changed slides in and glows.
function ReportCard({ report, type, highlight, initial, index }) {
  const reduce = useReducedMotion();
  const enter = useRef(new Animated.Value(reduce ? 1 : 0)).current;
  const slide = useRef(new Animated.Value(1)).current;
  const glow = useRef(new Animated.Value(0)).current;

  function flash() {
    if (reduce) return;
    glow.setValue(1);
    Animated.timing(glow, { toValue: 0, duration: 1500, useNativeDriver: false }).start();
  }

  useEffect(() => {
    if (reduce) return;
    Animated.timing(enter, {
      toValue: 1,
      duration: 500,
      delay: initial ? Math.min(index, 8) * 60 : 0,
      easing: EASE,
      useNativeDriver: true,
    }).start();
    if (!initial) flash();
  }, []);

  useEffect(() => {
    if (!highlight) return;
    if (!reduce) {
      slide.setValue(0);
      Animated.timing(slide, { toValue: 1, duration: 500, easing: EASE, useNativeDriver: true }).start();
    }
    flash();
  }, [highlight]);

  const [pill, pillBg] = pillColors(report.status);
  let meta = timeAgo(report.created_at);
  if (report.confirmations > 0) meta += ", " + t("c.confirmedBy", { people: people(report.confirmations) });

  return (
    <Animated.View
      style={{
        opacity: enter,
        transform: [
          { translateY: enter.interpolate({ inputRange: [0, 1], outputRange: [initial ? 16 : -16, 0] }) },
          { translateX: slide.interpolate({ inputRange: [0, 1], outputRange: [-16, 0] }) },
        ],
      }}
    >
      <Animated.View
        style={[
          styles.report,
          {
            borderColor: glow.interpolate({ inputRange: [0, 1], outputRange: [colors.lineStrong, colors.orange] }),
            shadowOpacity: glow.interpolate({ inputRange: [0, 1], outputRange: [0, 0.6] }),
          },
        ]}
      >
        <View style={[styles.reportBar, { backgroundColor: type?.color || colors.inkFaint }]} />
        <View style={styles.reportTop}>
          <Text style={styles.reportType}>{typeName(report.type, report.type_label)}</Text>
          <View style={[styles.pill, { backgroundColor: pillBg, borderColor: alpha(pill, 0.35) }]}>
            <Text style={[styles.pillText, { color: pill }]}>{statusName(report.status, report.status_label)}</Text>
          </View>
        </View>
        {!!report.description && <Text style={styles.reportDesc}>{report.description}</Text>}
        <Track status={report.status} />
        <Text style={styles.reportMeta}>{meta}</Text>
      </Animated.View>
    </Animated.View>
  );
}

// ---------- Home ----------

export default function HomeScreen({ session, onLogout }) {
  const insets = useSafeAreaInsets();
  const [meta, setMeta] = useState(null);
  const [metaError, setMetaError] = useState("");
  const [online, setOnline] = useState(false);
  const [toast, setToast] = useState(null);

  // Location: from the GPS, or picked on the map for witness mode. The status keeps text keys,
  // so it is drawn in the language of the moment.
  const [gps, setGps] = useState(null);
  const [gpsState, setGpsState] = useState({ state: "pending", text: "c.loc.searching", chip: null });
  const [manual, setManual] = useState(null);

  // Sheets
  const [reportType, setReportType] = useState(null);
  const [reportOpenCount, setReportOpenCount] = useState(0); // a fresh form for every report
  const [sentText, setSentText] = useState(null);
  const [pickingLocation, setPickingLocation] = useState(false);

  // My reports
  const [reports, setReports] = useState(null);
  const [reportsError, setReportsError] = useState("");
  const [highlightId, setHighlightId] = useState(null);
  const [refreshing, setRefreshing] = useState(false);
  const firstList = useRef(true); // the first list rises in; reports that come later drop in

  // Witness mode and questions
  const [witnessOn, setWitnessOn] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const settings = useRef({ witness_questions: true, language: "bg" }); // from the profile
  const [question, setQuestion] = useState(null);
  const queue = useRef([]);
  const seen = useRef(new Set());

  const socket = useRef(null);
  const state = useRef({});
  state.current = { gps, manual, witnessOn, question };

  const showToast = (text, tone) => setToast({ text, tone, id: Date.now() });
  const currentLocation = () => state.current.manual || state.current.gps;

  // ---------- GPS ----------

  const locate = useCallback(async () => {
    try {
      const permission = await Location.requestForegroundPermissionsAsync();
      if (!permission.granted) {
        setGpsState({ state: "off", text: "c.loc.pick", chip: "c.loc.gpsOff" });
        return null;
      }
      if (!state.current.gps) setGpsState({ state: "pending", text: "c.loc.searching", chip: null });
      const position = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.High });
      const point = { latitude: position.coords.latitude, longitude: position.coords.longitude };
      const accuracy = Math.round(position.coords.accuracy || 0);
      setGps(point);
      setGpsState({ state: "found", text: "c.loc.found", accuracy, chip: "c.loc.gpsOn" });
      return point;
    } catch (e) {
      if (!state.current.gps) setGpsState({ state: "off", text: "c.loc.pick", chip: "c.loc.gpsOff" });
      return null;
    }
  }, []);

  // ---------- Data ----------

  const loadMeta = useCallback(async () => {
    try {
      setMeta(await api.loadMeta());
      setMetaError("");
    } catch (e) {
      setMetaError(e.message);
    }
  }, []);

  const listRequest = useRef(0);
  const loadReports = useCallback(async (highlight) => {
    const request = ++listRequest.current;
    try {
      const data = await api.request("/api/reports/mine");
      if (request !== listRequest.current) return;
      setReports(data);
      setReportsError("");
      setHighlightId(highlight || null);
    } catch (e) {
      if (request === listRequest.current) setReportsError(e.message);
    }
  }, []);

  // ---------- Witness questions ----------

  function deadlineOf(q) {
    return toDate(q.asked_at).getTime() + q.expires_in_min * 60000;
  }

  function showNext() {
    const now = Date.now();
    queue.current = queue.current.filter((q) => deadlineOf(q) > now);
    setQuestion(queue.current.shift() || null);
  }

  function enqueue(q, isNew) {
    if (seen.current.has(q.request_id) || deadlineOf(q) <= Date.now()) return;
    seen.current.add(q.request_id);
    queue.current.push(q);
    if (isNew) Haptics.notificationAsync(Haptics.NotificationFeedbackType.Warning).catch(() => {});
    if (!state.current.question) showNext();
  }

  async function loadPending() {
    try {
      const pending = await api.request("/api/witness/pending");
      pending.reverse().forEach((q) => enqueue(q, false)); // the server sends newest first
    } catch (e) {
      /* tried again on the next connect */
    }
  }

  // A question that runs out of time closes by itself.
  useEffect(() => {
    if (!question) return undefined;
    const timer = setTimeout(showNext, Math.max(0, deadlineOf(question) - Date.now()));
    return () => clearTimeout(timer);
  }, [question]);

  function answered(q, value, error) {
    if (error) showToast(error, "error");
    else showToast(t(value === "yes" ? "m.thanksYes" : "c.answer.thanks"), "success");
    showNext();
  }

  // ---------- Sharing the location in witness mode ----------

  function shareLocation() {
    const point = currentLocation();
    if (!state.current.witnessOn || !point || !socket.current) return;
    socket.current.send({ type: "location", lat: point.latitude, lng: point.longitude });
  }

  useEffect(() => {
    shareLocation();
  }, [gps, manual, witnessOn]);

  useEffect(() => {
    if (!witnessOn) return undefined;
    // Refresh the GPS and send it again every minute while witness mode is on.
    const timer = setInterval(async () => {
      if (!state.current.manual) await locate();
      shareLocation();
    }, SHARE_EVERY_MS);
    return () => clearInterval(timer);
  }, [witnessOn]);

  // The settings came from the server or changed in the profile. Witness questions turned off:
  // stop sharing the location too, so nothing is sent that would not be used.
  function settingsChanged(value) {
    settings.current = value;
    if (!value.witness_questions && state.current.witnessOn) setWitness(false);
  }

  // The switch on the home screen. Turning it on while the questions are off in the profile
  // means the citizen wants them again, so the setting follows.
  async function switchWitness(on) {
    setWitness(on);
    if (on && settings.current.witness_questions === false) {
      try {
        settings.current = await api.request("/api/me/settings", { method: "PATCH", json: { witness_questions: true } });
        showToast(t("c.witness.backOn"));
      } catch (e) {
        showToast(e.message, "error");
      }
    }
  }

  async function setWitness(on) {
    setWitnessOn(on);
    state.current.witnessOn = on;
    SecureStore.setItemAsync(WITNESS_KEY, on ? "on" : "off").catch(() => {});
    if (on) {
      if (!currentLocation()) {
        const found = await locate();
        if (!found) setPickingLocation(true);
      }
      shareLocation();
    } else if (socket.current) {
      socket.current.send({ type: "location_off" });
    }
  }

  // ---------- Start ----------

  useEffect(() => {
    loadMeta();
    loadReports();
    locate();
    api
      .request("/api/me/profile")
      .then((profile) => settingsChanged(profile.settings))
      .catch(() => {});
    SecureStore.getItemAsync(WITNESS_KEY)
      .then((value) => {
        if (value === "on") {
          setWitnessOn(true);
          state.current.witnessOn = true;
        }
      })
      .catch(() => {});

    socket.current = api.connect({
      onStatus: setOnline,
      onOpen: () => {
        shareLocation();
        loadPending();
        loadReports();
      },
      onEvent: (event, data) => {
        if (event === "report.status") {
          showToast(t("c.statusToast", { status: statusName(data.status, data.status_label) }));
          Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success).catch(() => {});
          loadReports(data.incident_id);
        } else if (event === "witness.question") {
          enqueue(data, true);
        }
      },
    });
    return () => socket.current && socket.current.close();
  }, []);

  async function logout() {
    if (socket.current) {
      socket.current.send({ type: "location_off" });
      socket.current.close();
      socket.current = null;
    }
    await api.logout();
    onLogout();
  }

  async function refresh() {
    setRefreshing(true);
    await Promise.all([loadReports(), meta ? null : loadMeta(), locate()]);
    setRefreshing(false);
  }

  function sentMessage(result) {
    if (result.merged) return t("c.sent.merged");
    if (result.witnesses_asked > 0) return t("c.sent.asked", { people: people(result.witnesses_asked) });
    return t("c.sent.plain");
  }

  useEffect(() => {
    if (reports !== null) firstList.current = false;
  }, [reports]);

  // ---------- Render ----------

  const firstName = (session.user.full_name || "").trim().split(/\s+/)[0];
  // The greeting around the name, so the name alone can be orange: ["Hello, ", ". What…"].
  const greeting = firstName ? t("c.greetingName").split("{name}") : [t("c.greetingNoName"), ""];
  const gpsText = t(gpsState.text) + (gpsState.accuracy ? " · ±" + formatDistance(gpsState.accuracy) : "");
  const radarColor = gpsState.state === "found" ? colors.orange : colors.amber;
  const chipTone =
    gpsState.state === "found" ? [colors.orangeBright, colors.orangeSoft] : gpsState.state === "off" ? [colors.amber, colors.amberSoft] : [colors.inkSoft, colors.tint];
  const witnessPoint = currentLocation();
  const types = meta ? meta.types : [];

  return (
    <View style={{ flex: 1 }}>
      {/* Emergency call bar: red is for emergencies only. */}
      <Pressable
        onPress={() => Linking.openURL("tel:112")}
        style={{ paddingTop: insets.top, backgroundColor: colors.emergencyDeep }}
        accessibilityRole="link"
        accessibilityLabel={t("c.chat.danger")}
      >
        <LinearGradient colors={[colors.emergencyDeep, colors.emergency, colors.emergencyDeep]} start={{ x: 0, y: 0 }} end={{ x: 1, y: 0 }} style={styles.callBar}>
          <Text style={styles.callText}>{t("m.call")}</Text>
          <View style={styles.callPill}>
            <Text style={styles.callPillText}>112</Text>
          </View>
        </LinearGradient>
      </Pressable>

      <View style={styles.header}>
        <Wordmark size={19} />
        <View style={styles.headerRight}>
          <View style={[styles.connDot, { backgroundColor: online ? colors.teal : colors.inkFaint }]} />
          <Text style={styles.connText}>{t(online ? "conn.online" : "conn.connecting")}</Text>
          <ProfileButton user={session.user} onPress={() => setProfileOpen(true)} />
        </View>
      </View>

      <ScrollView
        contentContainerStyle={[styles.main, { paddingBottom: insets.bottom + 40 }]}
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} tintColor={colors.orange} colors={[colors.orange]} />}
      >
        <Rise index={0}>
          <Text style={[text.title, styles.greeting]} accessibilityRole="header">
            {greeting[0]}
            {!!firstName && <Text style={{ color: colors.orange }}>{firstName}</Text>}
            {greeting[1]}
          </Text>
        </Rise>

        {/* Location status, with a small radar. */}
        <Rise index={1}>
        <Eyebrow>{t("c.place")}</Eyebrow>
        <GlowCard style={{ marginBottom: 36 }}>
          <View style={styles.statusRadar}>
            <Radar size={120} color={radarColor} active={gpsState.state !== "off"} />
          </View>
          <View style={styles.statusRow}>
            <View style={[styles.statusIcon, gpsState.state === "found" && { borderColor: colors.orangeLine, backgroundColor: colors.orangeSoft }]}>
              <LineIcon {...ICONS.pin} color={gpsState.state === "found" ? colors.orangeBright : colors.inkSoft} />
            </View>
            <View style={{ flex: 1, paddingRight: 70 }}>
              <Text style={styles.statusSmall}>{t("c.yourLocation")}</Text>
              <Text style={styles.statusText}>{gpsText}</Text>
            </View>
          </View>
          <View style={styles.statusFoot}>
            <View style={[styles.chip, { borderColor: chipTone[0] === colors.inkSoft ? colors.lineStrong : alpha(chipTone[0], 0.35), backgroundColor: chipTone[1] }]}>
              <Text style={[styles.chipText, { color: chipTone[0] }]}>{gpsState.chip ? t(gpsState.chip) : "GPS"}</Text>
            </View>
            <View style={[styles.chip, { borderColor: colors.orangeLine, backgroundColor: colors.orangeSoft }]}>
              <Text style={[styles.chipText, { color: colors.orangeBright }]}>{t("c.direct")}</Text>
            </View>
          </View>
        </GlowCard>
        </Rise>

        <Rise index={2}>
          <StepLabel number="01">{t("c.step1")}</StepLabel>
          <Text style={[text.hint, styles.lead]}>{t("c.step1.hint")}</Text>
        </Rise>

        {!!metaError && (
          <View style={{ gap: 10, marginBottom: 12 }}>
            <Text style={text.error}>{metaError}</Text>
            <Button variant="ghost" title={t("m.retry")} onPress={loadMeta} />
          </View>
        )}
        <View style={styles.grid}>
          {types.map((type, i) => (
            <TypeTile
              key={type.key}
              type={type}
              index={i}
              onPress={() => {
                setReportOpenCount((n) => n + 1);
                setReportType(type);
              }}
            />
          ))}
        </View>

        <StepLabel number="02" style={{ marginTop: 40 }}>
          {t("c.step2")}
        </StepLabel>
        <View style={[styles.witness, witnessOn && styles.witnessOn]}>
          <View style={styles.witnessHead}>
            <View style={styles.witnessIcon}>
              <LineIcon {...ICONS.eye} size={20} color={witnessOn ? colors.orangeBright : colors.inkSoft} />
            </View>
            <Text style={styles.witnessTitle}>{t("c.witness.title")}</Text>
            <Switch
              value={witnessOn}
              onValueChange={switchWitness}
              trackColor={{ false: colors.well, true: colors.orange }}
              thumbColor="#ffffff"
              ios_backgroundColor={colors.well}
              accessibilityLabel={t("c.witness.title")}
            />
          </View>
          <Text style={styles.witnessText}>{t("c.witness.text")}</Text>
          <View style={styles.witnessFoot}>
            <Text style={[text.hint, { flex: 1 }]}>
              {t("c.witness.loc")}{" "}
              <Text style={{ color: witnessPoint ? colors.orangeBright : colors.ink, fontFamily: fonts.semibold }}>
                {t(manual ? "m.witness.manual" : gps ? "c.witness.gps" : "c.witness.unknown")}
              </Text>
            </Text>
            <Button variant="ghost" title={t("c.pickOnMap")} onPress={() => setPickingLocation(true)} textStyle={{ fontSize: fs(14) }} style={{ marginTop: 10 }} />
          </View>
        </View>

        <StepLabel number="03" style={{ marginTop: 40 }}>
          {t("c.step3")}
        </StepLabel>
        <View style={styles.sectionTitle}>
          <Text style={[text.title, styles.h2]} accessibilityRole="header">
            {t("c.myReports")}
          </Text>
          {!!reports?.length && <Text style={[text.number, styles.count]}>{reports.length}</Text>}
        </View>
        {!!reportsError && <Text style={text.error}>{reportsError}</Text>}
        {reports === null && !reportsError && <Text style={text.hint}>{t("common.loading")}</Text>}
        {reports && reports.length === 0 && (
          <View style={styles.empty}>
            <Text style={[text.hint, { textAlign: "center" }]}>{t("c.noReports")}</Text>
          </View>
        )}
        <View style={{ gap: 10 }}>
          {(reports || []).map((report, i) => (
            <ReportCard
              key={report.id}
              report={report}
              type={meta?.byKey[report.type]}
              highlight={report.incident_id === highlightId}
              initial={firstList.current}
              index={i}
            />
          ))}
        </View>
      </ScrollView>

      <ReportSheet
        key={reportOpenCount}
        type={reportType}
        start={currentLocation()}
        onClose={() => setReportType(null)}
        onSent={(result) => {
          setReportType(null);
          setSentText(sentMessage(result));
          loadReports();
        }}
      />
      <SentSheet message={sentText} onClose={() => setSentText(null)} />
      <ProfileScreen
        visible={profileOpen}
        onClose={() => setProfileOpen(false)}
        onLogout={() => {
          setProfileOpen(false);
          logout();
        }}
        onSettings={settingsChanged}
      />
      <LocationSheet
        visible={pickingLocation}
        start={currentLocation()}
        onPick={(point) => setManual(point)}
        onUseGps={async () => {
          setManual(null);
          return locate();
        }}
        onClose={() => setPickingLocation(false)}
      />
      <QuestionSheet
        question={question}
        type={question && meta ? meta.byKey[question.type] : null}
        deadline={question ? deadlineOf(question) : 0}
        onAnswered={answered}
        onSkip={showNext}
      />

      <Toast toast={toast} />
    </View>
  );
}

const styles = createStyles(() => ({
  callBar: { flexDirection: "row", alignItems: "center", justifyContent: "center", gap: 12, minHeight: 46, paddingHorizontal: 16, paddingVertical: 8 },
  callText: { color: colors.onEmergency, fontFamily: fonts.semibold, fontSize: 15, flexShrink: 1 },
  callPill: { paddingHorizontal: 12, paddingVertical: 1, borderRadius: 999, backgroundColor: colors.onEmergency },
  callPillText: { color: colors.emergencyDeep, fontFamily: fonts.bold, fontSize: 16 },

  header: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: 16,
    paddingVertical: 10,
    borderBottomWidth: 1,
    borderBottomColor: colors.line,
    backgroundColor: colors.headerBg,
  },
  headerRight: { flexDirection: "row", alignItems: "center", gap: 8 },
  connDot: { width: 8, height: 8, borderRadius: 4 },
  connText: { color: colors.inkSoft, fontFamily: fonts.medium, fontSize: 13 },

  main: { paddingHorizontal: 16, paddingTop: 30 },
  greeting: { fontSize: 42, lineHeight: 44, marginBottom: 30 },
  lead: { fontSize: 15, color: colors.inkSoft, marginBottom: 16 },

  statusRadar: { position: "absolute", top: -2, right: -10 },
  statusRow: { flexDirection: "row", alignItems: "center", gap: 14 },
  statusIcon: {
    width: 48,
    height: 48,
    borderRadius: 14,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface2,
    alignItems: "center",
    justifyContent: "center",
  },
  statusSmall: { color: colors.inkFaint, fontFamily: fonts.regular, fontSize: 13 },
  statusText: { color: colors.ink, fontFamily: fonts.semibold, fontSize: 17 },
  statusFoot: { flexDirection: "row", flexWrap: "wrap", gap: 8, marginTop: 16 },
  chip: { paddingHorizontal: 11, paddingVertical: 4, borderRadius: 999, borderWidth: 1 },
  chipText: { fontFamily: fonts.medium, fontSize: 12 },

  grid: { flexDirection: "row", flexWrap: "wrap", justifyContent: "space-between", rowGap: 12 },
  tileWrap: { width: "48.5%" },
  tile: {
    minHeight: 140,
    padding: 16,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
    overflow: "hidden",
    justifyContent: "space-between",
  },
  tilePressed: { borderColor: colors.orangeLineStrong, transform: [{ translateY: 1 }] },
  tileTop: { flexDirection: "row", justifyContent: "space-between", alignItems: "flex-start" },
  tileLabel: { color: colors.ink, fontFamily: fonts.semibold, fontSize: 16, lineHeight: 20, marginTop: 24 },
  urgent: { flexDirection: "row", alignItems: "center", gap: 5 },
  urgentDot: { width: 6, height: 6, borderRadius: 3, backgroundColor: colors.red },
  urgentText: { color: colors.redText, fontFamily: fonts.semibold, fontSize: 12 },

  witness: {
    padding: 18,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
    overflow: "hidden",
  },
  witnessOn: { borderColor: colors.orangeLineStrong, shadowColor: colors.orange, shadowOpacity: 0.3, shadowRadius: 20, shadowOffset: { width: 0, height: 10 }, elevation: 6 },
  witnessHead: { flexDirection: "row", alignItems: "center", gap: 12 },
  witnessIcon: {
    width: 40,
    height: 40,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface2,
    alignItems: "center",
    justifyContent: "center",
  },
  witnessTitle: { flex: 1, color: colors.ink, fontFamily: fonts.bold, fontSize: 18, letterSpacing: -0.2 },
  witnessText: { color: colors.inkSoft, fontFamily: fonts.regular, fontSize: 14, lineHeight: 21, marginTop: 12, marginBottom: 14 },
  witnessFoot: { paddingTop: 12, borderTopWidth: 1, borderTopColor: colors.line },

  sectionTitle: { flexDirection: "row", alignItems: "baseline", justifyContent: "space-between", marginBottom: 16 },
  h2: { fontSize: 38, lineHeight: 40 },
  count: { color: colors.orangeBright, fontSize: 28 },
  empty: { padding: 22, borderRadius: 16, borderWidth: 1, borderStyle: "dashed", borderColor: colors.lineStrong },

  // A thin line and no heavy shadow, so a long list scrolls smoothly; the glow is only for a moment.
  report: {
    paddingVertical: 16,
    paddingRight: 16,
    paddingLeft: 20,
    borderRadius: 16,
    borderWidth: 1,
    backgroundColor: colors.surface,
    shadowColor: colors.orange,
    shadowRadius: 18,
    shadowOffset: { width: 0, height: 0 },
  },
  reportBar: { position: "absolute", left: 0, top: 16, bottom: 16, width: 3, borderTopRightRadius: 3, borderBottomRightRadius: 3 },
  reportTop: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: 10 },
  reportType: { flex: 1, color: colors.ink, fontFamily: fonts.semibold, fontSize: 16 },
  pill: { paddingHorizontal: 10, paddingVertical: 3, borderRadius: 999, borderWidth: 1 },
  pillText: { fontFamily: fonts.semibold, fontSize: 12 },
  reportDesc: { color: colors.inkSoft, fontFamily: fonts.regular, fontSize: 15, lineHeight: 21, marginTop: 6 },

  track: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginTop: 16, marginBottom: 2 },
  trackLineWrap: { position: "absolute", left: DOT / 2, right: DOT / 2, top: DOT / 2 },
  trackLine: { position: "absolute", left: 0, right: 0, height: 1, backgroundColor: colors.lineStrong },
  trackLineDone: { right: undefined, backgroundColor: colors.orange },
  trackDot: {
    width: DOT,
    height: DOT,
    borderRadius: DOT / 2,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
    alignItems: "center",
    justifyContent: "center",
  },
  trackDotDone: { borderColor: colors.orange, backgroundColor: colors.orange },
  trackDotCurrent: { borderWidth: 2, borderColor: colors.orange, shadowColor: colors.orange, shadowOpacity: 0.6, shadowRadius: 6, shadowOffset: { width: 0, height: 0 } },
  trackDotStopped: { borderColor: colors.red, backgroundColor: colors.red },
  reportMeta: { color: colors.inkFaint, fontFamily: fonts.regular, fontSize: 13, marginTop: 10 },
}));
