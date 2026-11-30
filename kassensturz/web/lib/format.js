// German formatting helpers. All money values from the API are integer cents.

const eurFormat = new Intl.NumberFormat("de-DE", { style: "currency", currency: "EUR" });
const eurRound = new Intl.NumberFormat("de-DE", { style: "currency", currency: "EUR", maximumFractionDigits: 0 });
const numFormat = new Intl.NumberFormat("de-DE");

export const MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"];
export const MONTHS_SHORT = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
export const WEEKDAYS = ["Sonntag", "Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag"];

/** 123456 -> "1.234,56 €" ; sign: true adds "+" for positive values. */
export function eur(cents, { sign = false, round = false } = {}) {
  if (cents === null || cents === undefined || Number.isNaN(cents)) return "–";
  const text = (round ? eurRound : eurFormat).format(cents / 100);
  return sign && cents > 0 ? `+${text}` : text.replace("-", "−");
}

/** Compact for axes and tight spots: 1.234 € / 12,3 Tsd. € */
export function eurShort(cents) {
  if (cents === null || cents === undefined) return "–";
  const value = cents / 100;
  const abs = Math.abs(value);
  if (abs >= 100000) return `${numFormat.format(Math.round(value / 1000))} Tsd. €`.replace("-", "−");
  if (abs >= 10000) return `${(value / 1000).toLocaleString("de-DE", { maximumFractionDigits: 1 })} Tsd. €`.replace("-", "−");
  return eurRound.format(value).replace("-", "−");
}

/** Split for the hero number: ["1.234", ",56 €"]. */
export function eurParts(cents) {
  const text = eur(cents);
  const match = text.match(/^(.*?)(,\d\d)\s?€$/);
  return match ? [match[1], `${match[2]} €`] : [text, ""];
}

export function amountClass(cents) {
  return cents > 0 ? "pos" : "";
}

export function parseISO(iso) {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  return new Date(y, m - 1, d);
}

export function isoDate(date) {
  const p = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${p(date.getMonth() + 1)}-${p(date.getDate())}`;
}

/** "30.11.2026" */
export function dateDE(iso) {
  if (!iso) return "–";
  const d = parseISO(iso);
  return `${d.getDate()}.${d.getMonth() + 1}.${d.getFullYear()}`;
}

/** "30. Nov." or with year if not the current one */
export function dateShort(iso) {
  if (!iso) return "–";
  const d = parseISO(iso);
  const sameYear = d.getFullYear() === new Date().getFullYear();
  return `${d.getDate()}. ${MONTHS_SHORT[d.getMonth()]}${sameYear ? "" : " " + d.getFullYear()}`;
}

/** "Heute", "Gestern", "Morgen", "Montag, 30. November" */
export function dayLabel(iso) {
  const d = parseISO(iso);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const diff = Math.round((d - today) / 86400000);
  if (diff === 0) return "Heute";
  if (diff === -1) return "Gestern";
  if (diff === 1) return "Morgen";
  const year = d.getFullYear() === today.getFullYear() ? "" : ` ${d.getFullYear()}`;
  return `${WEEKDAYS[d.getDay()]}, ${d.getDate()}. ${MONTHS[d.getMonth()]}${year}`;
}

/** "in 3 Tagen", "vor 2 Tagen", "heute" */
export function relativeDays(iso) {
  const d = parseISO(iso);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const diff = Math.round((d - today) / 86400000);
  if (diff === 0) return "heute";
  if (diff === 1) return "morgen";
  if (diff === -1) return "gestern";
  return diff > 0 ? `in ${diff} Tagen` : `vor ${-diff} Tagen`;
}

/** "2026-11" -> "November 2026" */
export function monthLabel(month, short = false) {
  const [y, m] = month.split("-").map(Number);
  return short ? `${MONTHS_SHORT[m - 1]} ${String(y).slice(2)}` : `${MONTHS[m - 1]} ${y}`;
}

export function shiftMonth(month, delta) {
  const [y, m] = month.split("-").map(Number);
  const d = new Date(y, m - 1 + delta, 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

export function currentMonth() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
}

export function pct(value, digits = 0) {
  if (value === null || value === undefined || !Number.isFinite(value)) return "–";
  return `${value.toLocaleString("de-DE", { maximumFractionDigits: digits, minimumFractionDigits: digits })} %`;
}

export function timeAgo(isoUtc) {
  if (!isoUtc) return "noch nie";
  const then = new Date(isoUtc.endsWith("Z") ? isoUtc : isoUtc + "Z");
  const minutes = Math.round((Date.now() - then.getTime()) / 60000);
  if (minutes < 1) return "gerade eben";
  if (minutes < 60) return `vor ${minutes} Min.`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `vor ${hours} Std.`;
  const days = Math.round(hours / 24);
  return days === 1 ? "gestern" : `vor ${days} Tagen`;
}

/** Text a user types ("12,50", "1.200", "-3.5") -> cents, or null. */
export function parseEuro(text) {
  if (text === null || text === undefined) return null;
  let s = String(text).trim().replace(/[€\s]/g, "").replace("−", "-");
  if (!s) return null;
  if (s.includes(",")) s = s.replace(/\./g, "").replace(",", ".");
  else if (/^\-?\d{1,3}(\.\d{3})+$/.test(s)) s = s.replace(/\./g, "");
  const value = Number(s);
  return Number.isFinite(value) ? Math.round(value * 100) : null;
}

/** Cents -> editable text "12,50" */
export function centsToInput(cents) {
  if (cents === null || cents === undefined) return "";
  return (cents / 100).toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2, useGrouping: false });
}

export const INTERVALS = [
  ["weekly", "wöchentlich"], ["biweekly", "alle 2 Wochen"], ["monthly", "monatlich"], ["bimonthly", "alle 2 Monate"],
  ["quarterly", "vierteljährlich"], ["fourmonthly", "alle 4 Monate"], ["halfyearly", "halbjährlich"], ["yearly", "jährlich"],
];

export const ACCOUNT_TYPES = { giro: "Girokonto", credit: "Kreditkarte", savings: "Sparkonto", depot: "Depot", cash: "Bargeld", other: "Sonstiges" };
