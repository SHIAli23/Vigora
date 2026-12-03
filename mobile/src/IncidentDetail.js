// The selected incident for the operator on the phone: urgency, witnesses, teams to send,
// reports, photos, actions and history. Shown as a bottom sheet.

import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, Image, Modal, Pressable, StyleSheet, Text, View } from "react-native";

import * as api from "./api";
import { clock, formatDistance, statusName, typeName } from "./format";
import { has, label, onLanguageSaved, t } from "./i18n";
import { alpha, colors, createStyles, fonts, fs } from "./theme";
import { Button, Eyebrow, Sheet, Toast, text } from "./ui";

const OPEN_STATUSES = ["new", "assigned", "accepted", "on_scene"];
// The same levels as the operator panel: red, orange, amber, grey.
const levelColors = () => ({ critical: colors.red, high: colors.orange, medium: colors.amber, low: colors.inkFaint });

// An urgency reason by the key the server sends with it; an unknown one keeps its own label.
function reasonText(item) {
  if (!item.key || !has("urgency." + item.key)) return item.label;
  const params = { ...(item.params || {}) };
  if (item.key === "type") params.type = typeName(params.type, params.type);
  return t("urgency." + item.key, params);
}

// A history line by its key, like the web panel; an unknown one keeps the server's text.
function historyText(event) {
  if (!event.key || event.key === "other" || !has("history." + event.key)) return event.text;
  const p = event.params || {};
  const values = { ...p };
  if (event.key === "report") values.type = typeName(p.type, p.label);
  if (event.key === "witnessAnswer") {
    values.distance = formatDistance(p.distance);
    values.answer = t("history.witness." + (p.answer || ""));
  }
  if (event.key === "guideAnswer") values.answer = t("history.answer." + p.answer) + (p.text ? ": " + p.text : "");
  if (event.key === "danger") values.flags = p.flags || t("history.dangerUrgent");
  if (event.key === "teamStatus") values.status = statusName(p.status, p.status).toLowerCase();
  return t("history." + event.key, values);
}

function Section({ title, children }) {
  return (
    <View style={styles.section}>
      <Eyebrow style={styles.sectionTitle}>{title}</Eyebrow>
      {children}
    </View>
  );
}

// A photo from the server; the endpoint needs the login, so the token goes in the headers.
function photoSource(name) {
  const session = api.getSession();
  return {
    uri: api.getServer() + "/api/photos/" + encodeURIComponent(name),
    headers: session ? { Authorization: "Bearer " + session.access_token } : {},
  };
}

// incidentId: the incident to show, or null. version: changes when the incident or a team
// changed, so the detail loads again. onChanged(summary): after an action.
export default function IncidentDetail({ incidentId, version, onClose, onChanged }) {
  const [toast, setToast] = useState(null);
  const showToast = (text, tone) => setToast({ text, tone, id: Date.now() });
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [photo, setPhoto] = useState(null);
  const request = useRef(0);

  const load = useCallback(async () => {
    if (incidentId === null) return;
    const mine = ++request.current;
    try {
      const data = await api.request("/api/incidents/" + incidentId);
      if (mine !== request.current) return;
      setDetail(data);
      setError("");
    } catch (e) {
      if (mine !== request.current) return;
      if (e.status === 404) onClose(); // deleted, e.g. by a demo reset
      else setError(e.message);
    }
  }, [incidentId]);

  // The profile has a new language: the server's own lines come again in it.
  useEffect(() => onLanguageSaved(() => load()), [load]);

  useEffect(() => {
    if (incidentId === null) {
      request.current++;
      setDetail(null);
      return;
    }
    if (!detail || detail.id !== incidentId) setDetail(null);
    load();
  }, [incidentId, version]);

  async function run(path, body, doneText) {
    if (busy) return;
    setBusy(true);
    try {
      const summary = await api.request("/api/incidents/" + incidentId + path, { method: "POST", json: body || {} });
      showToast(doneText, "success");
      onChanged(summary);
    } catch (e) {
      showToast(e.message, "error");
    } finally {
      setBusy(false);
      load();
    }
  }

  function confirmFalse() {
    Alert.alert(t("o.false.title"), t("o.false.text"), [
      { text: t("common.cancel"), style: "cancel" },
      { text: t("o.falseReport"), style: "destructive", onPress: () => run("/false", null, t("o.markedFalse")) },
    ]);
  }

  const d = detail;
  const open = d && OPEN_STATUSES.includes(d.status);
  const level = d ? levelColors()[d.level] || colors.inkFaint : colors.inkFaint;
  const levelBg = d && d.level !== "low" ? alpha(level, 0.15) : colors.blueSoft;

  let content = null;
  if (error) {
    content = <Text style={text.error}>{error}</Text>;
  } else if (!d) {
    content = <Text style={text.hint}>{t("common.loading")}</Text>;
  } else {
    const waiting = Math.max(0, d.witnesses_asked - d.witness_yes - d.witness_no - d.witness_unsure);
    const canAssign = d.status === "new" || d.status === "assigned";
    const photos = d.reports.map((r) => r.photo).filter(Boolean).concat(d.witness_photos || []);
    const others = d.reports_count - 1;

    content = (
      <>
        {/* Header */}
        <View style={[styles.head, { borderLeftColor: level }]}>
          <View style={[styles.score, { backgroundColor: levelBg }]}>
            <Text style={[text.number, styles.scoreNumber, { color: level === colors.orange ? colors.orangeBright : level }]}>{Math.round(d.urgency)}</Text>
            <Text style={[styles.scoreWord, { color: level }]}>{label("level", d.level, d.level)}</Text>
          </View>
          <View style={{ flex: 1 }}>
            <Text style={[text.title, styles.title]}>{typeName(d.type, d.type_label)}</Text>
            <Text style={styles.subtitle}>
              {t("o.received", {
                status: statusName(d.status, d.status_label) + (d.assigned_team ? ": " + d.assigned_team.name : ""),
                time: clock(d.created_at),
              })}
            </Text>
          </View>
        </View>

        <Section title={t("o.why")}>
          {(d.urgency_breakdown || []).map((item, i) => (
            <View key={i} style={styles.row}>
              <Text style={styles.rowLabel}>{reasonText(item)}</Text>
              <Text style={[styles.rowNum, item.points < 0 && { color: colors.redText }]}>
                {item.points < 0 ? "−" + Math.abs(item.points) : "+" + item.points}
              </Text>
            </View>
          ))}
          <View style={[styles.row, { borderBottomWidth: 0 }]}>
            <Text style={[styles.rowLabel, { color: colors.ink, fontFamily: fonts.bold }]}>{t("o.total")}</Text>
            <Text style={[styles.rowNum, styles.rowTotal]}>{Math.round(d.urgency)}</Text>
          </View>
        </Section>

        <Section title={t("o.witnesses")}>
          {d.witnesses_asked ? (
            <>
              <View style={styles.bar}>
                {[
                  [d.witness_yes, colors.orange],
                  [d.witness_no, colors.red],
                  [d.witness_unsure, colors.inkFaint],
                  [waiting, colors.lineStrong],
                ].map(([n, color], i) => (n ? <View key={i} style={{ flex: n, backgroundColor: color }} /> : null))}
              </View>
              <Text style={styles.counts}>
                {t("o.w.yes")} <Text style={styles.countNum}>{d.witness_yes}</Text>   {t("o.w.no")}{" "}
                <Text style={styles.countNum}>{d.witness_no}</Text>   {t("o.w.unsure")}{" "}
                <Text style={styles.countNum}>{d.witness_unsure}</Text>   {t("o.w.waiting")} <Text style={styles.countNum}>{waiting}</Text>
              </Text>
            </>
          ) : (
            <Text style={text.hint}>{t("o.noWitnesses")}</Text>
          )}
          {others > 0 && (
            <Text style={[styles.body, { marginTop: 10 }]}>
              {t("o.moreReports", { count: others })}
            </Text>
          )}
        </Section>

        {open && (
          <Section title={t("o.teams")}>
            {(d.team_candidates || []).length === 0 ? (
              <Text style={text.hint}>{t("o.noTeam")}</Text>
            ) : (
              d.team_candidates.map((team, i) => (
                <View key={team.id} style={[styles.candidate, i === 0 && styles.preferred]}>
                  <View style={{ flex: 1 }}>
                    <View style={styles.candidateTop}>
                      <Text style={styles.candidateName}>{team.name}</Text>
                      {i === 0 && (
                        <View style={styles.recommended}>
                          <Text style={styles.recommendedText}>{t("o.recommended")}</Text>
                        </View>
                      )}
                    </View>
                    <Text style={styles.small}>
                      {t("o.teamMeta", {
                        kind: label("teamKind", team.kind, team.kind_label),
                        distance: formatDistance(team.distance_m),
                        eta: team.eta_min,
                      })}
                    </Text>
                  </View>
                  <Button
                    title={t("o.send")}
                    variant={i === 0 ? "primary" : "ghost"}
                    disabled={!canAssign || busy}
                    onPress={() => run("/assign", { team_id: team.id }, t("o.sentTeam", { team: team.name }))}
                    style={{ minWidth: 96 }}
                    textStyle={{ fontSize: fs(14) }}
                  />
                </View>
              ))
            )}
          </Section>
        )}

        <Section title={t("o.reports", { count: d.reports.length })}>
          {d.reports.map((r) => (
            <View key={r.id} style={styles.report}>
              <Text style={[styles.body, !r.description && { color: colors.inkFaint, fontStyle: "italic" }]}>
                {r.description || t("o.noDescription")}
              </Text>
              <Text style={styles.small}>
                {clock(r.created_at)} · {r.people_affected > 0 ? t("o.affected", { count: r.people_affected }) : t("o.affectedUnknown")} ·{" "}
                {t("o.trust", { value: Math.round(r.reporter_trust) })}
              </Text>
            </View>
          ))}
        </Section>

        {photos.length > 0 && (
          <Section title={t("o.photos")}>
            <View style={styles.photos}>
              {photos.map((name) => (
                <Pressable key={name} onPress={() => setPhoto(name)} style={styles.photo} accessibilityLabel={t("o.openPhoto")}>
                  <Image source={photoSource(name)} style={StyleSheet.absoluteFill} resizeMode="cover" />
                </Pressable>
              ))}
            </View>
          </Section>
        )}

        {open && (
          <View style={[styles.section, styles.actions]}>
            <Button title={t("o.resolve")} onPress={() => run("/resolve", null, t("o.resolved"))} disabled={busy} style={{ flex: 1 }} />
            <Button
              title={t("o.falseReport")}
              variant="ghost"
              onPress={confirmFalse}
              disabled={busy}
              style={{ flex: 1 }}
              textStyle={{ color: colors.redText }}
            />
          </View>
        )}

        <Section title={t("o.history")}>
          {d.events.map((e, i) => (
            <View key={i} style={styles.event}>
              <Text style={[text.number, styles.eventTime]}>{clock(e.created_at)}</Text>
              <Text style={[styles.small, { flex: 1, color: colors.inkSoft, fontSize: fs(13) }]}>{historyText(e)}</Text>
            </View>
          ))}
        </Section>
      </>
    );
  }

  return (
    // The toast of the screen is hidden under the sheet, so the sheet has its own.
    <Sheet visible={incidentId !== null} onClose={onClose} title={t("c.report")} overlay={<Toast toast={toast} top={8} />}>
      {content}
      {/* A photo full screen, inside the sheet so it opens above it on iPhone too. A tap closes it. */}
      <Modal visible={!!photo} transparent animationType="fade" onRequestClose={() => setPhoto(null)} statusBarTranslucent>
        <Pressable style={styles.viewer} onPress={() => setPhoto(null)} accessibilityLabel={t("m.closePhoto")}>
          {photo && <Image source={photoSource(photo)} style={styles.viewerImage} resizeMode="contain" />}
        </Pressable>
      </Modal>
    </Sheet>
  );
}

const styles = createStyles(() => ({
  head: { flexDirection: "row", alignItems: "center", gap: 14, paddingLeft: 12, borderLeftWidth: 3, marginBottom: 6 },
  score: { width: 80, paddingVertical: 9, borderRadius: 14, alignItems: "center" },
  scoreNumber: { fontSize: 36, lineHeight: 40 },
  scoreWord: { fontFamily: fonts.semibold, fontSize: 10, letterSpacing: 1.2, textTransform: "uppercase", marginTop: 2 },
  title: { fontSize: 30, lineHeight: 34 },
  subtitle: { color: colors.inkSoft, fontFamily: fonts.regular, fontSize: 13, marginTop: 3, lineHeight: 18 },

  section: { paddingVertical: 16, borderBottomWidth: 1, borderBottomColor: colors.line },
  sectionTitle: { marginBottom: 12 },
  body: { color: colors.ink, fontFamily: fonts.regular, fontSize: 14, lineHeight: 20 },
  small: { color: colors.inkFaint, fontFamily: fonts.regular, fontSize: 12, marginTop: 3, lineHeight: 17 },

  row: { flexDirection: "row", justifyContent: "space-between", gap: 10, paddingVertical: 5, borderBottomWidth: 1, borderBottomColor: colors.line },
  rowLabel: { flex: 1, color: colors.inkSoft, fontFamily: fonts.regular, fontSize: 14 },
  rowNum: { color: colors.ink, fontFamily: fonts.semibold, fontSize: 14, fontVariant: ["tabular-nums"] },
  rowTotal: { color: colors.orangeBright, fontFamily: fonts.number, fontSize: 20 },

  bar: { flexDirection: "row", height: 8, borderRadius: 4, overflow: "hidden", backgroundColor: colors.blueSoft },
  counts: { color: colors.inkSoft, fontFamily: fonts.regular, fontSize: 13, marginTop: 8 },
  countNum: { color: colors.ink, fontFamily: fonts.number, fontSize: 15 },

  candidate: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    padding: 12,
    marginBottom: 6,
    borderRadius: 14,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
  },
  preferred: { borderColor: colors.orangeLineStrong, backgroundColor: colors.surface2 },
  candidateTop: { flexDirection: "row", flexWrap: "wrap", alignItems: "center", gap: 6 },
  candidateName: { color: colors.ink, fontFamily: fonts.bold, fontSize: 14 },
  recommended: { paddingHorizontal: 8, borderRadius: 999, borderWidth: 1, borderColor: colors.orangeLine, backgroundColor: colors.orangeSoft },
  recommendedText: { color: colors.orangeBright, fontFamily: fonts.semibold, fontSize: 11 },

  report: { paddingVertical: 8, borderBottomWidth: 1, borderBottomColor: colors.line },

  photos: { flexDirection: "row", flexWrap: "wrap", gap: 6 },
  photo: { width: "31.8%", aspectRatio: 1, borderRadius: 10, overflow: "hidden", borderWidth: 1, borderColor: colors.lineStrong, backgroundColor: colors.surface2 },

  actions: { flexDirection: "row", gap: 8 },

  event: { flexDirection: "row", gap: 10, paddingVertical: 3 },
  eventTime: { color: colors.orangeBright, fontSize: 14 },

  viewer: { flex: 1, alignItems: "center", justifyContent: "center", backgroundColor: "rgba(0,0,0,0.94)", padding: 16 },
  viewerImage: { width: "100%", height: "100%" },
}));
