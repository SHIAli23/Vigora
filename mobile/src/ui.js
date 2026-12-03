// Shared building blocks in the design of the web apps: the page glows, the radar, pill buttons,
// thin-line cards, eyebrow labels, the rise-in, icons, the toast and the bottom sheet.

import { useEffect, useRef, useState } from "react";
import {
  AccessibilityInfo,
  ActivityIndicator,
  Animated,
  Easing,
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from "react-native";
import { LinearGradient } from "expo-linear-gradient";
import Svg, { Circle, Path } from "react-native-svg";
import { useSafeAreaInsets } from "react-native-safe-area-context";

import { t } from "./i18n";
import { alpha, colors, createStyles, fonts, getPrefs, lighten, onAppearance } from "./theme";

// ---------- Motion ----------

// The easing of the web apps: cubic-bezier(.16,1,.3,1). Motion is short and never in the way.
export const EASE = Easing.bezier(0.16, 1, 0.3, 1);

// Less motion: the choice in the profile, otherwise "reduce motion" from the phone's settings.
// Kept up to date, so a screen knows it on its first draw.
let deviceReduce = false;
let reduceMotion = false;
const reduceListeners = new Set();

function updateReduce() {
  const choice = getPrefs().lessMotion;
  const value = choice === null || choice === undefined ? deviceReduce : choice;
  if (value === reduceMotion) return;
  reduceMotion = value;
  reduceListeners.forEach((listener) => listener(value));
}

AccessibilityInfo.isReduceMotionEnabled()
  .then((value) => {
    deviceReduce = value;
    updateReduce();
  })
  .catch(() => {});
AccessibilityInfo.addEventListener("reduceMotionChanged", (value) => {
  deviceReduce = value;
  updateReduce();
});
onAppearance(updateReduce);

// Whether the phone itself asks for less motion (for the profile's switch).
export function deviceReducesMotion() {
  return deviceReduce;
}

export function useReducedMotion() {
  const [reduce, setReduce] = useState(reduceMotion);
  useEffect(() => {
    reduceListeners.add(setReduce);
    return () => reduceListeners.delete(setReduce);
  }, []);
  return reduce;
}

// Content that rises in softly once: opacity and 16 px, 0.5 s, with a small stagger by index.
export function Rise({ index = 0, delay = 0, style, children }) {
  const shown = useRef(new Animated.Value(reduceMotion ? 1 : 0)).current;
  useEffect(() => {
    if (reduceMotion) {
      shown.setValue(1);
      return;
    }
    Animated.timing(shown, {
      toValue: 1,
      duration: 500,
      delay: delay + Math.min(index, 8) * 60,
      easing: EASE,
      useNativeDriver: true,
    }).start();
  }, []);
  return (
    <Animated.View
      style={[style, { opacity: shown, transform: [{ translateY: shown.interpolate({ inputRange: [0, 1], outputRange: [16, 0] }) }] }]}
    >
      {children}
    </Animated.View>
  );
}

// ---------- Background lights ----------

// A soft round light made from rings that get fainter toward the edge.
function Glow({ color, size, style, strength = 0.16 }) {
  const rings = [1, 0.8, 0.6, 0.42, 0.26];
  return (
    <View pointerEvents="none" style={[{ position: "absolute", width: size, height: size }, style]}>
      {rings.map((scale, i) => (
        <View
          key={i}
          style={{
            position: "absolute",
            left: (size * (1 - scale)) / 2,
            top: (size * (1 - scale)) / 2,
            width: size * scale,
            height: size * scale,
            borderRadius: size,
            backgroundColor: alpha(color, strength * 0.22 * (i + 1) * 0.6),
          }}
        />
      ))}
    </View>
  );
}

// Soft orange light in the corners of the page: a stronger one top right, a weaker one bottom
// left. It stands still, so scrolling stays smooth.
export function Backdrop() {
  return (
    <View pointerEvents="none" style={StyleSheet.absoluteFill}>
      <Glow color={colors.orange} size={440} style={{ top: -200, right: -180 }} strength={0.2} />
      <Glow color={colors.orange} size={380} style={{ bottom: -190, left: -190 }} strength={0.09} />
    </View>
  );
}

// A huge faint "VIGORA" behind a screen, like on the start page. Decorative only.
export function GiantWordmark({ style }) {
  return (
    <View pointerEvents="none" style={[styles.giantWrap, style]} accessibilityElementsHidden importantForAccessibility="no-hide-descendants">
      <Text style={styles.giant} numberOfLines={1} adjustsFontSizeToFit>
        VIGORA
      </Text>
    </View>
  );
}

// ---------- Radar: rings spreading from a red dot, on a tilted plane ----------

export function Radar({ color = colors.orange, size = 160, active = true }) {
  const reduce = useReducedMotion();
  const moving = active && !reduce;
  const rings = [useRef(new Animated.Value(0)).current, useRef(new Animated.Value(0)).current, useRef(new Animated.Value(0)).current];
  const sweep = useRef(new Animated.Value(0)).current;
  const bob = useRef(new Animated.Value(0)).current;

  useEffect(() => {
    if (!moving) return undefined;
    const ringLoops = rings.map((ring, i) =>
      Animated.loop(
        Animated.sequence([
          Animated.delay(i * 1200),
          Animated.timing(ring, { toValue: 1, duration: 3600, easing: Easing.out(Easing.cubic), useNativeDriver: true }),
          Animated.timing(ring, { toValue: 0, duration: 0, useNativeDriver: true }),
          Animated.delay((2 - i) * 1200),
        ])
      )
    );
    const sweepLoop = Animated.loop(
      Animated.timing(sweep, { toValue: 1, duration: 4500, easing: Easing.linear, useNativeDriver: true })
    );
    const bobLoop = Animated.loop(
      Animated.sequence([
        Animated.timing(bob, { toValue: 1, duration: 1800, easing: Easing.inOut(Easing.sin), useNativeDriver: true }),
        Animated.timing(bob, { toValue: 0, duration: 1800, easing: Easing.inOut(Easing.sin), useNativeDriver: true }),
      ])
    );
    [...ringLoops, sweepLoop, bobLoop].forEach((l) => l.start());
    return () => [...ringLoops, sweepLoop, bobLoop].forEach((l) => l.stop());
  }, [moving]);

  const height = size * 0.58;
  const plane = {
    position: "absolute",
    left: 0,
    top: (height - size) / 2,
    width: size,
    height: size,
    transform: [{ perspective: 420 }, { rotateX: "64deg" }],
  };

  return (
    <View pointerEvents="none" style={{ width: size, height }}>
      <View style={plane}>
        <View style={[styles.radarDisc, { borderRadius: size, backgroundColor: alpha(color, 0.1) }]} />
        <View style={[styles.radarDisc, { margin: size * 0.18, borderRadius: size, borderColor: colors.radarRing }]} />
        <View style={[styles.radarDisc, { margin: size * 0.34, borderRadius: size, borderColor: colors.radarRing }]} />
        {moving && (
          <Animated.View
            style={[
              StyleSheet.absoluteFill,
              { transform: [{ rotate: sweep.interpolate({ inputRange: [0, 1], outputRange: ["0deg", "360deg"] }) }] },
            ]}
          >
            <LinearGradient
              colors={[alpha(color, 0.5), alpha(color, 0)]}
              start={{ x: 0, y: 0 }}
              end={{ x: 1, y: 0.4 }}
              style={{ position: "absolute", left: size / 2, top: 0, width: size / 2, height: size / 2, borderTopRightRadius: size / 2 }}
            />
          </Animated.View>
        )}
        {moving &&
          rings.map((ring, i) => (
            <Animated.View
              key={i}
              style={[
                StyleSheet.absoluteFill,
                {
                  borderRadius: size,
                  borderWidth: 2,
                  borderColor: color,
                  opacity: ring.interpolate({ inputRange: [0, 0.12, 1], outputRange: [0, 0.9, 0] }),
                  transform: [{ scale: ring.interpolate({ inputRange: [0, 1], outputRange: [0.12, 1] }) }],
                },
              ]}
            />
          ))}
      </View>
      {/* The red dot floats above the plane, with its shadow on the plane. */}
      <View style={[styles.radarShadow, { left: size / 2 - 9, top: height / 2 - 2 }]} />
      <Animated.View
        style={{
          position: "absolute",
          left: size / 2 - 9,
          top: height / 2 - 20,
          transform: [{ translateY: bob.interpolate({ inputRange: [0, 1], outputRange: [0, -5] }) }],
        }}
      >
        <View style={styles.radarHalo} />
        <LinearGradient colors={["#e8805f", colors.emergency, "#6e2209"]} start={{ x: 0.3, y: 0.2 }} end={{ x: 0.8, y: 1 }} style={styles.radarCore} />
      </Animated.View>
    </View>
  );
}

// ---------- Buttons ----------

// A pill button: primary orange with near-black text, secondary outlined. It sinks a little
// when pressed.
export function Button({ title, onPress, variant = "primary", disabled, busy, style, textStyle, icon }) {
  const press = useRef(new Animated.Value(0)).current;
  const to = (v) => Animated.timing(press, { toValue: v, duration: 120, easing: EASE, useNativeDriver: true }).start();
  const all = buttons();
  const palette = all[variant] || all.primary;
  return (
    <Pressable
      onPress={onPress}
      disabled={disabled || busy}
      onPressIn={() => to(1)}
      onPressOut={() => to(0)}
      accessibilityRole="button"
      accessibilityState={{ disabled: !!(disabled || busy), busy: !!busy }}
      style={style}
    >
      <Animated.View
        style={[
          styles.button,
          palette.box,
          (disabled || busy) && { opacity: 0.55 },
          { transform: [{ translateY: press.interpolate({ inputRange: [0, 1], outputRange: [0, 1] }) }, { scale: press.interpolate({ inputRange: [0, 1], outputRange: [1, 0.98] }) }] },
        ]}
      >
        {busy ? <ActivityIndicator color={palette.text.color} /> : icon}
        <Text style={[styles.buttonText, palette.text, textStyle]}>{title}</Text>
      </Animated.View>
    </Pressable>
  );
}

// A function, so the colors are read in the current theme.
const orangeButton = () => ({
  box: {
    backgroundColor: colors.orange,
    shadowColor: colors.orange,
    shadowOpacity: 0.4,
    shadowRadius: 14,
    shadowOffset: { width: 0, height: 8 },
    elevation: 4,
  },
  text: { color: colors.onOrange },
});

const buttons = () => ({
  primary: orangeButton(),
  success: orangeButton(), // "yes": the same orange as the web apps
  danger: {
    box: { backgroundColor: colors.emergency },
    text: { color: colors.onEmergency },
  },
  ghost: {
    box: { borderWidth: 1, borderColor: colors.lineStrong, backgroundColor: "transparent" },
    text: { color: colors.ink },
  },
  quiet: {
    box: { backgroundColor: "transparent" },
    text: { color: colors.inkSoft },
  },
});

// ---------- Cards ----------

// A card with a thin border and soft orange light in one corner. active: an orange border.
export function GlowCard({ children, style, contentStyle, active }) {
  return (
    <View style={[styles.card, active && { borderColor: colors.orangeLineStrong }, style]}>
      <LinearGradient
        pointerEvents="none"
        colors={[alpha(colors.orange, 0.16), alpha(colors.orange, 0)]}
        start={{ x: 1, y: 0 }}
        end={{ x: 0.45, y: 0.7 }}
        style={StyleSheet.absoluteFill}
      />
      <View style={[styles.cardInner, contentStyle]}>{children}</View>
    </View>
  );
}

// A soft orange band that sweeps across a card once. Call run() when the card is pressed.
export function useSweep() {
  const x = useRef(new Animated.Value(0)).current;
  const [width, setWidth] = useState(0);
  function run() {
    if (reduceMotion || !width) return;
    x.setValue(0);
    Animated.timing(x, { toValue: 1, duration: 700, easing: EASE, useNativeDriver: true }).start();
  }
  const band = (
    <Animated.View
      pointerEvents="none"
      style={[
        StyleSheet.absoluteFill,
        { transform: [{ translateX: x.interpolate({ inputRange: [0, 1], outputRange: [-width, width] }) }] },
      ]}
    >
      <LinearGradient
        colors={["transparent", alpha(colors.orange, 0.2), "transparent"]}
        start={{ x: 0, y: 0.3 }}
        end={{ x: 1, y: 0.7 }}
        style={StyleSheet.absoluteFill}
      />
    </Animated.View>
  );
  return { band, run, onLayout: (e) => setWidth(e.nativeEvent.layout.width) };
}

// ---------- Eyebrows and steps ----------

// A small label above a section: an orange dot, then the label in capitals.
export function Eyebrow({ children, style, textStyle }) {
  return (
    <View style={[styles.eyebrow, style]}>
      <View style={styles.eyebrowDot} />
      <Text style={[styles.eyebrowText, textStyle]}>{children}</Text>
    </View>
  );
}

// An eyebrow with a step number in orange: "• 01 ПОДАЙТЕ СИГНАЛ".
export function StepLabel({ number, children, style }) {
  return (
    <View style={[styles.eyebrow, { marginBottom: 12 }, style]}>
      <View style={styles.eyebrowDot} />
      <Text style={styles.stepNum}>{number}</Text>
      <Text style={styles.eyebrowText}>{children}</Text>
    </View>
  );
}

// ---------- Wordmark ----------

export function Wordmark({ size = 20 }) {
  return (
    <Text style={{ fontFamily: fonts.display, fontSize: size, color: colors.ink, letterSpacing: -0.5 }}>
      Vig<Text style={{ color: colors.orange }}>o</Text>ra
    </Text>
  );
}

// ---------- Icons ----------

// Line icons per incident type, the same drawings as the web app.
const TYPE_PATHS = {
  medical: ["M19.5 12.6 12 20l-7.5-7.4A4.8 4.8 0 0 1 12 6.3a4.8 4.8 0 0 1 7.5 6.3z", "M4 12h4l1.5-2.5 3 5L14 12h6"],
  fire: [
    "M12 21c3.9 0 6.5-2.6 6.5-6.2 0-3.6-2.6-5.9-4-8.8-.4 2-1.6 3.4-2.8 3.9C12 7 10.6 4.6 8.6 3c.2 3-3.1 5.6-3.1 10.3C5.5 18.2 8.2 21 12 21z",
    "M12 21c-1.7 0-3-1.2-3-3 0-2 1.5-3 2.2-4.8 1.3 1.1 3.8 2.6 3.8 4.8 0 1.8-1.3 3-3 3z",
  ],
  violence: ["M12 3 5 6v5.5c0 4.3 3 8 7 9.5 4-1.5 7-5.2 7-9.5V6z", "M12 8v4.5M12 16h.01"],
  accident: ["M5 16.5V12l1.8-4.6A2 2 0 0 1 8.7 6h6.6a2 2 0 0 1 1.9 1.4L19 12v4.5", "M4 12h16v4.5H4z"],
  suspicious: ["M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"],
  other: ["M8 12h.01M12 12h.01M16 12h.01"],
};
const TYPE_CIRCLES = {
  accident: [[7.5, 18, 1.5], [16.5, 18, 1.5]],
  suspicious: [[12, 12, 3]],
  other: [[12, 12, 9]],
};

export function LineIcon({ paths = [], circles = [], size = 22, color = colors.ink, strokeWidth = 1.8 }) {
  return (
    <Svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke={color} strokeWidth={strokeWidth} strokeLinecap="round" strokeLinejoin="round">
      {paths.map((d, i) => (
        <Path key={"p" + i} d={d} strokeWidth={d.includes("h.01") ? 2.6 : strokeWidth} />
      ))}
      {circles.map(([cx, cy, r], i) => (
        <Circle key={"c" + i} cx={cx} cy={cy} r={r} />
      ))}
    </Svg>
  );
}

export const ICONS = {
  pin: { paths: ["M12 21s-7-6.2-7-11a7 7 0 0 1 14 0c0 4.8-7 11-7 11z"], circles: [[12, 10, 2.5]] },
  eye: { paths: TYPE_PATHS.suspicious, circles: TYPE_CIRCLES.suspicious },
  close: { paths: ["M6 6l12 12M18 6L6 18"] },
  check: { paths: ["M5 12.5l4.5 4.5L19 7.5"] },
  camera: { paths: ["M4 8h3l2-2.5h6L17 8h3v11H4z"], circles: [[12, 13, 3.5]] },
  phone: { paths: ["M5 4h4l2 5-2.5 1.5a11 11 0 0 0 5 5L15 13l5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 1 2-2z"] },
  gps: { paths: ["M12 2v3M12 19v3M2 12h3M19 12h3"], circles: [[12, 12, 7], [12, 12, 2.5]] },
};

// The rounded, tinted icon box of an incident type.
export function TypeIcon({ type, size = 46 }) {
  const color = type?.color || colors.inkFaint;
  return (
    <View
      style={{
        width: size,
        height: size,
        borderRadius: size * 0.28,
        borderWidth: 1,
        borderColor: alpha(color, 0.45),
        backgroundColor: alpha(color, 0.16),
        alignItems: "center",
        justifyContent: "center",
      }}
    >
      <LineIcon paths={TYPE_PATHS[type?.key] || []} circles={TYPE_CIRCLES[type?.key] || []} color={lighten(color, 0.55)} size={size * 0.48} />
    </View>
  );
}

// ---------- Toast ----------

// top: the distance from the top; by default just under the header of the screen.
export function Toast({ toast, top }) {
  const shown = useRef(new Animated.Value(0)).current;
  const insets = useSafeAreaInsets();
  useEffect(() => {
    if (!toast) return undefined;
    shown.setValue(reduceMotion ? 1 : 0);
    if (!reduceMotion) Animated.timing(shown, { toValue: 1, duration: 350, easing: EASE, useNativeDriver: true }).start();
    const timer = setTimeout(() => {
      Animated.timing(shown, { toValue: 0, duration: reduceMotion ? 0 : 250, useNativeDriver: true }).start();
    }, toast.duration || 3500);
    return () => clearTimeout(timer);
  }, [toast]);
  if (!toast) return null;
  const tone = toast.tone === "error" ? colors.red : colors.orange;
  return (
    <Animated.View
      pointerEvents="none"
      accessibilityLiveRegion="polite"
      style={[
        styles.toast,
        { top: top ?? insets.top + 56, borderColor: alpha(tone, 0.5) },
        { opacity: shown, transform: [{ translateY: shown.interpolate({ inputRange: [0, 1], outputRange: [-16, 0] }) }] },
      ]}
    >
      <View style={[styles.toastDot, { backgroundColor: tone }]} />
      <Text style={styles.toastText}>{toast.text}</Text>
    </Animated.View>
  );
}

// ---------- Bottom sheet ----------

// A panel that slides up. overlay: shown above the content without scrolling with it, e.g. a toast.
export function Sheet({ visible, onClose, title, icon, children, scroll = true, overlay }) {
  const insets = useSafeAreaInsets();
  const reduce = useReducedMotion();
  const Body = scroll ? ScrollView : View;
  return (
    <Modal visible={visible} transparent animationType={reduce ? "none" : "slide"} onRequestClose={onClose} statusBarTranslucent>
      <KeyboardAvoidingView behavior={Platform.OS === "ios" ? "padding" : undefined} style={styles.sheetWrap}>
        <Pressable style={StyleSheet.absoluteFill} onPress={onClose} accessibilityLabel={t("common.close")} />
        <View style={[styles.sheet, { paddingBottom: insets.bottom + 18 }]}>
          <View style={styles.handle} />
          {(title || icon) && (
            <View style={styles.sheetHead}>
              {icon}
              <Text style={styles.sheetTitle} numberOfLines={2} accessibilityRole="header">
                {title}
              </Text>
              <Pressable onPress={onClose} style={styles.sheetClose} accessibilityLabel={t("common.close")} accessibilityRole="button" hitSlop={8}>
                <LineIcon {...ICONS.close} size={20} strokeWidth={2.2} color={colors.inkSoft} />
              </Pressable>
            </View>
          )}
          <Body keyboardShouldPersistTaps="handled" showsVerticalScrollIndicator={false}>
            {children}
          </Body>
          {overlay}
        </View>
      </KeyboardAvoidingView>
    </Modal>
  );
}

// ---------- Text styles used across screens ----------

export const text = createStyles(() => ({
  hint: { color: colors.inkFaint, fontFamily: fonts.regular, fontSize: 14, lineHeight: 20 },
  label: { color: colors.inkSoft, fontFamily: fonts.semibold, fontSize: 14, marginBottom: 8 },
  error: { color: colors.redText, fontFamily: fonts.medium, fontSize: 14, lineHeight: 20 },
  // Big headings and screen titles: Oswald in capitals.
  title: { color: colors.ink, fontFamily: fonts.title, textTransform: "uppercase", letterSpacing: 0 },
  // Big numbers: urgency, counters.
  number: { fontFamily: fonts.number, fontVariant: ["tabular-nums"] },
  // A short note inside an eyebrow keeps normal case and spacing.
  eyebrowNote: { textTransform: "none", letterSpacing: 0, fontFamily: fonts.regular, color: colors.inkFaint },
}));

const styles = createStyles(() => ({
  giantWrap: { position: "absolute", left: 0, right: 0, bottom: -20, alignItems: "center" },
  giant: {
    width: "100%",
    textAlign: "center",
    color: colors.orange,
    opacity: 0.08,
    fontFamily: fonts.title,
    fontSize: 180,
    lineHeight: 190,
  },

  radarDisc: { ...StyleSheet.absoluteFillObject, borderWidth: 1, borderColor: colors.radarRing },
  radarShadow: { position: "absolute", width: 18, height: 6, borderRadius: 9, backgroundColor: "rgba(0,0,0,0.55)" },
  radarHalo: { position: "absolute", left: -9, top: -9, width: 36, height: 36, borderRadius: 18, backgroundColor: alpha(colors.emergency, 0.22) },
  radarCore: {
    width: 18,
    height: 18,
    borderRadius: 9,
    shadowColor: colors.emergency,
    shadowOpacity: 0.9,
    shadowRadius: 12,
    shadowOffset: { width: 0, height: 0 },
  },

  button: {
    minHeight: 52,
    paddingHorizontal: 22,
    borderRadius: 999,
    flexDirection: "row",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
  },
  buttonText: { fontFamily: fonts.bold, fontSize: 16 },

  card: {
    borderRadius: 16,
    borderWidth: 1,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
    overflow: "hidden",
  },
  cardInner: { padding: 18 },

  eyebrow: { flexDirection: "row", alignItems: "center", gap: 10, marginBottom: 10 },
  eyebrowDot: { width: 7, height: 7, borderRadius: 4, backgroundColor: colors.orange },
  eyebrowText: {
    flexShrink: 1,
    color: colors.inkFaint,
    fontFamily: fonts.medium,
    fontSize: 13,
    letterSpacing: 2.8, // .22em
    textTransform: "uppercase",
  },
  stepNum: { color: colors.orangeBright, fontFamily: fonts.number, fontSize: 15, letterSpacing: 0.5 },

  toast: {
    position: "absolute",
    left: 16,
    right: 16,
    zIndex: 50,
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    paddingVertical: 12,
    paddingHorizontal: 16,
    borderRadius: 16,
    borderWidth: 1,
    backgroundColor: colors.toastBg,
    shadowColor: "#000",
    shadowOpacity: 0.6,
    shadowRadius: 18,
    shadowOffset: { width: 0, height: 10 },
    elevation: 10,
  },
  toastDot: { width: 8, height: 8, borderRadius: 4 },
  toastText: { flex: 1, color: colors.ink, fontFamily: fonts.medium, fontSize: 15 },

  sheetWrap: { flex: 1, justifyContent: "flex-end", backgroundColor: colors.backdrop },
  sheet: {
    maxHeight: "92%",
    paddingHorizontal: 18,
    borderTopLeftRadius: 24,
    borderTopRightRadius: 24,
    borderWidth: 1,
    borderBottomWidth: 0,
    borderColor: colors.lineStrong,
    backgroundColor: colors.surface,
  },
  handle: { alignSelf: "center", width: 40, height: 4, borderRadius: 2, backgroundColor: colors.lineStrong, marginTop: 10, marginBottom: 12 },
  sheetHead: { flexDirection: "row", alignItems: "center", gap: 12, marginBottom: 16 },
  sheetTitle: { flex: 1, color: colors.ink, fontFamily: fonts.title, fontSize: 26, lineHeight: 30, textTransform: "uppercase" },
  sheetClose: {
    width: 44,
    height: 44,
    borderRadius: 22,
    borderWidth: 1,
    borderColor: colors.line,
    alignItems: "center",
    justifyContent: "center",
  },
}));
