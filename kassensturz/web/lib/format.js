// German formatting helpers. All money values from the API are integer cents.
// Rules (design-spec §1.5): minus is U+2212, only income carries "+", a no-break space goes
// before "€" and "%", dates come from Intl ("23. Dez.", "4. März"), the year only when it is
// not the current one.

const NBSP = " ";
const MINUS = "−";

const eurFormat = new Intl.NumberFormat("de-DE", { style: "currency", currency: "EUR" });
const eurRound = new Intl.NumberFormat("de-DE", { style: "currency", currency: "EUR", maximumFractionDigits: 0 });
const numFormat = new Intl.NumberFormat("de-DE");
const numFormat1 = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 1 });
const dayMonth = new Intl.DateTimeFormat("de-DE", { day: "numeric", month: "short" });
const dayMonthYear = new Intl.DateTimeFormat("de-DE", { day: "numeric", month: "short", year: "numeric" });
const timeFormat = new Intl.DateTimeFormat("de-DE", { hour: "numeric", minute: "2-digit" });

export const MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"];
export const MONTHS_SHORT = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
// The short month as German writes it on its own (D16): the same table as the server's `label_short` of the
// Verlauf (engine/text.py MONTHS_SHORT_DE). Fixed, because Intl's stand-alone form drops the dot („Jan").
const MONTHS_ABBR = ["Jan.", "Feb.", "März", "Apr.", "Mai", "Juni", "Juli", "Aug.", "Sept.", "Okt.", "Nov.", "Dez."];

/** „Jan.", „Juli", „Sept." for "2026-01" or "2026-01-15"; "" for anything else. */
export function monthShortDE(value) {
  const m = Number(String(value ?? "").slice(5, 7));
  return /^\d{4}-\d{2}/.test(String(value ?? "")) && m >= 1 && m <= 12 ? MONTHS_ABBR[m - 1] : "";
}
export const WEEKDAYS = ["Sonntag", "Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag"];
// Fixed table: some ICU builds drop the dot ("Sa" instead of "Sa.").
const WEEKDAYS_SHORT = ["So.", "Mo.", "Di.", "Mi.", "Do.", "Fr.", "Sa."];

const isNumber = (value) => typeof value === "number" && Number.isFinite(value);
// Intl writes a hyphen-minus; the UI uses the real minus sign everywhere.
const minus = (text) => text.replace("-", MINUS);

// A negative zero (−0, or an amount that rounds to it) is written as plain „0" – never „−0,00 €" (QA-09).
const plainZero = (value) => (Object.is(value, -0) ? 0 : value);
const zeroText = (text) => text.replace(/^-(?=0(?:,0+)?\s?€$)/, "");

/** 123456 -> "1.234,56 €" ; sign: true adds "+" for positive values. */
export function eur(cents, { sign = false, round = false } = {}) {
  if (!isNumber(cents)) return "–";
  const text = minus(zeroText((round ? eurRound : eurFormat).format(plainZero(cents) / 100)));
  return sign && cents > 0 ? `+${text}` : text;
}

/** Whole euros for sentences, tiles, section headers: "1.991 €" (sign: "+1.991 €" for income). */
export function eurWhole(cents, { sign = false } = {}) {
  if (!isNumber(cents)) return "–";
  const text = minus(zeroText(eurRound.format(Math.round(cents / 100) || 0)));
  return sign && cents > 0 ? `+${text}` : text;
}

/** One unit of an axis: „1,5 Mio. €", „28 Tsd. €" (one decimal below 100 of the unit, none above). */
function axisUnit(value, size, word) {
  const scaled = value / size;
  const text = Math.abs(scaled) >= 100 ? numFormat.format(Math.round(scaled) || 0) : numFormat1.format(plainZero(Math.round(scaled * 10) / 10) || 0);
  return minus(`${text}${NBSP}${word}${NBSP}€`);
}

/** Axis ticks: „0 €", „4.000 €", from 10.000 € on „28 Tsd. €", from 1 Mio. on „1,5 Mio. €", then „2 Mrd. €" (QA-05). */
export function eurAxis(cents) {
  if (!isNumber(cents)) return "–";
  const value = cents / 100;
  const size = Math.abs(value);
  if (size >= 1e9) return axisUnit(value, 1e9, "Mrd.");
  if (size >= 1e6) return axisUnit(value, 1e6, "Mio.");
  if (size >= 10000) return axisUnit(value, 1000, "Tsd.");
  return minus(zeroText(eurRound.format(plainZero(value))));
}

/** Compact for axes and tight spots: 1.234 € / 12,3 Tsd. € (compat; new code uses eurAxis). */
export function eurShort(cents) {
  if (cents === null || cents === undefined) return "–";
  return eurAxis(cents);
}

/** Split for the hero number: ["1.234", ",56 €"]. */
export function eurParts(cents) {
  const text = eur(cents);
  const match = text.match(/^(.*?)(,\d\d)\s?€$/);
  return match ? [match[1], `${match[2]}${NBSP}€`] : [text, ""];
}

/** Spoken form for aria-labels: "6.374,14 Euro", "minus 12,00 Euro". */
export function eurSpoken(cents, { whole = false } = {}) {
  if (!isNumber(cents)) return "";
  const text = whole ? eurWhole(cents) : eur(cents);
  return text.replace(MINUS, "minus ").replace(/\s?€$/, " Euro");
}

export function amountClass(cents) {
  return cents > 0 ? "pos" : "";
}

export function parseISO(iso) {
  const [y, m, d] = String(iso).slice(0, 10).split("-").map(Number);
  return new Date(y, m - 1, d);
}

export function isoDate(date) {
  const p = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${p(date.getMonth() + 1)}-${p(date.getDate())}`;
}

// The Mac's day (GET /api/onboarding `today`, QA-19): „Heute", „Gestern" and „in 3 Tagen" follow the day on
// the Mac, so the phone in another time zone never calls the Mac's today „Morgen". Kept with the phone's day
// it was read on: when the phone's day moves on (midnight), the Mac's day moves on with it.
let macDay = null;

/** Set the Mac's today ("YYYY-MM-DD"); anything else goes back to the phone's own date. */
export function setToday(iso) {
  const text = typeof iso === "string" ? iso.trim() : "";
  macDay = /^\d{4}-\d{2}-\d{2}$/.test(text) && isoDate(parseISO(text)) === text ? { mac: text, phone: isoDate(new Date()) } : null;
}

/** Today as "YYYY-MM-DD": the Mac's day when known (setToday), else the phone's local date. */
export function todayISO() {
  const phone = isoDate(new Date());
  if (!macDay) return phone;
  if (phone === macDay.phone) return macDay.mac;
  const shift = Math.round((parseISO(phone) - parseISO(macDay.phone)) / 86400000);
  const day = parseISO(macDay.mac);
  day.setDate(day.getDate() + shift);
  return isoDate(day);
}

const thisYear = () => Number(todayISO().slice(0, 4));

function daysFromToday(iso) {
  return Math.round((parseISO(iso) - parseISO(todayISO())) / 86400000);
}

function validDate(iso) {
  return typeof iso === "string" && /^\d{4}-\d{2}-\d{2}/.test(iso) && !Number.isNaN(parseISO(iso).getTime());
}

/** "30.11.2026" */
export function dateDE(iso) {
  if (!validDate(iso)) return "–";
  const d = parseISO(iso);
  return `${d.getDate()}.${d.getMonth() + 1}.${d.getFullYear()}`;
}

/** "30. Nov" (compat) – new code uses dateShortDE. No-break spaces: the day stays with its month (W17). */
export function dateShort(iso) {
  if (!validDate(iso)) return "–";
  const d = parseISO(iso);
  const sameYear = d.getFullYear() === thisYear();
  return `${d.getDate()}.${NBSP}${MONTHS_SHORT[d.getMonth()]}${sameYear ? "" : NBSP + d.getFullYear()}`;
}

/**
 * "23. Dez.", "4. März", "1. Juni"; "23. Dez. 2025" when not this year. A no-break space after the day and
 * before the year, so a date never breaks across two lines (W17).
 */
export function dateShortDE(iso) {
  if (!validDate(iso)) return "–";
  const d = parseISO(iso);
  return (d.getFullYear() === thisYear() ? dayMonth : dayMonthYear).format(d).replace(/ /g, NBSP);
}

/** Within ±7 days relative ("heute", "morgen", "übermorgen", "in 3 Tagen", "gestern", "vor 3 Tagen"), else dateShortDE. */
export function relDay(iso) {
  if (!validDate(iso)) return "–";
  const diff = daysFromToday(iso);
  if (diff === 0) return "heute";
  if (diff === 1) return "morgen";
  if (diff === 2) return "übermorgen";
  if (diff === -1) return "gestern";
  if (diff > 0 && diff <= 7) return `in ${diff} Tagen`;
  if (diff < 0 && diff >= -7) return `vor ${-diff} Tagen`;
  return dateShortDE(iso);
}

/** "Mi." */
export function weekdayShort(iso) {
  if (!validDate(iso)) return "";
  return WEEKDAYS_SHORT[parseISO(iso).getDay()];
}

/** Day group header: "Heute, Di. 1. Dez.", "Gestern, Mo. 30. Nov.", "Fr. 27. Nov." */
export function dayHead(iso) {
  if (!validDate(iso)) return "";
  const diff = daysFromToday(iso);
  const base = `${weekdayShort(iso)} ${dateShortDE(iso)}`;
  if (diff === 0) return `Heute, ${base}`;
  if (diff === -1) return `Gestern, ${base}`;
  if (diff === 1) return `Morgen, ${base}`;
  return base;
}

/** "27. Nov. – 23. Dez."; across a turn of the year both ends with their year: "24. Dez. 2025 – 23. Dez. 2026" (FR4-02). */
export function periodLabel(start, end) {
  if (!validDate(start) || !validDate(end)) return "";
  if (start.slice(0, 4) === end.slice(0, 4)) return `${dateShortDE(start)} – ${dateShortDE(end)}`;
  const withYear = (iso) => dayMonthYear.format(parseISO(iso)).replace(/ /g, NBSP);
  return `${withYear(start)} – ${withYear(end)}`;
}

/** V4-web-05: both ends of a range for a sentence („vom … bis …"); across a year both carry their year, like periodLabel. */
export function rangeEnds(start, end) {
  if (!validDate(start) || !validDate(end) || start.slice(0, 4) === end.slice(0, 4)) return [dateShortDE(start), dateShortDE(end)];
  const withYear = (iso) => dayMonthYear.format(parseISO(iso)).replace(/ /g, NBSP);
  return [withYear(start), withYear(end)];
}

/** One sentence end (PH-08): „bis 23. Dez." stays „bis 23. Dez.", „bis heute" becomes „bis heute." – never „Dez..". */
export function sentence(text) {
  const t = String(text ?? "").trim();
  return t ? `${t.replace(/[.\s]+$/, "")}.` : "";
}

/** "Heute", "Gestern", "Morgen", "Montag, 30. November" (compat) */
export function dayLabel(iso) {
  if (!validDate(iso)) return "";
  const d = parseISO(iso);
  const diff = daysFromToday(iso);
  if (diff === 0) return "Heute";
  if (diff === -1) return "Gestern";
  if (diff === 1) return "Morgen";
  const year = d.getFullYear() === thisYear() ? "" : ` ${d.getFullYear()}`;
  return `${WEEKDAYS[d.getDay()]}, ${d.getDate()}. ${MONTHS[d.getMonth()]}${year}`;
}

/** "in 3 Tagen", "vor 2 Tagen", "heute" (compat; new code uses relDay) */
export function relativeDays(iso) {
  if (!validDate(iso)) return "";
  const diff = daysFromToday(iso);
  if (diff === 0) return "heute";
  if (diff === 1) return "morgen";
  if (diff === -1) return "gestern";
  return diff > 0 ? `in ${diff} Tagen` : `vor ${-diff} Tagen`;
}

/** "2026-11" -> "November 2026" */
export function monthLabel(month, short = false) {
  const [y, m] = String(month).split("-").map(Number);
  if (!y || !m) return "";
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

/** 12.5 -> "12,5 %" (value is already a percentage). */
export function pct(value, digits = 0) {
  if (!isNumber(value)) return "–";
  return `${value.toLocaleString("de-DE", { maximumFractionDigits: digits, minimumFractionDigits: digits })}${NBSP}%`;
}

/** Ratio against a baseline in words: -0.12 -> "12 % weniger", 0.3 -> "30 % mehr", ~0 -> "genauso viel". */
export function pctWords(ratio, { more = "mehr", less = "weniger" } = {}) {
  if (!isNumber(ratio)) return "–";
  const percent = Math.round(Math.abs(ratio) * 100);
  if (percent === 0) return "genauso viel";
  return `${numFormat.format(percent)}${NBSP}% ${ratio > 0 ? more : less}`;
}

function parseUtc(isoUtc) {
  if (!isoUtc) return null;
  const text = String(isoUtc);
  const date = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(text) ? text : `${text}Z`);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** "9:12" (local time of a UTC timestamp) */
export function timeHM(isoUtc) {
  const date = parseUtc(isoUtc);
  return date ? timeFormat.format(date) : "";
}

/** "gerade eben", "vor 5 Min.", "vor 2 Std.", "gestern", "vor 3 Tagen" */
export function agoShort(isoUtc) {
  const then = parseUtc(isoUtc);
  if (!then) return "noch nie";
  const minutes = Math.round((Date.now() - then.getTime()) / 60000);
  if (minutes < 1) return "gerade eben";
  if (minutes < 60) return `vor ${minutes} Min.`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `vor ${hours} Std.`;
  const days = Math.round(hours / 24);
  return days === 1 ? "gestern" : `vor ${days} Tagen`;
}

/** compat alias of agoShort */
export function timeAgo(isoUtc) {
  return agoShort(isoUtc);
}

/** Text a user types ("12,50", "1.200", "-3.5") -> cents, or null. */
export function parseEuro(text) {
  if (text === null || text === undefined) return null;
  let s = String(text).trim().replace(/[€\s ]/g, "").replace(MINUS, "-");
  if (!s) return null;
  if (s.includes(",")) s = s.replace(/\./g, "").replace(",", ".");
  else if (/^-?\d{1,3}(\.\d{3})+$/.test(s)) s = s.replace(/\./g, "");
  const value = Number(s);
  return Number.isFinite(value) ? Math.round(value * 100) : null;
}

/** Cents -> editable text "12,50" */
export function centsToInput(cents) {
  if (!isNumber(cents)) return "";
  return (cents / 100).toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2, useGrouping: false });
}

/** Masked IBAN "DE…1234" (the server masks too; this is the client-side second line of defence). */
export function maskIban(iban) {
  const text = String(iban || "").replace(/\s+/g, "");
  if (!text) return "";
  if (text.includes("…") || text.length < 9) return text;
  return `${text.slice(0, 2)}…${text.slice(-4)}`;
}

export const INTERVALS = [
  ["weekly", "wöchentlich"], ["biweekly", "alle 2 Wochen"], ["monthly", "monatlich"], ["bimonthly", "alle 2 Monate"],
  ["quarterly", "vierteljährlich"], ["fourmonthly", "alle 4 Monate"], ["halfyearly", "halbjährlich"], ["yearly", "jährlich"],
];

export const ACCOUNT_TYPES = { giro: "Girokonto", credit: "Kreditkarte", savings: "Sparkonto", depot: "Depot", cash: "Bargeld", other: "Sonstiges" };
