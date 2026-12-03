// Small text helpers, the same wording as the web apps, in the current language.

import { formatNumber, label, t } from "./i18n";

function toDate(value) {
  // The server sends UTC times; add the "Z" if it is missing.
  if (typeof value === "string" && !/[zZ]|[+-]\d\d:?\d\d$/.test(value)) value += "Z";
  return new Date(value);
}

export function timeAgo(value) {
  const seconds = Math.max(0, Math.round((Date.now() - toDate(value).getTime()) / 1000));
  if (seconds < 45) return t("time.justNow");
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return t("time.minAgo", { count: minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return t("time.hoursAgo", { count: hours });
  return t("time.daysAgo", { count: Math.floor(hours / 24) });
}

export function people(n) {
  return t("unit.people", { count: n });
}

export function formatDistance(meters) {
  if (meters == null || isNaN(meters)) return "";
  if (meters < 1000) return t("unit.m", { value: Math.round(meters / 10) * 10 });
  return t("unit.km", { value: Math.round(meters / 100) / 10 });
}

// "14:05" in local time.
export function clock(value) {
  const date = toDate(value);
  return String(date.getHours()).padStart(2, "0") + ":" + String(date.getMinutes()).padStart(2, "0");
}

// The name of an incident type by its key; an unknown type keeps the server's label.
export function typeName(key, fallback) {
  return label("type", key, fallback);
}

export function statusName(key, fallback) {
  return label("status", key, fallback);
}

export { formatNumber, toDate };
