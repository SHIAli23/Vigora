// Colors and fonts, the same as the dark theme of the web apps (frontend/shared/vigora.css):
// near-black surfaces, orange as the brand accent, red only for emergencies and errors.

export const colors = {
  canvas: "#070504",
  surface: "#100c0a",
  surface2: "#16110e",
  surface3: "#201813",
  ink: "#f5f3f1",
  inkSoft: "#b9b4af",
  inkFaint: "#8e8984",
  line: "rgba(255,255,255,0.08)",
  lineStrong: "rgba(255,255,255,0.15)",

  orange: "#d4621a",
  orangeBright: "#f4ae52", // small orange text on dark: readable at 4.5:1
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
