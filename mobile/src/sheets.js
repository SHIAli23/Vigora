// The bottom sheets of the home screen: send a report, pick a location,
// answer a witness question and the "sent" confirmation.

import { useEffect, useRef, useState } from "react";
import { Alert, Animated, Image, Linking, Platform, Pressable, StyleSheet, Text, TextInput, View } from "react-native";
import MapView, { Marker } from "react-native-maps";
import * as ImagePicker from "expo-image-picker";

import * as api from "./api";
import { formatDistance, typeName } from "./format";
import { has, t } from "./i18n";
import { colors, createStyles, fonts, fs, isLight } from "./theme";
import { Button, EASE, ICONS, LineIcon, Sheet, TypeIcon, text, useReducedMotion } from "./ui";

export const SOFIA = { latitude: 42.6977, longitude: 23.3219 };

// A warm near-black map on Android (Google Maps). iOS follows userInterfaceStyle.
export const DARK_MAP = [
  { elementType: "geometry", stylers: [{ color: "#16110e" }] },
  { elementType: "labels.text.fill", stylers: [{ color: "#8e8984" }] },
  { elementType: "labels.text.stroke", stylers: [{ color: "#070504" }] },
  { featureType: "poi", stylers: [{ visibility: "off" }] },
  { featureType: "road", elementType: "geometry", stylers: [{ color: "#2a211b" }] },
  { featureType: "road.highway", elementType: "geometry", stylers: [{ color: "#4a3122" }] },
  { featureType: "transit", stylers: [{ visibility: "off" }] },
  { featureType: "water", elementType: "geometry", stylers: [{ color: "#0b0908" }] },
];

function region(point, zoomedIn) {
  const delta = zoomedIn ? 0.006 : 0.05;
  return { ...point, latitudeDelta: delta, longitudeDelta: delta };
}

// The map in the current theme: dark style on Android, the system's style on iPhone.
export function mapTheme() {
  return {
    userInterfaceStyle: isLight() ? "light" : "dark",
    customMapStyle: Platform.OS === "android" && !isLight() ? DARK_MAP : undefined,
  };
}

function mapProps() {
  return {
    ...mapTheme(),
    showsUserLocation: true,
    showsMyLocationButton: false,
    toolbarEnabled: false,
  };
}

// An orange drop with a dark centre, like the web map pin.
function Pin({ color = colors.orange }) {
  return (
    <View style={styles.pinWrap}>
      <View style={[styles.pin, { backgroundColor: color }]}>
        <View style={styles.pinDot} />
      </View>
    </View>
  );
}

// ---------- Photo ----------

const PICKER_OPTIONS = {
  mediaTypes: ["images"],
  quality: 0.7,
  exif: false,
  // On iPhone this turns HEIC photos into JPEG, which the server accepts.
  preferredAssetRepresentationMode: ImagePicker.UIImagePickerPreferredAssetRepresentationMode.Compatible,
};

async function fromCamera() {
  const permission = await ImagePicker.requestCameraPermissionsAsync();
  if (!permission.granted) {
    Alert.alert(t("m.noCamera"), t("m.noCameraHint"));
    return null;
  }
  const result = await ImagePicker.launchCameraAsync(PICKER_OPTIONS);
  return result.canceled ? null : result.assets[0];
}

async function fromLibrary() {
  const result = await ImagePicker.launchImageLibraryAsync(PICKER_OPTIONS);
  return result.canceled ? null : result.assets[0];
}

function PhotoField({ photo, onChange, hint }) {
  function choose() {
    Alert.alert(t("c.photo"), t("m.photoSafe"), [
      { text: t("m.camera"), onPress: async () => onChange((await fromCamera()) || photo) },
      { text: t("m.gallery"), onPress: async () => onChange((await fromLibrary()) || photo) },
      { text: t("common.cancel"), style: "cancel" },
    ]);
  }
  return (
    <View style={styles.field}>
      <Text style={text.label}>
        {t("c.photo")} <Text style={text.hint}>— {hint}</Text>
      </Text>
      {photo ? (
        <View style={styles.photoRow}>
          <Image source={{ uri: photo.uri }} style={styles.photo} />
          <View style={{ flex: 1, gap: 8 }}>
            <Button variant="ghost" title={t("m.photo.change")} onPress={choose} />
            <Button variant="quiet" title={t("m.photo.remove")} onPress={() => onChange(null)} />
          </View>
        </View>
      ) : (
        <Pressable onPress={choose} style={({ pressed }) => [styles.photoAdd, pressed && { borderColor: colors.orange }]}>
          <LineIcon {...ICONS.camera} color={colors.inkSoft} />
          <Text style={styles.photoAddText}>{t("m.photo.add")}</Text>
        </Pressable>
      )}
    </View>
  );
}

// ---------- Report ----------

export function ReportSheet({ type, start, onClose, onSent }) {
  const [point, setPoint] = useState(start || SOFIA);
  const [description, setDescription] = useState("");
  const [people, setPeople] = useState(0);
  const [photo, setPhoto] = useState(null);
  const [error, setError] = useState("");
  const [sending, setSending] = useState(false);

  async function send() {
    if (sending) return;
    const data = new FormData();
    data.append("type", type.key);
    data.append("lat", point.latitude.toFixed(6));
    data.append("lng", point.longitude.toFixed(6));
    data.append("description", description.trim());
    data.append("people_affected", String(people));
    if (photo) data.append("photo", api.photoPart(photo));

    setError("");
    setSending(true);
    try {
      const result = await api.request("/api/reports", { method: "POST", form: data });
      onSent(result);
    } catch (e) {
      setError(e.message);
    } finally {
      setSending(false);
    }
  }

  return (
    <Sheet visible={!!type} onClose={onClose} title={type ? typeName(type.key, type.label) : ""} icon={<TypeIcon type={type} size={44} />}>
      {type?.life_threatening && (
        <Pressable onPress={() => Linking.openURL("tel:112")} style={styles.danger} accessibilityRole="link">
          <LineIcon {...ICONS.phone} size={18} color={colors.redText} />
          <Text style={styles.dangerText}>{t("c.report.danger")}</Text>
        </Pressable>
      )}

      <View style={styles.field}>
        <Text style={text.label}>{t("c.report.where")}</Text>
        <View style={styles.mapBox}>
          <MapView
            style={StyleSheet.absoluteFill}
            initialRegion={region(start || SOFIA, !!start)}
            onPress={(e) => setPoint(e.nativeEvent.coordinate)}
            {...mapProps()}
          >
            <Marker coordinate={point} draggable onDragEnd={(e) => setPoint(e.nativeEvent.coordinate)} anchor={{ x: 0.5, y: 1 }}>
              <Pin />
            </Marker>
          </MapView>
        </View>
        <Text style={[text.hint, { marginTop: 8 }]}>{t("m.report.place")}</Text>
      </View>

      <View style={styles.field}>
        <Text style={text.label}>{t("c.report.what")}</Text>
        <TextInput
          value={description}
          onChangeText={setDescription}
          maxLength={500}
          multiline
          placeholder={t("c.report.placeholder")}
          placeholderTextColor={colors.inkFaint}
          selectionColor={colors.orange}
          style={styles.textarea}
        />
        <Text style={[text.hint, { alignSelf: "flex-end", fontSize: fs(12), marginTop: 4 }]}>{description.length}/500</Text>
      </View>

      <View style={styles.field}>
        <Text style={text.label}>{t("c.report.people")}</Text>
        <View style={styles.stepper}>
          <Pressable style={styles.stepperBtn} onPress={() => setPeople(Math.max(0, people - 1))} disabled={people === 0} accessibilityLabel={t("c.less")}>
            <Text style={[styles.stepperSign, people === 0 && { color: colors.inkFaint }]}>−</Text>
          </Pressable>
          <Text style={[text.number, styles.stepperValue]}>{people}</Text>
          <Pressable style={styles.stepperBtn} onPress={() => setPeople(Math.min(100, people + 1))} disabled={people === 100} accessibilityLabel={t("c.more")}>
            <Text style={styles.stepperSign}>+</Text>
          </Pressable>
        </View>
      </View>

      <PhotoField photo={photo} onChange={setPhoto} hint={t("m.photo.optional")} />

      {!!error && <Text style={[text.error, { marginBottom: 12 }]}>{error}</Text>}
      <Button variant="danger" title={t(sending ? "c.report.sending" : "c.report.send")} onPress={send} busy={sending} />
    </Sheet>
  );
}

// ---------- Location picker ----------

export function LocationSheet({ visible, start, onPick, onUseGps, onClose }) {
  const [point, setPoint] = useState(start);
  const [error, setError] = useState("");
  const [locating, setLocating] = useState(false);
  const mapRef = useRef(null);

  useEffect(() => {
    if (visible) {
      setPoint(start);
      setError("");
    }
  }, [visible]);

  function pick(coordinate) {
    setPoint(coordinate);
    onPick(coordinate);
  }

  async function useGps() {
    setLocating(true);
    setError("");
    const found = await onUseGps();
    setLocating(false);
    if (found) {
      setPoint(found);
      mapRef.current?.animateToRegion(region(found, true), 400);
    } else {
      setError(t("m.loc.noGps"));
    }
  }

  return (
    <Sheet visible={visible} onClose={onClose} title={t("c.loc.title")} scroll={false}>
      <Text style={[text.hint, { marginBottom: 12 }]}>{t("c.loc.hint")}</Text>
      <View style={[styles.mapBox, { height: 380 }]}>
        <MapView
          ref={mapRef}
          style={StyleSheet.absoluteFill}
          initialRegion={region(start || SOFIA, !!start)}
          onPress={(e) => pick(e.nativeEvent.coordinate)}
          {...mapProps()}
        >
          {point && (
            <Marker coordinate={point} anchor={{ x: 0.5, y: 1 }}>
              <Pin />
            </Marker>
          )}
        </MapView>
      </View>
      {!!error && <Text style={[text.error, { marginTop: 10 }]}>{error}</Text>}
      <View style={styles.actions}>
        <Button variant="ghost" title={t("c.loc.gps")} onPress={useGps} busy={locating} style={{ flex: 1 }} />
        <Button title={t("c.loc.done")} onPress={onClose} style={{ flex: 1 }} />
      </View>
    </Sheet>
  );
}

// ---------- Witness question ----------

function formatLeft(ms) {
  const total = Math.max(0, Math.ceil(ms / 1000));
  const m = Math.floor(total / 60);
  const s = String(total % 60).padStart(2, "0");
  return m + ":" + s;
}

// The question in the current language, built here from the type like on the web; a type the
// app does not know keeps the server's text.
function questionText(question) {
  if (!has("c.q." + question.type)) return question.question;
  const type = typeName(question.type, question.type_label).toLowerCase();
  return (question.violent ? t("c.q.warn") : "") + t("c.q.text", { type, question: t("c.q." + question.type) });
}

export function QuestionSheet({ question, type, deadline, onAnswered, onSkip }) {
  const [photo, setPhoto] = useState(null);
  const [error, setError] = useState("");
  const [answering, setAnswering] = useState(null);
  const [now, setNow] = useState(Date.now());

  useEffect(() => {
    setPhoto(null);
    setError("");
    setAnswering(null);
  }, [question?.request_id]);

  useEffect(() => {
    if (!question) return undefined;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [question?.request_id]);

  async function answer(value) {
    if (answering) return;
    const data = new FormData();
    data.append("answer", value);
    if (value === "yes" && photo) data.append("photo", api.photoPart(photo));
    setError("");
    setAnswering(value);
    try {
      await api.request("/api/witness/" + question.request_id, { method: "POST", form: data });
      onAnswered(question, value, null);
    } catch (e) {
      if (e.status) onAnswered(question, value, e.message); // the server refused: move on
      else setError(e.message); // no connection: keep the question
    } finally {
      setAnswering(null);
    }
  }

  const left = deadline ? deadline - now : 0;
  const point = question ? { latitude: question.lat, longitude: question.lng } : SOFIA;

  return (
    <Sheet
      visible={!!question}
      onClose={onSkip}
      title={question ? t("m.q.title", { distance: formatDistance(question.distance_m) }) : ""}
      icon={<TypeIcon type={type} size={44} />}
    >
      {question && (
        <>
          <Text style={[text.title, styles.question]} accessibilityRole="header">
            {questionText(question)}
          </Text>
          <View style={[styles.mapBox, { height: 150, marginBottom: 16 }]} pointerEvents="none">
            <MapView style={StyleSheet.absoluteFill} initialRegion={region(point, true)} scrollEnabled={false} zoomEnabled={false} {...mapProps()}>
              <Marker coordinate={point} anchor={{ x: 0.5, y: 1 }}>
                <Pin color={type?.color || colors.orange} />
              </Marker>
            </MapView>
          </View>

          <PhotoField photo={photo} onChange={setPhoto} hint={t("m.photo.optionalYes")} />

          {!!error && <Text style={[text.error, { marginBottom: 12 }]}>{error}</Text>}

          <View style={styles.actions}>
            <Button variant="success" title={t("c.answer.yes")} onPress={() => answer("yes")} busy={answering === "yes"} disabled={!!answering} style={{ flex: 1.4 }} />
            <Button variant="ghost" title={t("c.answer.no")} onPress={() => answer("no")} busy={answering === "no"} disabled={!!answering} style={{ flex: 1 }} />
          </View>
          <Button variant="quiet" title={t("c.answer.unsure")} onPress={() => answer("unsure")} disabled={!!answering} style={{ marginTop: 4 }} />
          <Text style={[text.hint, styles.timer, left < 60000 && { color: colors.amber }]}>
            {t("c.q.timer", { time: formatLeft(left) })}
          </Text>
        </>
      )}
    </Sheet>
  );
}

// ---------- Sent ----------

export function SentSheet({ message, onClose }) {
  const reduce = useReducedMotion();
  const show = useRef(new Animated.Value(1)).current;
  useEffect(() => {
    if (!message || reduce) return;
    show.setValue(0);
    Animated.timing(show, { toValue: 1, duration: 500, delay: 120, easing: EASE, useNativeDriver: true }).start();
  }, [message]);

  return (
    <Sheet visible={!!message} onClose={onClose}>
      <View style={{ alignItems: "center", paddingTop: 8 }}>
        <Animated.View
          style={{
            opacity: show,
            transform: [
              { translateY: show.interpolate({ inputRange: [0, 1], outputRange: [16, 0] }) },
              { scale: show.interpolate({ inputRange: [0, 1], outputRange: [0.85, 1] }) },
            ],
          }}
        >
          <View style={styles.check}>
            <LineIcon {...ICONS.check} size={34} strokeWidth={3} color={colors.onOrange} />
          </View>
        </Animated.View>
        <Text style={[text.title, styles.sentTitle]}>{t("m.sent.title")}</Text>
        <Text style={styles.sentText}>{message}</Text>
      </View>
      <Button title={t("common.ok")} onPress={onClose} />
    </Sheet>
  );
}

const styles = createStyles(() => ({
  field: { marginBottom: 18 },
  mapBox: { height: 210, borderRadius: 18, overflow: "hidden", borderWidth: 1, borderColor: colors.lineStrong, backgroundColor: colors.surface2 },
  pinWrap: { width: 34, height: 40, alignItems: "center" },
  pin: {
    width: 30,
    height: 30,
    borderRadius: 15,
    borderBottomLeftRadius: 0,
    borderWidth: 2,
    borderColor: "#fff",
    transform: [{ rotate: "-45deg" }],
    alignItems: "center",
    justifyContent: "center",
    shadowColor: "#000",
    shadowOpacity: 0.6,
    shadowRadius: 4,
    shadowOffset: { width: 0, height: 3 },
    elevation: 4,
  },
  pinDot: { width: 10, height: 10, borderRadius: 5, backgroundColor: colors.markerBg },
  danger: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    marginBottom: 16,
    padding: 12,
    borderRadius: 14,
    borderWidth: 1,
    borderColor: "rgba(229,83,61,0.4)",
    backgroundColor: colors.redSoft,
  },
  dangerText: { flex: 1, color: colors.redText, fontFamily: fonts.semibold, fontSize: 14 },
  textarea: {
    minHeight: 92,
    padding: 14,
    paddingTop: 12,
    borderRadius: 14,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: colors.canvas,
    color: colors.ink,
    fontFamily: fonts.regular,
    fontSize: 16,
    textAlignVertical: "top",
  },
  stepper: {
    flexDirection: "row",
    alignItems: "center",
    alignSelf: "flex-start",
    borderRadius: 999,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface2,
  },
  stepperBtn: { width: 52, height: 46, alignItems: "center", justifyContent: "center" },
  stepperSign: { color: colors.orangeBright, fontSize: 24, fontFamily: fonts.medium },
  stepperValue: { minWidth: 44, textAlign: "center", color: colors.ink, fontSize: 24 },
  photoAdd: {
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 10,
    minHeight: 56,
    borderRadius: 14,
    borderWidth: 1,
    borderStyle: "dashed",
    borderColor: colors.lineStrong,
    backgroundColor: colors.canvas,
  },
  photoAddText: { color: colors.inkSoft, fontFamily: fonts.semibold, fontSize: 15 },
  photoRow: { flexDirection: "row", alignItems: "center", gap: 14 },
  photo: { width: 110, height: 110, borderRadius: 14, borderWidth: 1, borderColor: colors.lineStrong },
  actions: { flexDirection: "row", gap: 10, marginTop: 14 },
  question: { fontSize: 30, lineHeight: 34, marginBottom: 16 },
  timer: { textAlign: "center", marginTop: 8, fontSize: 13 },
  check: {
    width: 76,
    height: 76,
    borderRadius: 38,
    backgroundColor: colors.orange,
    alignItems: "center",
    justifyContent: "center",
    marginBottom: 18,
    shadowColor: colors.orange,
    shadowOpacity: 0.5,
    shadowRadius: 24,
    shadowOffset: { width: 0, height: 8 },
    elevation: 8,
  },
  sentTitle: { fontSize: 32, lineHeight: 36, textAlign: "center", marginBottom: 8 },
  sentText: { color: colors.inkSoft, fontFamily: fonts.regular, fontSize: 15, lineHeight: 22, textAlign: "center", marginBottom: 22 },
}));
