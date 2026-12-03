// Colors and fonts, the same as the web apps (frontend/shared/vigora.css), in both themes:
// near-black (or near-white) surfaces, orange as the brand accent, red only for emergencies.
//
// The appearance (theme and text size) can change while the app runs, from the profile.
// `colors` is one object whose values are swapped, and every style sheet is made with
// createStyles(), which builds it again on a change. The app then draws everything again.

import { Appearance, StyleSheet } from "react-native";
import * as SecureStore from "expo-secure-store";

const DARK = {
  canvas: "#070504",
  surface: "#100c0a",
  surface2: "#16110e",
  surface3: "#201813",
  ink: "#f5f3f1",
  inkSoft: "#b9b4af",
  inkFaint: "#8e8984",
  line: "rgba(255,255,255,0.08)",
  lineStrong: "rgba(255,255,255,0.15)",
  tint: "rgba(255,255,255,0.04)", // a faint fill on the surface
  headerBg: "rgba(16,12,10,0.92)",
  inputBg: "rgba(255,255,255,0.03)",
  toastBg: "rgba(22,17,14,0.97)",
  backdrop: "rgba(0,0,0,0.65)",
  well: "#201813", // the track of an off switch
  radarRing: "rgba(255,255,255,0.08)",

  orange: "#d4621a",
  orangeBright: "#f4ae52", // small orange text: readable at 4.5:1 on the surface
  orangeDeep: "#a8481a",
  orangeSoft: "rgba(212,98,26,0.16)",
  orangeLine: "rgba(212,98,26,0.4)",
  orangeLineStrong: "rgba(212,98,26,0.6)",
  onOrange: "#0b0806", // text on orange buttons

  // The second accent of the web apps ("teal" by name, amber in colour): ready / found / connected.
  teal: "#f4ae52",
  tealBright: "#f4ae52",
  tealSoft: "rgba(244,174,82,0.13)",

  red: "#e5533d",
  redSoft: "rgba(229,83,61,0.14)",
  redText: "#f58e78",
  amber: "#f4ae52",
  amberSoft: "rgba(244,174,82,0.13)",
  blue: "#9a9590",
  blueSoft: "rgba(255,255,255,0.06)",
  blueText: "#d6d2ce",
  green: "#d4621a",
  greenSoft: "rgba(212,98,26,0.14)",

  // Emergency red: the "112" bar and the send-to-112 actions.
  emergency: "#c2401c",
  emergencyDeep: "#a3330f",
  onEmergency: "#ffffff",

  markerBg: "#0b0806",
};

const LIGHT = {
  ...DARK,
  canvas: "#f5f5f4",
  surface: "#ffffff",
  surface2: "#fafafa",
  surface3: "#eeedec",
  ink: "#0b0806",
  inkSoft: "#45403c",
  inkFaint: "#67615c",
  line: "rgba(11,8,6,0.1)",
  lineStrong: "rgba(11,8,6,0.18)",
  tint: "rgba(11,8,6,0.04)",
  headerBg: "rgba(255,255,255,0.92)",
  inputBg: "#ffffff",
  toastBg: "rgba(255,255,255,0.98)",
  backdrop: "rgba(11,8,6,0.4)",
  well: "#d6d4d2",
  radarRing: "rgba(11,8,6,0.1)",

  orangeBright: "#a8440f", // orange text on white
  orangeDeep: "#a8440f",
  orangeSoft: "rgba(212,98,26,0.1)",
  orangeLine: "rgba(212,98,26,0.35)",
  orangeLineStrong: "rgba(212,98,26,0.55)",

  teal: "#a8440f",
  tealBright: "#a8440f",
  tealSoft: "rgba(212,98,26,0.1)",

  red: "#c8341f",
  redSoft: "rgba(200,52,31,0.1)",
  redText: "#a82a17",
  amber: "#b86e0a",
  amberSoft: "rgba(184,110,10,0.12)",
  blue: "#6b6560",
  blueSoft: "rgba(11,8,6,0.05)",
  blueText: "#2e2a27",
  greenSoft: "rgba(212,98,26,0.1)",

  markerBg: "#ffffff",
};

export const colors = { ...DARK };

export const fonts = {
  regular: "Onest_400Regular",
  medium: "Onest_500Medium",
  semibold: "Onest_600SemiBold",
  bold: "Onest_700Bold",
  display: "Unbounded_600SemiBold", // the "Vig(o)ra" logo only
  title: "Oswald_700Bold", // big headings and screen titles, in capitals
  number: "Oswald_600SemiBold", // big numbers: urgency, counters
};

// A color with an alpha, from "#rrggbb".
export function alpha(hex, value) {
  const n = parseInt(hex.replace("#", ""), 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${value})`;
}

// Mix a "#rrggbb" color with white (amount 0..1), for light icon strokes.
export function lighten(hex, amount) {
  const n = parseInt(hex.replace("#", ""), 16);
  const mix = (c) => Math.round(c + (255 - c) * amount);
  return `rgb(${mix((n >> 16) & 255)},${mix((n >> 8) & 255)},${mix(n & 255)})`;
}

// ---------- Appearance: theme, larger text, less motion ----------

const LARGE_TEXT = 1.125; // the same as the web apps
const KEYS = { theme: "vigora.theme", large: "vigora.textLarge", motion: "vigora.lessMotion" };

// theme: "dark", "light" or "system" (like the phone). lessMotion: null follows the phone.
let prefs = { theme: "system", large: false, lessMotion: null };
let scheme = "dark"; // the theme in use
const builders = [];
const listeners = new Set();

function resolveScheme() {
  if (prefs.theme === "light" || prefs.theme === "dark") return prefs.theme;
  return Appearance.getColorScheme() === "light" ? "light" : "dark";
}

export function isLight() {
  return scheme === "light";
}

export function getPrefs() {
  return prefs;
}

// A font size scaled for "larger text", for the few sizes given inline.
export function fs(size) {
  return prefs.large ? Math.round(size * LARGE_TEXT * 10) / 10 : size;
}

function scaleText(sheet) {
  if (!prefs.large) return sheet;
  Object.values(sheet).forEach((style) => {
    if (!style || typeof style !== "object") return;
    if (typeof style.fontSize === "number") style.fontSize = Math.round(style.fontSize * LARGE_TEXT * 10) / 10;
    if (typeof style.lineHeight === "number") style.lineHeight = Math.round(style.lineHeight * LARGE_TEXT * 10) / 10;
  });
  return sheet;
}

// A style sheet that follows the theme and the text size: the factory runs again on a change
// and the same object gets the new styles, so `styles.x` in a component is always current.
export function createStyles(factory) {
  const holder = {};
  const build = () => {
    const next = StyleSheet.create(scaleText(factory()));
    Object.keys(holder).forEach((key) => delete holder[key]);
    Object.assign(holder, next);
  };
  build();
  builders.push(build);
  return holder;
}

function apply() {
  scheme = resolveScheme();
  Object.assign(colors, scheme === "light" ? LIGHT : DARK);
  builders.forEach((build) => build());
  listeners.forEach((listener) => listener({ ...prefs, scheme }));
}

// Called with { theme, large, lessMotion, scheme } after every change.
export function onAppearance(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

// Read the saved choices once, before the first screen is drawn.
export async function loadAppearance() {
  try {
    const [theme, large, motion] = await Promise.all([
      SecureStore.getItemAsync(KEYS.theme),
      SecureStore.getItemAsync(KEYS.large),
      SecureStore.getItemAsync(KEYS.motion),
    ]);
    prefs = {
      theme: theme === "light" || theme === "dark" ? theme : "system",
      large: large === "on",
      lessMotion: motion === "on" ? true : motion === "off" ? false : null,
    };
  } catch (e) {
    /* the defaults stay */
  }
  apply();
}

// Change one or more choices: { theme }, { large } or { lessMotion }. Saved on the phone.
export async function setAppearance(change) {
  prefs = { ...prefs, ...change };
  apply();
  try {
    if ("theme" in change) {
      if (prefs.theme === "system") await SecureStore.deleteItemAsync(KEYS.theme);
      else await SecureStore.setItemAsync(KEYS.theme, prefs.theme);
    }
    if ("large" in change) await SecureStore.setItemAsync(KEYS.large, prefs.large ? "on" : "off");
    if ("lessMotion" in change) await SecureStore.setItemAsync(KEYS.motion, prefs.lessMotion ? "on" : "off");
  } catch (e) {
    /* not saved: it still works until the app is closed */
  }
}

// "Like the phone": follow the phone when its theme changes.
Appearance.addChangeListener(() => {
  if (prefs.theme === "system") apply();
});
