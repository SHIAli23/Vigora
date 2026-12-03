// Operator 112 on the phone: the same panel as the web, stacked. Live stats, the map with
// incidents and teams, the incident queue by urgency and the detail area.

import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Animated, Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from "react-native";
import { useSafeAreaInsets } from "react-native-safe-area-context";
import MapView, { Marker } from "react-native-maps";
import * as Haptics from "expo-haptics";

import * as api from "./api";
import IncidentDetail from "./IncidentDetail";
import ProfileScreen, { ProfileButton } from "./ProfileScreen";
import { people, statusName, timeAgo, typeName } from "./format";
import { label, t } from "./i18n";
import { SOFIA, mapTheme } from "./sheets";
import { alpha, colors, createStyles, fonts } from "./theme";
import { Button, Eyebrow, ICONS, LineIcon, Rise, Toast, Wordmark, text, useReducedMotion } from "./ui";

const STATS_EVERY_MS = 15000;
const INCIDENTS_EVERY_MS = 30000; // waiting time raises the urgency, so reload now and then
const OPEN_STATUSES = ["new", "assigned", "accepted", "on_scene"];
const LEVEL_ORDER = { low: 0, medium: 1, high: 2, critical: 3 };
// The same levels as the web panel: red, orange, amber, grey.
// A function, so the colors are read in the current theme.
const levelColors = () => ({
  critical: colors.red,
  high: colors.orange,
  medium: colors.amber,
  low: colors.inkFaint,
});

// Orange as text on dark: the brighter one, so it stays readable.
function levelText(color) {
  return color === colors.orange ? colors.orangeBright : color;
}

// Seconds as "45 s" or "3 min"; "—" when there is nothing to measure yet.
function formatWait(seconds) {
  if (seconds == null) return "—";
  if (seconds < 60) return t("o.wait.s", { value: seconds });
  return t("o.wait.min", { value: Math.round(seconds / 60) });
}

function levelWord(level) {
  return label("level", level, level);
}

// The highest urgency first; equal urgency: the one waiting longest first.
function sortIncidents(map) {
  return Array.from(map.values()).sort((a, b) => {
    if (b.urgency !== a.urgency) return b.urgency - a.urgency;
    return a.created_at < b.created_at ? -1 : a.created_at > b.created_at ? 1 : 0;
  });
}

// ---------- Stats ----------

// One number of the top bar. It flashes orange for a moment when it changes.
function Stat({ label, value, alert }) {
  const reduce = useReducedMotion();
  const flash = useRef(new Animated.Value(0)).current;
  const previous = useRef(value);
  useEffect(() => {
    if (!reduce && previous.current !== value && previous.current !== "—") {
      flash.setValue(1);
      Animated.timing(flash, { toValue: 0, duration: 1200, useNativeDriver: false }).start();
    }
    previous.current = value;
  }, [value]);

  const color = alert ? colors.redText : colors.ink;
  return (
    <View style={[styles.stat, alert && styles.statAlert]}>
      <Text style={[styles.statLabel, alert && { color: colors.redText }]} numberOfLines={1}>
        {label.toUpperCase()}
      </Text>
      <Animated.Text
        style={[text.number, styles.statValue, { color: flash.interpolate({ inputRange: [0, 1], outputRange: [color, colors.orangeBright] }) }]}
      >
        {value}
      </Animated.Text>
    </View>
  );
}

// ---------- Map markers ----------

// A team: a square with a letter, orange when free, grey when busy.
function TeamMarker({ team }) {
  const busy = team.status !== "available";
  const letter = label("teamLetter", team.kind, (team.name || "?").charAt(0).toUpperCase());
  return (
    <Marker
      coordinate={{ latitude: team.lat, longitude: team.lng }}
      title={team.name}
      description={t(busy ? "o.teamBusy" : "o.teamFree")}
      anchor={{ x: 0.5, y: 0.5 }}
      zIndex={1}
    >
      <View style={[styles.team, busy && styles.teamBusy]}>
        <Text style={[styles.teamLetter, busy && { color: colors.inkFaint }]}>{letter}</Text>
      </View>
    </Marker>
  );
}

// An incident: a dot in the type color, with a red halo when critical and an orange ring
// when selected. Critical ones lie on top, the selected one above all.
function IncidentMarker({ incident, type, selected, onPress }) {
  const color = type?.color || colors.inkFaint;
  const critical = incident.level === "critical";
  const z = 10 + LEVEL_ORDER[incident.level] * 1000 + Math.round(incident.urgency) + (selected ? 10000 : 0);
  return (
    <Marker
      coordinate={{ latitude: incident.lat, longitude: incident.lng }}
      title={typeName(incident.type, incident.type_label)}
      description={t("o.urgencyLine", { score: Math.round(incident.urgency), level: levelWord(incident.level) })}
      anchor={{ x: 0.5, y: 0.5 }}
      zIndex={z}
      onPress={onPress}
    >
      <View style={[styles.incidentWrap, selected && styles.incidentSelected]}>
        <View style={[styles.incidentHalo, critical && { backgroundColor: alpha(colors.red, 0.35) }]}>
          <View style={[styles.incident, { backgroundColor: color }]} />
        </View>
      </View>
    </Marker>
  );
}

// ---------- Ticket ----------

function Pill({ label, tone }) {
  const tones = {
    green: [colors.orangeBright, colors.orangeSoft, colors.orangeLine],
    red: [colors.redText, colors.redSoft, alpha(colors.red, 0.35)],
    blue: [colors.blueText, colors.blueSoft, colors.lineStrong],
    neutral: [colors.inkSoft, colors.blueSoft, colors.line],
  };
  const [color, bg, border] = tones[tone] || tones.neutral;
  return (
    <View style={[styles.pill, { backgroundColor: bg, borderColor: border }]}>
      <Text style={[styles.pillText, { color }]}>{label}</Text>
    </View>
  );
}

function Ticket({ incident, selected, changedAt, onPress }) {
  const reduce = useReducedMotion();
  const flash = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    if (!changedAt || reduce) return;
    flash.setValue(1);
    Animated.timing(flash, { toValue: 0, duration: 1500, useNativeDriver: false }).start();
  }, [changedAt]);

  const level = levelColors()[incident.level] || colors.inkFaint;
  const pills = [];
  if (incident.confirmed) {
    pills.push(<Pill key="c" tone="green" label={t("o.confirmedBy", { people: people(incident.reports_count - 1 + incident.witness_yes) })} />);
  } else if (incident.witnesses_asked > 0) {
    pills.push(<Pill key="w" label={t("o.waitingWitnesses", { count: incident.witnesses_asked })} />);
  }
  if (incident.witness_no > 0) pills.push(<Pill key="n" tone="red" label={t("o.deniedBy", { people: people(incident.witness_no) })} />);
  if (incident.has_photo) pills.push(<Pill key="p" label={t("o.pill.photo")} />);
  if (incident.assigned_team) pills.push(<Pill key="s" tone="blue" label={statusName(incident.status, incident.status_label)} />);

  return (
    <Pressable onPress={onPress} accessibilityRole="button" accessibilityState={{ selected }}>
      <Animated.View
        style={[
          styles.ticket,
          { borderLeftColor: level },
          selected && styles.ticketSelected,
          {
            backgroundColor: flash.interpolate({ inputRange: [0, 1], outputRange: [selected ? colors.surface3 : colors.surface, alpha(colors.orange, 0.22)] }),
            shadowOpacity: flash.interpolate({ inputRange: [0, 1], outputRange: [0, 0.6] }),
          },
        ]}
      >
        <View style={[styles.score, { backgroundColor: level === colors.inkFaint ? colors.blueSoft : alpha(level, 0.15) }]}>
          <Text style={[text.number, styles.scoreNumber, { color: levelText(level) }]}>{Math.round(incident.urgency)}</Text>
          <Text style={[styles.scoreWord, { color: levelText(level) }]}>{levelWord(incident.level)}</Text>
        </View>
        <View style={{ flex: 1, minWidth: 0 }}>
          <View style={styles.ticketTop}>
            <Text style={styles.ticketType} numberOfLines={1}>
              {typeName(incident.type, incident.type_label)}
            </Text>
            <Text style={styles.ticketTime}>{timeAgo(incident.created_at)}</Text>
          </View>
          <Text style={styles.ticketPeople}>
            {incident.people_affected > 0 ? t("o.affected", { count: incident.people_affected }) : t("o.affectedUnknown")}
          </Text>
          {pills.length > 0 && <View style={styles.pills}>{pills}</View>}
        </View>
      </Animated.View>
    </Pressable>
  );
}

// ---------- Screen ----------

export default function OperatorScreen({ onLogout }) {
  const insets = useSafeAreaInsets();
  const [stats, setStats] = useState(null);
  const [teams, setTeams] = useState([]);
  const [meta, setMeta] = useState(null);
  const [incidents, setIncidents] = useState(new Map()); // id -> summary
  const [selectedId, setSelectedId] = useState(null);
  const [detailId, setDetailId] = useState(null); // the incident open in the detail sheet
  const [detailVersion, setDetailVersion] = useState(0); // bumped to load the detail again
  const detailIdRef = useRef(null);
  detailIdRef.current = detailId;
  const [changed, setChanged] = useState({}); // id -> time of the last live change
  const [online, setOnline] = useState(false);
  const [toast, setToast] = useState(null);
  const [refreshing, setRefreshing] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const socket = useRef(null);
  const mapRef = useRef(null);
  const statsRequest = useRef(0);
  const incidentsRequest = useRef(0);

  const showToast = (text, tone) => setToast({ text, tone, id: Date.now() });

  const loadStats = useCallback(async () => {
    const request = ++statsRequest.current;
    try {
      const data = await api.request("/api/stats");
      if (request === statsRequest.current) setStats(data);
    } catch (e) {
      /* The next round tries again; the connection status shows the problem. */
    }
  }, []);

  const loadTeams = useCallback(async () => {
    try {
      setTeams(await api.request("/api/teams"));
    } catch (e) {
      showToast(e.message, "error");
    }
  }, []);

  const loadIncidents = useCallback(async () => {
    const request = ++incidentsRequest.current;
    try {
      const list = await api.request("/api/incidents");
      if (request !== incidentsRequest.current) return;
      const map = new Map(list.map((i) => [i.id, i]));
      setIncidents(map);
      setSelectedId((id) => (id !== null && map.has(id) ? id : null));
    } catch (e) {
      if (request === incidentsRequest.current) showToast(e.message, "error");
    }
  }, []);

  // An incident from a live event: add or update it, or drop it once it is closed.
  const applyIncident = useCallback((incident, isNew) => {
    incidentsRequest.current++; // a list still loading is older than this event
    const closed = !OPEN_STATUSES.includes(incident.status);
    setIncidents((old) => {
      const map = new Map(old);
      if (closed) map.delete(incident.id);
      else map.set(incident.id, incident);
      return map;
    });
    if (closed) setSelectedId((id) => (id === incident.id ? null : id));
    else setChanged((old) => ({ ...old, [incident.id]: Date.now() }));
    if (incident.id === detailIdRef.current) setDetailVersion((n) => n + 1);
    if (isNew && incident.level === "critical") {
      showToast(t("o.newCritical", { type: typeName(incident.type, incident.type_label) }), "error");
      Haptics.notificationAsync(Haptics.NotificationFeedbackType.Warning).catch(() => {});
    }
  }, []);

  const clearIncidents = useCallback(() => {
    incidentsRequest.current++;
    setIncidents(new Map());
    setSelectedId(null);
    setDetailId(null);
    setChanged({});
  }, []);

  useEffect(() => {
    api.loadMeta().then(setMeta).catch(() => {});
    loadStats();
    loadTeams();
    loadIncidents();
    const statsTimer = setInterval(loadStats, STATS_EVERY_MS);
    const incidentsTimer = setInterval(loadIncidents, INCIDENTS_EVERY_MS);

    socket.current = api.connect({
      onStatus: setOnline,
      // After every (re)connect: pick up what happened while offline.
      onOpen: () => {
        loadStats();
        loadTeams();
        loadIncidents();
        setDetailVersion((n) => n + 1);
      },
      onEvent: (event, data) => {
        if (event === "incident.created" || event === "incident.updated") {
          applyIncident(data, event === "incident.created");
          loadStats();
        } else if (event === "team.updated") {
          setTeams((list) => list.map((team) => (team.id === data.id ? data : team)));
          loadStats();
          setDetailVersion((n) => n + 1); // the free teams to choose from may have changed
        } else if (event === "demo.reset") {
          clearIncidents();
          loadStats();
          loadTeams();
        }
      },
    });
    return () => {
      clearInterval(statsTimer);
      clearInterval(incidentsTimer);
      statsRequest.current++;
      incidentsRequest.current++;
      if (socket.current) socket.current.close();
    };
  }, []);

  function select(incident) {
    setSelectedId(incident.id);
    setDetailId(incident.id);
    mapRef.current?.animateToRegion(
      { latitude: incident.lat, longitude: incident.lng, latitudeDelta: 0.03, longitudeDelta: 0.03 },
      400
    );
  }

  function confirmReset() {
    Alert.alert(
      t("o.reset.title"),
      t("o.reset.text"),
      [
        { text: t("common.cancel"), style: "cancel" },
        {
          text: t("o.reset.confirm"),
          style: "destructive",
          onPress: async () => {
            try {
              await api.request("/api/demo/reset", { method: "POST" });
              showToast(t("o.resetDone"), "success");
              clearIncidents();
              loadStats();
              loadTeams();
            } catch (e) {
              showToast(e.message, "error");
            }
          },
        },
      ]
    );
  }

  async function logout() {
    if (socket.current) socket.current.close();
    socket.current = null;
    await api.logout();
    onLogout();
  }

  async function refresh() {
    setRefreshing(true);
    await Promise.all([loadStats(), loadTeams(), loadIncidents()]);
    setRefreshing(false);
  }

  const s = stats || {};
  const v = (value) => (stats ? String(value) : "—");
  const critical = stats ? stats.critical : 0;
  const queue = sortIncidents(incidents);

  return (
    <View style={{ flex: 1 }}>
      <View style={[styles.header, { paddingTop: insets.top + 10 }]}>
        <View style={styles.brand}>
          <Wordmark size={19} />
          <Text style={styles.role}>{t("role.operator")}</Text>
        </View>
        <View style={styles.headerRight}>
          <View style={[styles.connDot, { backgroundColor: online ? colors.orange : colors.red }]} />
          <Text style={styles.connText}>{t(online ? "conn.online" : "conn.offline")}</Text>
          <ProfileButton user={api.getSession()?.user} onPress={() => setProfileOpen(true)} />
        </View>
      </View>

      <ScrollView
        contentContainerStyle={{ paddingBottom: insets.bottom + 32 }}
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} tintColor={colors.orange} colors={[colors.orange]} />}
      >
        <Rise index={0} style={styles.stats}>
          <Stat label={t("top.stat.open")} value={v(s.open)} />
          <Stat label={t("top.stat.critical")} value={v(s.critical)} alert={critical > 0} />
          <Stat label={t("top.stat.confirmed")} value={v(s.confirmed)} />
          <Stat label={t("top.stat.confirmTime")} value={stats ? formatWait(s.avg_seconds_to_confirmation) : "—"} />
          <Stat label={t("top.stat.teams")} value={stats ? s.teams_available + "/" + s.teams_total : "—"} />
          {/* "online" counts open connections per role, e.g. {"operator": 1, "citizen": 3}. */}
          <Stat label={t("top.stat.online")} value={v((s.online && s.online.citizen) || 0)} />
        </Rise>

        <View style={styles.mapBox}>
          <MapView
            ref={mapRef}
            style={StyleSheet.absoluteFill}
            initialRegion={{ ...SOFIA, latitudeDelta: 0.09, longitudeDelta: 0.09 }}
            {...mapTheme()}
            toolbarEnabled={false}
          >
            {teams.map((team) => (
              <TeamMarker key={"t" + team.id} team={team} />
            ))}
            {queue.map((incident) => (
              <IncidentMarker
                key={"i" + incident.id}
                incident={incident}
                type={meta?.byKey[incident.type]}
                selected={incident.id === selectedId}
                onPress={() => select(incident)}
              />
            ))}
          </MapView>
        </View>
        <View style={styles.legend}>
          {(meta ? meta.types : []).map((type) => (
            <View key={type.key} style={styles.legendItem}>
              <View style={[styles.legendDot, { backgroundColor: type.color }]} />
              <Text style={styles.legendText}>{typeName(type.key, type.label)}</Text>
            </View>
          ))}
          <View style={styles.legendItem}>
            <View style={styles.legendTeam}>
              <Text style={styles.legendTeamText}>{t("teamLetter.medical")}</Text>
            </View>
            <Text style={styles.legendText}>{t("o.legendTeam")}</Text>
          </View>
        </View>

        <Rise index={1} style={styles.section}>
          <Eyebrow style={{ paddingHorizontal: 4 }}>{t("m.queue")}</Eyebrow>
          <View style={styles.sectionHead}>
            <Text style={[text.title, styles.h2]} accessibilityRole="header">
              {t("o.queue")}
            </Text>
            {queue.length > 0 && <Text style={[text.number, styles.count]}>{queue.length}</Text>}
          </View>
          {queue.length === 0 ? (
            <View style={styles.empty}>
              <Text style={styles.emptyTitle}>{t("o.queue.empty")}</Text>
              <Text style={[text.hint, { textAlign: "center" }]}>{t("o.queue.emptyHint")}</Text>
            </View>
          ) : (
            <View style={{ gap: 8 }}>
              {queue.map((incident) => (
                <Ticket
                  key={incident.id}
                  incident={incident}
                  selected={incident.id === selectedId}
                  changedAt={changed[incident.id]}
                  onPress={() => select(incident)}
                />
              ))}
            </View>
          )}
        </Rise>

        <View style={styles.section}>
          <View style={styles.detail}>
            <View style={styles.detailIcon}>
              <LineIcon {...ICONS.pin} size={26} color={colors.inkFaint} strokeWidth={1.6} />
            </View>
            <Text style={[text.title, styles.detailTitle]}>{t("o.empty.title")}</Text>
            <Text style={[text.hint, { textAlign: "center", maxWidth: 280 }]}>
              {t("m.empty.text")}
            </Text>
          </View>
        </View>

        <View style={styles.section}>
          <Button variant="ghost" title={t("top.resetDemo")} onPress={confirmReset} />
        </View>
      </ScrollView>

      <IncidentDetail
        incidentId={detailId}
        version={detailVersion}
        onClose={() => setDetailId(null)}
        onChanged={(summary) => {
          applyIncident(summary, false);
          loadStats();
        }}
      />

      <ProfileScreen
        visible={profileOpen}
        onClose={() => setProfileOpen(false)}
        onLogout={() => {
          setProfileOpen(false);
          logout();
        }}
      />

      <Toast toast={toast} />
    </View>
  );
}

const styles = createStyles(() => ({
  header: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "space-between",
    paddingHorizontal: 16,
    paddingBottom: 10,
    borderBottomWidth: 1,
    borderBottomColor: colors.line,
    backgroundColor: colors.surface,
  },
  brand: { flexDirection: "row", alignItems: "center", gap: 10 },
  role: { paddingLeft: 10, borderLeftWidth: 1, borderLeftColor: colors.lineStrong, color: colors.inkSoft, fontFamily: fonts.semibold, fontSize: 13 },
  headerRight: { flexDirection: "row", alignItems: "center", gap: 7 },
  connDot: { width: 8, height: 8, borderRadius: 4 },
  connText: { color: colors.inkSoft, fontFamily: fonts.medium, fontSize: 12 },

  stats: { flexDirection: "row", flexWrap: "wrap", gap: 6, padding: 12 },
  stat: {
    flexBasis: "31.5%",
    flexGrow: 1,
    paddingVertical: 7,
    paddingHorizontal: 10,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: colors.line,
    backgroundColor: colors.surface,
  },
  statAlert: { borderColor: alpha(colors.red, 0.55), backgroundColor: colors.redSoft },
  statLabel: { color: colors.inkFaint, fontFamily: fonts.medium, fontSize: 9, letterSpacing: 1.4 },
  statValue: { fontSize: 24, lineHeight: 28, marginTop: 2 },

  mapBox: { height: 340, borderTopWidth: 1, borderBottomWidth: 1, borderColor: colors.line, backgroundColor: colors.surface2 },
  legend: { flexDirection: "row", flexWrap: "wrap", gap: 6, columnGap: 14, paddingHorizontal: 16, paddingVertical: 10 },
  legendItem: { flexDirection: "row", alignItems: "center", gap: 6 },
  legendDot: { width: 10, height: 10, borderRadius: 5 },
  legendText: { color: colors.inkSoft, fontFamily: fonts.regular, fontSize: 12 },
  legendTeam: {
    width: 16,
    height: 16,
    borderRadius: 4,
    borderWidth: 2,
    borderColor: colors.orange,
    backgroundColor: colors.markerBg,
    alignItems: "center",
    justifyContent: "center",
  },
  legendTeamText: { color: colors.orangeBright, fontFamily: fonts.bold, fontSize: 8 },

  team: {
    width: 24,
    height: 24,
    borderRadius: 5,
    borderWidth: 2,
    borderColor: colors.orange,
    backgroundColor: colors.markerBg,
    alignItems: "center",
    justifyContent: "center",
  },
  teamBusy: { borderColor: colors.inkFaint },
  teamLetter: { color: colors.orangeBright, fontFamily: fonts.bold, fontSize: 11 },

  incidentWrap: { padding: 3, borderRadius: 20, borderWidth: 3, borderColor: "transparent" },
  incidentSelected: { borderColor: colors.orange },
  incidentHalo: { width: 34, height: 34, borderRadius: 17, alignItems: "center", justifyContent: "center" },
  incident: { width: 22, height: 22, borderRadius: 11, borderWidth: 2, borderColor: colors.ink },

  section: { paddingHorizontal: 12, marginTop: 24 },
  sectionHead: { flexDirection: "row", alignItems: "baseline", justifyContent: "space-between", marginBottom: 14, paddingHorizontal: 4 },
  h2: { flex: 1, fontSize: 32, lineHeight: 36 },
  count: { color: colors.orangeBright, fontSize: 26 },
  empty: { padding: 22, borderRadius: 14, borderWidth: 1, borderStyle: "dashed", borderColor: colors.lineStrong, alignItems: "center", gap: 6 },
  emptyTitle: { color: colors.ink, fontFamily: fonts.medium, fontSize: 15 },

  ticket: {
    flexDirection: "row",
    gap: 12,
    padding: 10,
    paddingRight: 12,
    borderRadius: 14,
    borderWidth: 1,
    borderLeftWidth: 3,
    borderColor: colors.lineStrong,
    shadowColor: colors.orange,
    shadowRadius: 16,
    shadowOffset: { width: 0, height: 0 },
  },
  ticketSelected: { borderColor: colors.orange },
  score: { width: 66, borderRadius: 12, alignItems: "center", justifyContent: "center", paddingVertical: 6 },
  scoreNumber: { fontSize: 28, lineHeight: 32 },
  scoreWord: { fontFamily: fonts.semibold, fontSize: 9, letterSpacing: 1, textTransform: "uppercase", marginTop: 2 },
  ticketTop: { flexDirection: "row", alignItems: "baseline", justifyContent: "space-between", gap: 8 },
  ticketType: { flex: 1, color: colors.ink, fontFamily: fonts.semibold, fontSize: 16 },
  ticketTime: { color: colors.inkFaint, fontFamily: fonts.regular, fontSize: 12 },
  ticketPeople: { color: colors.inkSoft, fontFamily: fonts.regular, fontSize: 13, marginTop: 2 },
  pills: { flexDirection: "row", flexWrap: "wrap", gap: 4, marginTop: 6 },
  pill: { paddingHorizontal: 8, paddingVertical: 1, borderRadius: 999, borderWidth: 1 },
  pillText: { fontFamily: fonts.semibold, fontSize: 12 },

  detail: {
    alignItems: "center",
    padding: 24,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
  },
  detailIcon: {
    width: 56,
    height: 56,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface2,
    alignItems: "center",
    justifyContent: "center",
    marginBottom: 14,
  },
  detailTitle: { fontSize: 26, lineHeight: 30, marginBottom: 6 },
}));
