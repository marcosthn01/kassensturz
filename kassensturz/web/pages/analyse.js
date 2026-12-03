// Ausgaben `#/ausgaben` and Kategorie `#/ausgaben/kategorie/:id` (design-spec §5.6, §5.7):
// „Wofür geht mein Geld drauf?"
//
// Same periods everywhere (§1.1 rule 6): the Gehaltsmonat (or calendar month) comes from the server
// (api-contract §2.1, §3.5); the page only keeps the offset `p` (≤ 0) and the account scope
// `accounts` in the URL. Changing either one updates the content in place (the old content stays
// `.is-stale` while loading), so focus and scroll position stay where they were.
//
// Read-only: nothing here moves money. The only links out are to other pages of the app.
// Third-party text (merchant names) is only ever shown as a row title, escaped by html``.
// Helpers shared with the Rückblick (rueckblick.js, same package) are exported at the top.

import { api, ApiError, qs } from "../lib/api.js";
import { columnChart, meter, rankBar, tableView } from "../lib/charts.js";
import {
  avatar, busy, CHEVRON, demoAllowed, disclosure, emptyState, errorCard, fitAmounts, group, hero, html, icon, iconTile, mount, on, pageHeader, row, section, segmented, sheet,
  showError, skeleton, tag, toast,
} from "../lib/dom.js";
import { dateShortDE, eur, eurWhole, isoDate, MONTHS, pct, pctWords, periodLabel, rangeEnds, timeHM, todayISO } from "../lib/format.js";
import { accountMenu, accounts, budgetSummaryRow, budgetTotal, budgetWords, categories, openTransaction, txRow } from "../lib/shared.js";

export const css = "analyse";
export const shell = 2;

// ---------------------------------------------------------------------------- shared helpers (also rueckblick.js)

export const MONTH_RE = /^(\d{4})-(0[1-9]|1[0-2])$/;
const ISO_RE = /^\d{4}-\d{2}-\d{2}$/;
export const isCents = (value) => typeof value === "number" && Number.isFinite(value);
export const list = (value) => (Array.isArray(value) ? value : []);
export const idOk = (value) => /^\d{1,9}$/.test(String(value ?? ""));
const clamp01 = (value) => Math.max(0, Math.min(1, isCents(value) ? value : 0));
const count = (n) => Number(n).toLocaleString("de-DE");
export const plural = (n, one, many) => `${count(n)} ${n === 1 ? one : many}`;
/** „487" – whole euros without the sign, for „487 von 650 €". */
export const wholeNumber = (cents) => eurWhole(cents).replace(/\s?€$/, "");

/** „Gehaltsmonat" in salary mode, „Monat" otherwise (vocabulary §1.4); `dat` = „in den … Gehaltsmonaten". */
export function periodWords(mode) {
  const salary = mode === "salary";
  return { one: salary ? "Gehaltsmonat" : "Monat", many: salary ? "Gehaltsmonate" : "Monate", dat: salary ? "Gehaltsmonaten" : "Monaten" };
}

/** „November" for 2026-11; the year only when it is not this year („Dezember 2025"). */
export function monthName(labelMonth, { year = true } = {}) {
  const match = MONTH_RE.exec(String(labelMonth || ""));
  if (!match) return "";
  const name = MONTHS[Number(match[2]) - 1];
  return year && Number(match[1]) !== new Date().getFullYear() ? `${name} ${match[1]}` : name;
}

function timesText(factor) {
  const rounded = factor < 10 ? Math.round(factor * 10) / 10 : Math.round(factor);
  if (rounded === 2) return "doppelt so viel wie üblich";
  return `${rounded.toLocaleString("de-DE")}-mal so viel wie üblich`;
}

/**
 * Hero and tile delta against „üblich" (§5.6): within ±5 % „wie üblich", else „12 % weniger als
 * üblich" / „12 % mehr als üblich"; from about twice as much on „doppelt so viel wie üblich" or
 * „3,5-mal so viel wie üblich" (a plain „250 % mehr" is hard to read). null without a baseline.
 */
export function compareDelta(value, base, { higherIsGood = false } = {}) {
  if (!isCents(value) || !isCents(base) || base <= 0) return null;
  // Nothing at all: „100 % weniger als üblich" is a riddle, the usual amount is the answer.
  if (value <= 0 && eurWhole(base) !== "0 €") return { dir: "down", good: !higherIsGood, text: `üblich: ${eurWhole(base)}` };
  const ratio = value / base - 1;
  if (Math.abs(ratio) <= 0.05) return { dir: "flat", good: null, text: "wie üblich" };
  const up = ratio > 0;
  return { dir: up ? "up" : "down", good: up === higherIsGood, text: up && ratio >= 0.95 ? timesText(value / base) : `${pctWords(ratio)} als üblich` };
}

/** Row meta against „üblich" in euros: „wie üblich", „79 € mehr als üblich", „12 € weniger als üblich". */
export function amountVsTypical(total, typical) {
  if (!isCents(total) || !isCents(typical)) return "";
  const diff = total - typical;
  if (Math.abs(diff) < Math.max(100, Math.abs(typical) * 0.05) || eurWhole(Math.abs(diff)) === "0 €") return "wie üblich";
  return `${eurWhole(Math.abs(diff))} ${diff > 0 ? "mehr" : "weniger"} als üblich`;
}

/** More than `base` by the page's own rule: over 5 % above it, or at least 1 € when nothing is usual. */
function isAbove(value, base) {
  if (!isCents(value) || !isCents(base)) return false;
  if (base <= 0) return value >= 100;
  return value > base * 1.05;
}

/**
 * „Mehr als üblich – nur durch feste Kosten" (api-contract §3.5, page rule): the total lies above
 * „üblich" while the flexible part (bookings without a contract) is not above its own usual part, so
 * the extra comes only from contract payments. Both numbers come from the server (`variable` /
 * `typical_variable`); without them the plain comparison stays (fail closed: no excuse is invented).
 */
export function onlyFixedMore(variable, typicalVariable) {
  return isCents(variable) && isCents(typicalVariable) && !isAbove(variable, typicalVariable);
}

export const FIXED_ONLY = Object.freeze({ dir: "flat", good: null, text: "mehr als üblich – nur durch feste Kosten" });

/** Hero delta against „üblich", with the fixed-costs rule for an „up". */
export function spendDelta(total, typical, variable, typicalVariable) {
  const delta = compareDelta(total, typical);
  return delta?.dir === "up" && onlyFixedMore(variable, typicalVariable) ? FIXED_ONLY : delta;
}

/** Row meta of a group against its „üblich": „wie üblich", „79 € mehr als üblich", „1.650 € mehr durch feste Kosten". */
export function groupVsTypical(g) {
  const plain = amountVsTypical(g.total, g.typical);
  if (/ mehr als üblich$/.test(plain) && onlyFixedMore(g.variable, g.typical_variable)) return plain.replace(/ als üblich$/, " durch feste Kosten");
  return plain;
}

/** Stat tile (§4.15): label, whole-euro value, delta {text, dir, good}, an optional footnote („inkl. Gemeinschaftskonto"). */
export function tile(label, value, delta, note = "") {
  // bad = amber (more than usual, less income); alert = red, only for a minus (design-spec §1.1.3)
  const tone = delta ? (delta.alert ? "alert" : delta.good === true ? "good" : delta.good === false ? "bad" : "") : "";
  const glyph = delta?.dir === "up" ? icon("arrow-up", { size: 12 }) : delta?.dir === "down" ? icon("arrow-down", { size: 12 }) : "";
  return html`<div class="tile"><div class="label">${label}</div><div class="value">${value}</div>${delta?.text ? html`<div class="delta ${tone}">${glyph}${delta.text}</div>` : ""}${note ? html`<div class="delta tile-note">${note}</div>` : ""}</div>`;
}

/** Share of a whole in words for tables and tooltips: „83 %", „unter 1 %", „–". */
export function shareText(part, whole) {
  if (!isCents(part) || !isCents(whole) || whole <= 0 || part <= 0) return "–";
  const value = (part / whole) * 100;
  return value < 1 ? "unter 1 %" : pct(Math.round(value));
}

/** Offset from the URL: an integer ≤ 0 (the server answers 404 beyond the data). */
function offsetFrom(value) {
  const text = String(value ?? "");
  if (!/^-?\d{1,3}$/.test(text)) return 0;
  return Math.min(0, Number(text)) || 0;
}

/** Account scope from the URL: "", "shared", "private" or the id of a visible account. */
export function validScope(value, accountList) {
  const text = String(value ?? "");
  if (text === "shared" || text === "private") return accountList.some((a) => a.shared) ? text : "";
  if (idOk(text)) return accountList.some((a) => String(a.id) === text) ? text : "";
  return "";
}

function scopeLabel(scope, accountList) {
  if (scope === "shared") return "Gemeinschaftskonto";
  if (scope === "private") return "Privat";
  if (scope) return accountList.find((a) => String(a.id) === scope)?.name || "Konto";
  return "Alle Konten";
}

export function scopeSentence(scope, accountList) {
  if (scope === "shared") return "Nur Gemeinschaftskonto";
  if (scope === "private") return "Nur private Konten";
  if (scope) return `Nur ${accountList.find((a) => String(a.id) === scope)?.name || "ein Konto"}`;
  return "";
}

const matches = (query) => Boolean(window.matchMedia?.(query).matches);
const bookingsLink = (params) => `#/buchungen${qs(params)}`;

function parseUtc(text) {
  const value = String(text || "");
  const date = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(value) ? value : `${value}Z`);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** „Stand heute, 9:12" from the newest sync of the visible accounts (adaptive subtitle context). */
function standText(accountList) {
  let latest = null;
  let latestText = "";
  for (const a of accountList) {
    const date = a.connection_last_sync_at ? parseUtc(a.connection_last_sync_at) : null;
    if (date && (!latest || date > latest)) {
      latest = date;
      latestText = a.connection_last_sync_at;
    }
  }
  if (!latest) return "";
  const yesterday = new Date();
  yesterday.setDate(yesterday.getDate() - 1);
  const day = isoDate(latest);
  const word = day === todayISO() ? "heute" : day === isoDate(yesterday) ? "gestern" : dateShortDE(day);
  return `Stand ${word}, ${timeHM(latestText)}`;
}

/** Turn an avatar (html``) into a node, e.g. to put it in front of the large title. */
function node(template) {
  const box = document.createElement("div");
  mount(box, template);
  return box.firstElementChild;
}

/**
 * Page lifetime: the shell runs the page's cleanup once its view has left the screen; `live()` also
 * turns false once the view has left the document, so nothing keeps running (or fetching) for a page
 * that is gone.
 */
function lifetime(view) {
  let stopped = false;
  const stops = [];
  const stop = () => {
    if (stopped) return;
    stopped = true;
    for (const fn of stops.splice(0)) {
      try {
        fn();
      } catch {
        /* keep stopping the rest */
      }
    }
  };
  return {
    live: () => !stopped && view.isConnected,
    onStop: (fn) => stops.push(fn),
    stop,
    cleanup: stop,
  };
}

// ---------------------------------------------------------------------------- period stepper (§5.6 filter row)

function filterRow({ start, end, p, first, scope, accountList, menu }) {
  return html`
    <div class="stepper" role="group" aria-label="Zeitraum">
      <button type="button" class="stepper-btn" data-step="-1" aria-label="Voriger Zeitraum" ${p <= first ? "disabled" : ""}>${icon("chevron-left", { size: 17, stroke: 2.4 })}</button>
      <span class="stepper-label" data-an-period>${periodLabel(start, end)}</span>
      <button type="button" class="stepper-btn" data-step="1" aria-label="Nächster Zeitraum" ${p >= 0 ? "disabled" : ""}>${icon("chevron-right", { size: 17, stroke: 2.4 })}</button>
    </div>
    ${menu ? html`<button type="button" class="menu-btn an-scope" data-scope aria-haspopup="menu" aria-expanded="false"><span data-scope-label>${scopeLabel(scope, accountList)}</span>${icon("chevron-down", { size: 12, stroke: 2.4 })}</button>` : ""}`;
}

/** Update the filter row in place: the focused button keeps its focus (and a new range is announced). */
function syncFilter(root, { start, end, p, first, scope, accountList }) {
  const box = root.querySelector("[data-an-filter]");
  if (!box) return;
  const label = box.querySelector("[data-an-period]");
  if (label) label.textContent = periodLabel(start, end);
  const prev = box.querySelector('[data-step="-1"]');
  const next = box.querySelector('[data-step="1"]');
  const focused = document.activeElement;
  if (prev) prev.disabled = p <= first;
  if (next) next.disabled = p >= 0;
  if (focused === prev && prev.disabled && next && !next.disabled) next.focus({ preventScroll: true });
  if (focused === next && next.disabled && prev && !prev.disabled) prev.focus({ preventScroll: true });
  const scopeText = box.querySelector("[data-scope-label]");
  if (scopeText) scopeText.textContent = scopeLabel(scope, accountList);
  const live = root.querySelector("[data-an-live]");
  if (live) live.textContent = `Zeitraum ${periodLabel(start, end)}`;
}

// ---------------------------------------------------------------------------- Ausgaben: blocks

function reviewRow(c) {
  const r = c.r;
  let month = "";
  if (!r.running) month = r.label_month;
  else if ((Number(r.days_elapsed) || 0) <= 7 && Number(r.first_offset) <= c.p - 1 && r.previous && (r.previous.expenses || r.previous.income)) {
    month = c.trend.find((t) => t.offset === c.p - 1)?.label_month || "";
  }
  if (!MONTH_RE.test(month)) return "";
  return group([row({
    lead: iconTile("calendar"),
    title: `Dein ${monthName(month)} im Rückblick`,
    meta: "Was rein- und rausging und was teurer wurde.",
    href: `#/ausgaben/rueckblick/${month}`,
  })], { cls: "an-review-row" });
}

function overviewHero(c) {
  const r = c.r;
  const n = Number(r.history_periods) || 0;
  const label = r.running ? `Ausgegeben seit ${dateShortDE(r.start)}` : `Ausgegeben vom ${rangeEnds(r.start, r.end).join(" bis ")}`;
  let explain;
  if (n < 2) explain = `Für einen Vergleich fehlt noch Verlauf – nach dem ersten vollen ${c.words.one} geht es los.`;
  // Running period (api-contract §3.5): flexible spending is compared „bis zum gleichen Tag", contract
  // payments by whole periods, so rent paid a day earlier than last time is never „11-mal so viel".
  // (the long rule, Verträge nach ganzen Gehaltsmonaten, stands in Hilfe › Begriffe › „üblich")
  else if (r.running) explain = `Üblich heißt: so viel wie im Schnitt der letzten ${n} ${c.words.many} bis zum gleichen Tag.`;
  else explain = `Üblich heißt: so viel wie im Schnitt der ${n} ${c.words.many} davor.`;
  const variable = isCents(r.variable) ? r.variable : isCents(r.expenses) && isCents(r.fixed) ? r.expenses - r.fixed : null;
  const delta = n >= 2 ? spendDelta(r.expenses, r.typical_spent, variable, r.typical_variable) : null;
  return hero({
    label,
    cents: isCents(r.expenses) ? r.expenses : 0,
    size: "md",
    delta,
    explain,
  });
}

/**
 * „Bilanz" = rein minus raus (design-spec §1.4: „übrig" is only for budgets). In a scoped view (one account,
 * the joint account, the private ones) the owner's own money between the scope and his other accounts counts
 * (api-contract §3.5, ST-04): plus what came in from them (`transfers_in`), minus what went out to them
 * (`transfers_out`) – so the joint account does not look like a loss, nor the private accounts like a gain.
 */
/** Cents rounded to whole euros (PH-07, V4-web-04: also the Bilanz tile of „Ausgaben“, so a Gehaltsmonat reads the same on both pages): each shown amount is a whole euro, so the Bilanz adds them. */
export const wholeCents = (v) => Math.round((Number(v) || 0) / 100) * 100;

/**
 * The Bilanz as it is shown (PH-07): whole Rein − whole Raus (+ the scoped own-account part, 0 unscoped), so
 * every row and tile reads Rein − Raus = Bilanz to the euro („5.277 € − 3.218 € = 2.059 €").
 */
export function shownBilanz({ income = 0, expenses = 0, left = 0 } = {}) {
  return wholeCents(income) - wholeCents(expenses) + wholeCents(left - income + expenses);
}

export function bilanzOf(r, scoped) {
  const income = isCents(r.income) ? r.income : 0;
  const expenses = isCents(r.expenses) ? r.expenses : 0;
  const paidIn = scoped && isCents(r.transfers_in) ? r.transfers_in : 0;
  const paidOut = scoped && isCents(r.transfers_out) ? r.transfers_out : 0;
  if (paidIn || paidOut) return income + paidIn - paidOut - expenses;
  return isCents(r.left) ? r.left : income - expenses;
}

/**
 * The tile „Eigene Konten" of a scoped view (ST-04): the signed net of the owner's own money in and out, or
 * null when nothing moved (no „Eingezahlt 0 €").
 */
export function ownAccountsTile(r, scoped) {
  const paidIn = scoped && isCents(r.transfers_in) && r.transfers_in > 0 ? r.transfers_in : 0;
  const paidOut = scoped && isCents(r.transfers_out) && r.transfers_out > 0 ? r.transfers_out : 0;
  if (!paidIn && !paidOut) return null;
  let text = "an deine anderen Konten";
  if (paidIn && paidOut) text = `rein ${eurWhole(paidIn)} · raus ${eurWhole(paidOut)}`;
  else if (paidIn) text = "von dir";
  return { value: eurWhole(paidIn - paidOut, { sign: true }), text };
}

function overviewTiles(c) {
  const r = c.r;
  const n = Number(r.history_periods) || 0;
  const income = isCents(r.income) ? r.income : 0;
  const scoped = Boolean(c.scope);
  const own = ownAccountsTile(r, scoped);
  // V4-web-04: the Bilanz as „Rein und raus" shows it (whole Rein − whole Raus …), the same euro on both pages.
  const left = shownBilanz({ income, expenses: isCents(r.expenses) ? r.expenses : 0, left: bilanzOf(r, scoped) });
  const saved = isCents(r.saved) ? r.saved : 0;
  let leftDelta = null;
  if (left < 0) leftDelta = { dir: "up", good: false, alert: true, text: "mehr ausgegeben als eingenommen" };
  // „davon" only when the savings fit into the Bilanz; otherwise they came from the balance. A scoped Bilanz has
  // the savings transfer already subtracted (inside transfers_out): never „davon" there (RN4-02).
  else if (saved > 0) leftDelta = { text: !scoped && saved <= left ? `davon ${eurWhole(saved)} gespart` : `${eurWhole(saved)} auf Rücklagen` };
  else leftDelta = { text: "Rein minus raus" };
  let incomeDelta = n >= 2 ? compareDelta(income, r.typical_income, { higherIsGood: true }) : null;
  // Running period, nothing in yet (e.g. the partner pays on the 25th): name the usual whole amount.
  if (r.running && income <= 0 && incomeDelta && isCents(r.avg_income) && r.avg_income > 0) {
    incomeDelta = { dir: "flat", good: null, text: `üblich: ${eurWhole(r.avg_income)} pro ${c.words.one}` };
  }
  // Rein / Raus is the one word pair for the totals (FR4-03, design-spec W04 „Rein minus raus."). With
  // „Eigene Konten" (scoped view) the Bilanz takes the whole second row: three tiles in one row would cut a value.
  return html`<div class="tiles an-tiles ${own ? "an-tiles-scoped" : ""}">
    ${tile("Rein", eurWhole(income), incomeDelta)}
    ${own ? tile("Eigene Konten", own.value, { text: own.text }) : ""}
    ${tile("Bilanz", eurWhole(left), leftDelta)}
  </div>`;
}

/** Hover/focus tooltip of a ranked bar (desktop): the share, then the baseline. */
function rankTip(value, label) {
  return html`<span class="chart-tip an-tip" aria-hidden="true"><span class="tip-value">${value}</span><span class="tip-label">${label}</span></span>`;
}

function rankRow(g, max, c) {
  const r = c.r;
  const total = g.total;
  const refund = total < 0;
  const href = idOk(g.id)
    ? `#/ausgaben/kategorie/${Number(g.id)}${qs({ p: c.p || "", accounts: c.scope })}`
    : bookingsLink({ kind: "uncategorized", start: r.start, end: r.end, account: c.scope });
  // Budgets are for all accounts: a scoped view (one account, the joint account) shows none.
  const budget = !c.scope && g.budget && isCents(g.budget.available) && isCents(g.budget.left) ? g.budget : null;
  let meta;
  let endTag = "";
  if (budget) {
    meta = `Budget: ${budgetWords(budget).leftText}`;
    if (budget.state === "over") endTag = tag("critical", "überschritten");
    else if (budget.state === "warn") endTag = tag("warning", "wird knapp");
  } else {
    const parts = [plural(Number(g.count) || 0, "Buchung", "Buchungen")];
    if (refund) parts.push("mehr erstattet als ausgegeben");
    else if (c.history && isCents(g.typical)) parts.push(groupVsTypical(g));
    meta = parts.filter(Boolean).join(" · ");
  }
  const share = shareText(total, r.expenses);
  const tipLabel = `${eurWhole(total)} von ${eurWhole(r.expenses)} deiner Ausgaben`;
  return html`<a class="item an-rank" href="${href}">
    ${avatar(g.key || "ohne", g.icon || "dots")}
    <span class="body">
      <span class="an-line"><span class="title">${g.name || "Ohne Kategorie"}</span><span class="amount ${refund ? "pos" : ""}">${refund ? eur(-total, { sign: true }) : eur(total)}</span></span>
      ${rankBar(refund ? 0 : total / max)}
      <span class="an-line an-sub"><span class="meta">${meta}</span>${endTag}</span>
    </span>
    ${CHEVRON}
    ${refund ? "" : rankTip(share, tipLabel)}
  </a>`;
}

function categoriesSection(c) {
  const r = c.r;
  const groups = list(r.groups).filter((g) => g && isCents(g.total) && g.total !== 0);
  const expenses = isCents(r.expenses) ? r.expenses : 0;
  if (!groups.length || expenses <= 0) {
    return section({
      title: "Nach Kategorien",
      count: eurWhole(Math.max(0, expenses)),
      body: group([row({ title: "In diesem Zeitraum gab es keine Ausgaben.", kind: "plain", cls: "an-quiet" })]),
    });
  }
  const max = Math.max(1, ...groups.map((g) => g.total));
  const rows = groups.map((g) => rankRow(g, max, c));
  const top = groups.find((g) => g.total > 0);
  const answer = top
    ? `Ausgaben nach Kategorien: am meisten für ${top.name || "Ohne Kategorie"}, ${eurWhole(top.total)}, das sind ${shareText(top.total, expenses)} deiner Ausgaben.`
    : "Ausgaben nach Kategorien";
  const typicalCell = (g) => (c.history && isCents(g.typical) ? eurWhole(g.typical) : "–");
  // On the running period „üblich" means „bis zum gleichen Tag": the header says so.
  const table = tableView(
    ["Kategorie", r.running ? "Bisher" : "Ausgegeben", r.running ? "Üblich bis heute" : "Üblich", "Anteil"],
    groups.map((g) => [g.name || "Ohne Kategorie", eur(g.total), typicalCell(g), shareText(g.total, expenses)]),
    [1, 2, 3],
  );
  return section({
    title: "Nach Kategorien",
    count: eurWhole(expenses),
    cls: "an-cats",
    // D18: „Als Tabelle" inside the card, like every other chart.
    body: html`<div class="group an-ranked" role="group" aria-label="${answer}">${rows.slice(0, 6)}${rows.length > 6 ? disclosure({ title: `Alle ${groups.length} Kategorien`, body: rows.slice(6), id: "an-more", open: c.ui.allOpen }) : ""}
      <div class="an-cats-table">${table}</div></div>`,
  });
}

function budgetRiskRow(b, tick) {
  const spent = isCents(b.spent) ? b.spent : 0;
  const over = b.state === "over";
  const ratio = b.available > 0 ? Math.max(0, spent) / b.available : 1;
  const { meta } = budgetWords(b);
  return html`<a class="item an-budget" href="#/ausgaben/budgets">
    ${avatar(b.group_key, b.icon)}
    <span class="body"><span class="an-line"><span class="title">${b.name || "Budget"}</span>${over ? tag("critical", "überschritten") : tag("warning", "wird knapp")}</span>
      ${meter(ratio, over ? "over" : "warn", tick, { dense: true, hidden: true })}
      <span class="meta">${meta}</span></span>
    ${CHEVRON}</a>`;
}

function budgetsSection(c) {
  const data = c.budgets;
  // Budgets count every account: not in a scoped view (W31).
  if (c.scope || !data || typeof data !== "object") return "";
  const items = list(data.items).filter((b) => b && isCents(b.available) && isCents(b.spent));
  const period = data.period || {};
  const running = Boolean(period.running);
  if (!items.length) {
    if (!running) return "";
    return section({
      title: "Budgets",
      body: group([row({
        lead: iconTile("target"),
        title: "Budget festlegen",
        meta: "Grenzen pro Kategorie – mit Warnung, bevor es knapp wird.",
        href: "#/ausgaben/budgets?new=1",
        cls: "an-cta",
      })]),
    });
  }
  const n = items.length;
  const over = items.filter((b) => b.state === "over");
  const warn = items.filter((b) => b.state === "warn");
  if (!running) {
    const kept = n - over.length;
    return section({
      title: "Budgets",
      link: { label: "Alle", href: "#/ausgaben/budgets" },
      body: group([row({
        lead: iconTile("target"),
        title: `${count(kept)} von ${plural(n, "Budget", "Budgets")} eingehalten`,
        meta: over.length ? `Drüber: ${over.map((b) => b.name || "Budget").join(", ")}` : "Alle im Rahmen geblieben.",
        cls: "an-budget-sum",
        href: MONTH_RE.test(period.label_month || "") ? `#/ausgaben/rueckblick/${period.label_month}` : "#/ausgaben/budgets",
      })]),
    });
  }
  // The sum as the rows show it (every booking once, nested budgets not again, refunds never above the
  // budget, D01); the one summary row of the Übersicht too (D08): „Alle 4 Budgets · zusammen noch … übrig".
  const total = budgetTotal(data);
  const first = budgetSummaryRow({ count: n, left: total.left, over: over.length, warn: warn.length, cls: "an-budget-sum" });
  const tick = period.days_total > 0 ? clamp01((Number(period.days_elapsed) || 0) / period.days_total) : null;
  const risk = [...over, ...warn].slice(0, 2);
  return section({
    title: "Budgets",
    link: { label: "Alle", href: "#/ausgaben/budgets" },
    body: group([first, ...risk.map((b) => budgetRiskRow(b, tick))]),
    foot: risk.length && tick !== null ? "Der Strich zeigt, wo du heute stehen dürftest." : "",
  });
}

/** „Rein und raus" (SW-05, FR4-03): rein and raus of a whole year, on its own page of the same name. */
function yearRow(c) {
  if (c.trend.length < 2) return "";
  return group([row({
    lead: iconTile("chart"),
    title: "Rein und raus",
    meta: `Die letzten 12 ${c.words.many}`,
    href: `#/ausgaben/jahr${qs({ accounts: c.scope })}`,
  })], { cls: "an-year-row" });
}

function trendSection(c) {
  if (c.trend.length < 2) return "";
  const w = c.words;
  const table = tableView(
    [w.one, "Rein", "Raus", "Bilanz"],
    c.trend.map((t) => [`${monthName(t.label_month)}${t.running ? " (läuft noch)" : ""}`, eurWhole(t.income), eurWhole(t.expenses), eurWhole(t.left)]),
    [1, 2, 3],
  );
  return section({
    title: "Verlauf",
    body: html`<div class="card"><figure class="chart-card">
      <figcaption><span class="chart-title">Ausgaben pro ${w.one}</span><span class="chart-sub">${count(c.trend.length)} ${w.many} · tippe einen an</span></figcaption>
      <div class="chart an-chart" data-an-trend></div>
      ${table}
    </figure></div>`,
  });
}

function splitSection(c) {
  const r = c.r;
  const expenses = isCents(r.expenses) ? r.expenses : 0;
  if (expenses <= 0 || !isCents(r.fixed)) return "";
  const variable = isCents(r.variable) ? r.variable : expenses - r.fixed;
  const ratio = clamp01(r.fixed / expenses);
  const percent = pct(Math.round(ratio * 100));
  // The running period counts only what was booked so far: „bisher", so the row never looks like the
  // Verträge hero („Feste Kosten pro Monat"), which is the whole month (W10).
  const so = r.running ? " bisher" : "";
  return section({
    title: "Feste Kosten und flexible Ausgaben",
    body: html`<div class="group an-split">
      <div class="an-split-head">
        <p class="an-sentence">${percent} deiner Ausgaben sind feste Kosten.</p>
        ${meter(ratio, "neutral", null, { hidden: true })}
      </div>
      ${row({ title: `Feste Kosten${so}`, amount: eurWhole(r.fixed), href: "#/vertraege", kind: "setting" })}
      ${row({ title: `Flexible Ausgaben${so}`, amount: eurWhole(variable), kind: "setting" })}
    </div>`,
    foot: r.running
      ? `Feste Kosten sind Zahlungen aus deinen Verträgen – hier, was davon in diesem ${c.words.one} schon abgebucht ist.`
      : "Feste Kosten sind Zahlungen aus deinen Verträgen.",
  });
}

function incomesSection(c) {
  const r = c.r;
  const items = list(r.incomes).filter((i) => i && isCents(i.total) && i.total > 0).sort((a, b) => b.total - a.total).slice(0, 3);
  if (!items.length) return "";
  return section({
    title: "Einnahmen",
    count: eurWhole(isCents(r.income) ? r.income : 0),
    body: group(items.map((i) => row({
      lead: avatar("einnahmen", "income"),
      title: i.name || "Einnahme",
      amount: i.total,
      href: idOk(i.id) ? bookingsLink({ category: Number(i.id), start: r.start, end: r.end, account: c.scope }) : undefined,
    }))),
  });
}

function merchantsSection(c) {
  const r = c.r;
  const items = list(r.merchants).filter((m) => m && isCents(m.total) && m.total > 0).slice(0, 5);
  if (!items.length) return "";
  // „Alle" opens every merchant of the period in a sheet (GET /api/analysis/merchants, W33).
  return html`<section class="section an-merchants">
    <div class="section-head"><h2>Größte Händler</h2><button type="button" class="section-link" data-an-merchants aria-haspopup="dialog" aria-label="Alle Händler">Alle</button></div>
    ${group(items.map((m) => merchantRow(m, r, c.scope)))}
  </section>`;
}

/** One merchant row: name (third-party text, row title only), „{n} Buchungen", the sum; it opens its bookings. */
function merchantRow(m, period, scope) {
  return row({
    lead: avatar(m.group_key, m.icon),
    title: m.name || "Unbekannt",
    meta: plural(Number(m.count) || 0, "Buchung", "Buchungen"),
    amount: eur(m.total),
    href: m.key ? bookingsLink({ merchant: m.key, start: period.start, end: period.end, account: scope }) : undefined,
  });
}

/** „Alle Händler" (large sheet): every merchant with spending in the shown period and scope. */
async function openMerchants(c) {
  const r = c.r;
  const s = sheet("Alle Händler", html`<p class="sheet-sub">${periodLabel(r.start, r.end)}</p><div data-an-merchant-list>${skeleton(5)}</div>`, { detent: "large", className: "an-merchant-sheet" });
  const box = s.element.querySelector("[data-an-merchant-list]");
  let data;
  try {
    data = await api.get(`/api/analysis/merchants${qs({ offset: c.p || "", accounts: c.scope })}`);
  } catch (error) {
    if (!box.isConnected || error?.cancelled) return;
    mount(box, html`<p class="sheet-sub" role="alert">${error instanceof ApiError && error.message ? error.message : "Die Händler konnten nicht geladen werden."}</p>`);
    return;
  }
  if (!box.isConnected) return;
  const period = data?.period && ISO_RE.test(data.period.start || "") && ISO_RE.test(data.period.end || "") ? data.period : r;
  const items = list(data?.items).filter((m) => m && isCents(m.total) && m.total > 0);
  mount(box, items.length
    ? html`${group(items.map((m) => merchantRow(m, period, c.scope)))}<p class="section-foot">${merchantsFoot(items, r)}</p>`
    : html`<p class="sheet-sub">In diesem Zeitraum gab es keine Ausgaben bei Händlern.</p>`);
}

/**
 * Foot of „Alle Händler": the count, and the sum only when it is the period's expenses. The merchant list
 * holds only spending, while the hero and „Nach Kategorien" net refunds; a different sum would contradict them.
 */
export function merchantsFoot(items, r) {
  const n = plural(items.length, "Händler", "Händler");
  const sum = items.reduce((total, m) => total + m.total, 0);
  if (isCents(r?.expenses) && sum === r.expenses) return `${n} · zusammen ${eurWhole(sum)}`;
  const refunds = list(r?.groups).some((g) => g && isCents(g.total) && g.total < 0);
  return refunds ? `${n}. Erstattungen sind hier nicht abgezogen.` : n;
}

function overviewBody(c) {
  // Two columns from 1200 px (§2.7). The Verlauf moves to the wide left column there: its 12 periods
  // need 12 × 44 px, more than the 380 px right column has. On the phone the order stays §5.6.
  const trend = html`${trendSection(c)}${yearRow(c)}`;
  return html`<div class="an-grid">
    <div class="an-main">${reviewRow(c)}${overviewHero(c)}${overviewTiles(c)}${categoriesSection(c)}${c.trendInMain ? trend : ""}</div>
    <div class="an-side">${budgetsSection(c)}${c.trendInMain ? "" : trend}${splitSection(c)}${incomesSection(c)}${merchantsSection(c)}</div>
  </div>`;
}

/**
 * Columns for the Verlauf (§4.13): 6 below 1000 px, 12 above when every slot keeps ≥ 44 px
 * (chart width minus the card padding and the axis band). Measured, not guessed from the window.
 */
function chartLayout(view, { wide = false } = {}) {
  const desk = matches("(min-width: 1000px)");
  const twoColumns = wide && matches("(min-width: 1200px)");
  let width = view.clientWidth || document.documentElement.clientWidth - (desk ? 324 : 32);
  if (desk && !twoColumns) width = Math.min(width, 680);
  const column = twoColumns ? width - 380 - 24 : width;
  return { slots: desk && column - 32 - 48 >= 12 * 44 ? 12 : 6, trendInMain: twoColumns };
}

function trendAria(rows, selected, average, words, what) {
  const sel = rows[selected];
  const parts = [];
  if (sel) parts.push(`${monthName(sel.label_month)} ${sel.running ? "bisher " : ""}${eurWhole(sel.value)}`);
  if (isCents(average)) parts.push(`üblich ${eurWhole(average)}`);
  const complete = rows.filter((t) => !t.running);
  const top = complete.length ? complete.reduce((a, b) => (b.value > a.value ? b : a)) : null;
  const tail = top && top !== sel && (!sel || top.value > sel.value) && top.value > 0 ? ` Am meisten im ${monthName(top.label_month)}: ${eurWhole(top.value)}.` : "";
  return `${what} pro ${words.one}: ${parts.join(", ")}.${tail}`;
}

/** Mean of the complete periods (not the running one); null with fewer than `min`. */
function completeAverage(rows, min = 2) {
  const done = rows.filter((t) => !t.running && isCents(t.value));
  if (done.length < min) return null;
  return Math.round(done.reduce((sum, t) => sum + t.value, 0) / done.length);
}

// ---------------------------------------------------------------------------- Ausgaben: page

async function renderOverview(view, route, app) {
  view.classList.add("wide", "an-page", "an-wide");
  mount(view, skeleton("hero"));
  const MONTH_QUERY = MONTH_RE.test(route.query?.month || "") ? route.query.month : "";
  const state = { p: offsetFrom(route.query?.p), month: MONTH_QUERY, scope: String(route.query?.accounts || "") };
  const ui = { allOpen: false, refocus: null, lastKey: 0 };
  let shown = null;
  let accountList = [];
  let limits = { first: 0 };
  let token = 0;
  const life = lifetime(view);
  let framed = false;
  let layout = chartLayout(view, { wide: true });

  async function fetchAll() {
    accountList = list(await accounts()).filter((a) => a && !a.hidden);
    if (!accountList.length) return { empty: true };
    state.scope = validScope(state.scope, accountList);
    const n = layout.slots;
    const periodRequest = api.get(`/api/analysis/period${qs(state.month ? { month: state.month, accounts: state.scope } : { offset: state.p || "", accounts: state.scope })}`);
    let p = state.p;
    if (state.month) p = offsetFrom((await periodRequest)?.offset);
    const end = p > -n ? 0 : p;
    const soft = (error) => {
      if (error?.cancelled) throw error;
      return null;
    };
    const [report, trend, budgets] = await Promise.all([
      periodRequest,
      api.get(`/api/analysis/trend${qs({ by: "period", months: n, end_offset: end || "", accounts: state.scope })}`).catch(soft),
      api.get(`/api/budgets${qs({ offset: p || "" })}`).catch(soft),
    ]);
    return { report, trend, budgets };
  }

  // A past period gets a past sentence (W47): „Wofür dein Geld im Oktober draufging."
  let shownExplain = "";
  const explainFor = (r) => (offsetFrom(r.offset) < 0 && monthName(r.label_month)
    ? `Wofür dein Geld im ${monthName(r.label_month)} draufging.`
    : `Wofür dein Geld in diesem ${periodWords(r.mode).one} draufgeht.`);
  function syncExplain(r) {
    const next = explainFor(r);
    const sub = view.querySelector(".subtitle");
    if (sub && sub.textContent.trim() === shownExplain && next !== shownExplain) sub.textContent = next;
    shownExplain = next;
  }

  function frame(r) {
    shownExplain = explainFor(r);
    const header = pageHeader({
      title: "Ausgaben",
      subtitle: { key: "ausgaben", explain: shownExplain, context: standText(accountList) },
    });
    mount(view, html`${header}
      <div class="ausgaben-filter" data-an-filter>${filterRow({ start: r.start, end: r.end, p: state.p, first: limits.first, scope: state.scope, accountList, menu: accountList.length > 1 })}</div>
      <p class="sr-only" aria-live="polite" data-an-live></p>
      <div class="an-content" data-an-content></div>`);
    framed = true;
  }

  function showEmpty() {
    framed = false;
    const test = Boolean(app.state?.test_instance);
    // OWN-01: the sample data only where the server allows it (never on the owner's Mac).
    const demo = test && demoAllowed(app.state);
    mount(view, html`${pageHeader({ title: "Ausgaben", subtitle: { key: "ausgaben", explain: "Wofür dein Geld in diesem Monat draufgeht." } })}
      <div class="an-empty">${emptyState({
        icon: "chart",
        title: "Noch keine Ausgaben",
        text: test ? "Sobald Buchungen da sind, siehst du hier, wofür dein Geld draufgeht."
          : "Deine Bank verbindest du einmal am Mac – Kassensturz kann dort nur lesen. Danach siehst du hier, wofür dein Geld draufgeht.",
        action: demo ? { label: "Beispieldaten laden", action: "demo", primary: true } : test ? "" : { label: "Konto verbinden", href: "#/konten/verbinden", primary: true },
      })}</div>`);
  }

  function showFailure(error) {
    framed = false;
    mount(view, html`${pageHeader({ title: "Ausgaben" })}${errorCard("Die Ausgaben konnten nicht geladen werden.", error)}`);
  }

  function paint({ report, trend, budgets }) {
    const r = report && typeof report === "object" ? report : {};
    if (!ISO_RE.test(r.start || "") || !ISO_RE.test(r.end || "")) throw new ApiError("Die Ausgaben konnten nicht gelesen werden.", 0, {});
    state.p = offsetFrom(r.offset);
    state.month = "";
    limits = { first: Math.min(0, Number.isInteger(r.first_offset) ? r.first_offset : state.p) };
    shown = { p: state.p, scope: state.scope };
    app.setQuery({ p: state.p || "", accounts: state.scope });
    const rows = list(trend).filter((t) => t && Number.isInteger(t.offset) && isCents(t.expenses) && MONTH_RE.test(t.label_month || ""))
      .map((t) => ({ ...t, value: t.expenses, income: isCents(t.income) ? t.income : 0, left: bilanzOf(t, Boolean(state.scope)) }));
    const c = {
      r, p: state.p, scope: state.scope, words: periodWords(r.mode), history: (Number(r.history_periods) || 0) >= 2,
      trend: rows, budgets, ui, trendInMain: layout.trendInMain,
    };
    ui.current = c;
    if (!framed) frame(r);
    else {
      syncFilter(view, { start: r.start, end: r.end, p: state.p, first: limits.first, scope: state.scope, accountList });
      syncExplain(r);
    }
    const content = view.querySelector("[data-an-content]");
    mount(content, overviewBody(c));
    content.classList.remove("is-stale");
    drawTrend(content, c);
    fitAmounts(content);
  }

  function drawTrend(content, c) {
    const el = content.querySelector("[data-an-trend]");
    if (!el) return;
    const rows = c.trend;
    const selected = rows.findIndex((t) => t.offset === c.p);
    // Ø = „üblich" for the shown period: the server's average of the ≤ 6 whole periods before it,
    // so phone (6 columns) and desktop (12) show the same number; else the chart's complete periods.
    const serverAverage = c.history && isCents(c.r.avg_expenses) && c.r.avg_expenses > 0;
    const average = serverAverage ? c.r.avg_expenses : completeAverage(rows);
    // On 12 columns the line is the average of only 6 of them: its label says so (W15).
    const span = Math.min(6, Number(c.r.history_periods) || 6);
    const avgLabel = serverAverage && rows.length > span ? `Ø ${span} ${c.words.many}: ${eurWhole(average)}` : `Ø ${eurWhole(average)}`;
    columnChart(el, {
      data: rows.map((t) => ({
        label: t.label_short || monthName(t.label_month, { year: false }).slice(0, 3),
        title: `${c.words.one} ${monthName(t.label_month)} · ${periodLabel(t.start, t.end)}`,
        value: t.value,
        rows: [{ name: "Rein", value: t.income }, { name: "Raus", value: t.expenses }, { name: "Bilanz", value: t.left }],
        running: Boolean(t.running),
      })),
      selected: selected >= 0 ? selected : null,
      average: isCents(average) ? { value: average, label: avgLabel } : null,
      height: 160,
      ariaLabel: trendAria(rows, selected, average, c.words, "Ausgaben"),
      onSelect: (i) => {
        const t = rows[i];
        if (!t || t.offset === state.p) return;
        ui.refocus = performance.now() - ui.lastKey < 800 ? t.offset : null;
        state.p = t.offset;
        load();
      },
    });
    if (ui.refocus !== null) {
      const index = rows.findIndex((t) => t.offset === ui.refocus);
      ui.refocus = null;
      el.querySelector(`.hit[data-i="${index}"]`)?.focus({ preventScroll: true });
    }
  }

  async function load({ first = false } = {}) {
    const my = ++token;
    const content = view.querySelector("[data-an-content]");
    content?.classList.add("is-stale");
    let data;
    try {
      data = await fetchAll();
      if (my !== token || !life.live()) return;
      if (data.empty) return showEmpty();
      paint(data);
    } catch (error) {
      if (my !== token || !life.live()) return;
      content?.classList.remove("is-stale");
      if (error?.cancelled) {
        if (shown) Object.assign(state, shown);
        return;
      }
      if (error instanceof ApiError && error.status === 404 && (state.p !== 0 || state.month)) {
        if (state.month) toast("Für diesen Monat gibt es noch keine Daten.");
        state.p = 0;
        state.month = "";
        return load({ first });
      }
      if (error instanceof ApiError && error.status === 404) return showEmpty();
      if (first || !framed || !shown) return showFailure(error);
      Object.assign(state, shown);
      showError(error);
    }
  }

  on(view, "click", "[data-step]", (_e, button) => {
    if (button.disabled) return;
    const next = state.p + (button.dataset.step === "1" ? 1 : -1);
    if (next > 0 || next < limits.first) return;
    state.p = next;
    load();
  });
  on(view, "click", "[data-scope]", async (_e, button) => {
    const value = await accountMenu(button, state.scope);
    if (value === undefined || !life.live()) return;
    const scope = validScope(value, accountList);
    if (scope === state.scope) return;
    state.scope = scope;
    await load();
    // Say the new scope and its total in the live region (W10): „Nur Gemeinschaftskonto: 1.234 € ausgegeben".
    const live = view.querySelector("[data-an-live]");
    const total = ui.current?.r?.expenses;
    if (live && life.live() && isCents(total)) live.textContent = `${scopeSentence(state.scope, accountList) || "Alle Konten"}: ${eurWhole(total)} ausgegeben`;
  });
  on(view, "click", "[data-an-merchants]", () => {
    if (ui.current) openMerchants(ui.current);
  });
  on(view, "click", "[data-retry]", (_e, button) => busy(button, () => load({ first: true })));
  on(view, "click", "[data-action=demo]", (_e, button) => busy(button, async () => {
    try {
      await api.post("/api/demo/load");
      toast("Beispieldaten geladen.");
      await app.refresh();
    } catch (error) {
      if (!error?.cancelled) showError(error);
    }
  }));
  // Remember „Alle n Kategorien" across period changes. This runs before the document-level toggle
  // in dom.js, so the new state is the opposite of the current attribute.
  on(view, "click", '[aria-controls="an-more"]', (_e, button) => {
    ui.allOpen = button.getAttribute("aria-expanded") !== "true";
  });
  const onKey = () => {
    ui.lastKey = performance.now();
  };
  view.addEventListener("keydown", onKey, true);

  // A wider or narrower window can change the number of columns or where the Verlauf sits.
  let resizeTimer = 0;
  const onResize = () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (!view.isConnected) return life.stop();
      if (!life.live() || !framed) return;
      const next = chartLayout(view, { wide: true });
      if (next.slots === layout.slots && next.trendInMain === layout.trendInMain) return;
      layout = next;
      load();
    }, 250);
  };
  window.addEventListener("resize", onResize);
  life.onStop(() => {
    clearTimeout(resizeTimer);
    view.removeEventListener("keydown", onKey, true);
    window.removeEventListener("resize", onResize);
  });

  await load({ first: true });
  return life.cleanup;
}

// ---------------------------------------------------------------------------- Kategorie (§5.7)

function categoryHero(c) {
  const { data, cat, period, words } = c;
  const verb = c.income ? "Eingenommen" : "Ausgegeben";
  const label = period.running ? `${verb} seit ${dateShortDE(period.start)}` : `${verb} vom ${rangeEnds(period.start, period.end).join(" bis ")}`;
  const typical = isCents(data.typical) ? data.typical : null;
  const total = isCents(data.current_total) ? data.current_total : 0;
  let explain;
  const what = c.income ? "Einnahmen" : "Ausgaben";
  if (c.never) explain = `In den letzten ${count(c.series.length)} ${words.dat} gab es hier keine ${what}.`;
  else if (!isCents(c.average)) explain = `Für einen Vergleich fehlt noch Verlauf – nach dem ersten vollen ${words.one} geht es los.`;
  else if (c.average === 0) explain = `In den ${words.dat} davor gab es hier keine ${what}.`;
  // Running period: the delta compares with „üblich bis heute" (api-contract §3.5 `typical`), so say both
  // numbers – „7 % mehr als üblich" next to only „Üblich: 567 €" for 128 € would read as a contradiction.
  else if (period.running && typical !== null && typical > 0 && eurWhole(typical) !== eurWhole(c.average)) {
    explain = `Bis heute sind ${eurWhole(typical)} üblich, im ganzen ${words.one} ${eurWhole(c.average)}.`;
  } else explain = `Üblich: ${eurWhole(c.average)} pro ${words.one}.`;
  let delta = typical !== null ? compareDelta(total, typical, { higherIsGood: c.income }) : null;
  // Same rule as the Ausgaben hero: the extra only from contract payments (current_fixed vs typical_variable).
  if (!c.income && delta?.dir === "up" && isCents(data.current_fixed) && onlyFixedMore(total - data.current_fixed, data.typical_variable)) delta = FIXED_ONLY;
  return hero({
    label,
    cents: total,
    size: "md",
    delta,
    explain,
    id: `an-cat-${cat.id}`,
  });
}

function categoryBudget(c) {
  const { data, cat, period, words } = c;
  // Budgets count every account: none in a scoped view (W31).
  if (!period.running || c.income || cat.kind === "neutral" || c.scope) return "";
  const b = data.budget;
  if (b && isCents(b.available) && isCents(b.spent)) {
    const state = b.state === "over" ? "over" : b.state === "warn" ? "warn" : "ok";
    const ratio = b.available > 0 ? Math.max(0, b.spent) / b.available : 1;
    const { leftText } = budgetWords(b);
    const tick = period.days_total > 0 ? clamp01((Number(period.days_elapsed) || 0) / period.days_total) : null;
    const stateTag = state === "over" ? tag("critical", "überschritten") : state === "warn" ? tag("warning", "wird knapp") : "";
    return html`<div class="an-cat-budget">
      <div class="group"><a class="item no-lead an-budget" href="#/ausgaben/budgets?edit=${Number(cat.id)}">
        <span class="body"><span class="an-line"><span class="title">Budget: ${leftText}</span>${stateTag}</span>
          ${meter(ratio, state, tick, { dense: true, hidden: true })}
          <span class="meta">${wholeNumber(b.spent)} von ${eurWhole(b.available)} in diesem ${words.one}</span></span>
        ${CHEVRON}</a></div>
      ${tick !== null ? html`<p class="section-foot">Der Strich zeigt, wo du heute stehen dürftest.</p>` : ""}
    </div>`;
  }
  if (cat.parent_id !== null && cat.parent_id !== undefined) return "";
  return html`<div class="an-cat-budget"><a class="btn" href="#/ausgaben/budgets?edit=${Number(cat.id)}">${icon("target")}Budget festlegen</a></div>`;
}

/** The Verlauf's span (SW-05): 6 or 12 Gehaltsmonate, chosen by the owner, else what fits the window. */
export const SPANS = [6, 12];

function categoryTrend(c) {
  // Nothing in any period: an empty chart with „0 €" twice and „Ø 0 €" says nothing (see categoryBody).
  if (c.series.length < 2 || !c.series.some((s) => s.value !== 0)) return "";
  const w = c.words;
  const table = tableView(
    [w.one, c.income ? "Eingenommen" : "Ausgegeben"],
    c.series.map((s) => [`${monthName(s.label_month)}${s.running ? " (läuft noch)" : ""}`, eur(s.value)]),
    [1],
  );
  // „In 12 Gehaltsmonaten: 1.234 €" – the sum of the periods the chart shows (the running one so far).
  const sum = c.series.reduce((total, s) => total + s.value, 0);
  const n = c.series.length;
  return section({
    title: "Verlauf",
    body: html`<div class="card"><figure class="chart-card">
      <figcaption><span class="chart-title">${c.cat.name} pro ${w.one}</span><span class="chart-sub">${count(n)} ${w.many} · tippe einen an</span></figcaption>
      <div class="an-span">${segmented({ fit: true, name: "an-span", label: "Zeitraum des Verlaufs", value: c.span, options: SPANS.map((m) => ({ value: m, label: `${m} ${w.many}` })) })}</div>
      <div class="chart-scroll ${c.span === 12 ? "wide" : ""}" data-chart-scroll><div class="chart an-chart" data-an-cat-trend></div></div>
      <p class="an-span-sum">In ${count(n)} ${w.dat}: ${eurWhole(sum)}</p>
      ${table}
    </figure></div>`,
  });
}

function subcategoriesSection(c) {
  const subs = list(c.data.subcategories).filter((s) => s && idOk(s.id) && isCents(s.total) && s.total !== 0);
  if (subs.length <= 1) return "";
  const total = subs.reduce((sum, s) => sum + Math.max(0, s.total), 0);
  const max = Math.max(1, ...subs.map((s) => s.total));
  const verb = c.income ? "Eingenommen" : "Ausgegeben";
  const rows = subs.map((s) => {
    const refund = s.total < 0 && !c.income;
    return html`<a class="item no-lead an-rank" href="${bookingsLink({ category: Number(s.id), start: c.period.start, end: c.period.end, account: c.scope })}">
      <span class="body">
        <span class="an-line"><span class="title">${s.name}</span><span class="amount ${c.income || refund ? "pos" : ""}">${refund ? eur(-s.total, { sign: true }) : eur(s.total, { sign: c.income })}</span></span>
        ${rankBar(s.total > 0 ? s.total / max : 0)}
      </span>
      ${CHEVRON}
      ${s.total > 0 ? rankTip(shareText(s.total, total), `von ${c.cat.name}`) : ""}
    </a>`;
  });
  const top = subs.reduce((a, b) => (b.total > a.total ? b : a));
  const answer = top.total > 0
    ? `Unterkategorien: am meisten für ${top.name}, ${eurWhole(top.total)}, das sind ${shareText(top.total, total)}.`
    : "Unterkategorien";
  return section({
    title: "Unterkategorien",
    body: html`<div class="group an-ranked" role="group" aria-label="${answer}">${rows}</div>
      ${tableView(["Unterkategorie", verb, "Anteil"], subs.map((s) => [s.name, eur(s.total), shareText(s.total, total)]), [1, 2])}`,
  });
}

function categoryMerchants(c) {
  const items = list(c.data.merchants).filter((m) => m && isCents(m.total) && m.total > 0).slice(0, 5);
  if (!items.length) return "";
  return section({
    title: "Größte Händler",
    body: group(items.map((m) => row({
      title: m.name || "Unbekannt",
      meta: plural(Number(m.count) || 0, "Buchung", "Buchungen"),
      amount: c.income ? m.total : eur(m.total),
      href: m.key ? bookingsLink({ merchant: m.key, start: c.period.start, end: c.period.end, account: c.scope }) : undefined,
    }))),
  });
}

function categoryBookings(c) {
  const items = list(c.data.bookings).filter((tx) => tx && idOk(tx.id) && isCents(tx.amount_cents)).slice(0, 5);
  if (!items.length) return "";
  const all = row({
    title: `Alle Buchungen in ${c.cat.name}`,
    href: bookingsLink({ category: Number(c.cat.id), start: c.period.start, end: c.period.end, account: c.scope }),
    kind: "setting",
    cls: "an-all",
  });
  return section({ title: "Letzte Buchungen", body: html`<div class="group">${items.map((tx) => txRow(tx, { showDate: true }))}${all}</div>` });
}

function categoryBody(c) {
  const empty = !(c.data.current_total) && !list(c.data.bookings).length;
  // Never anything in the whole Verlauf: the hero explain line says so, no extra row.
  const quiet = c.never ? "" : group([row({ title: `In diesem Zeitraum keine ${c.income ? "Einnahmen" : "Ausgaben"} in ${c.cat.name}.`, kind: "plain", cls: "an-quiet" })], { cls: "an-cat-empty" });
  return html`${categoryHero(c)}${categoryBudget(c)}${empty ? quiet : ""}${categoryTrend(c)}
    ${empty ? "" : html`${subcategoriesSection(c)}${categoryMerchants(c)}${categoryBookings(c)}`}`;
}

async function renderCategory(view, route, app) {
  view.classList.add("an-page", "an-cat");
  mount(view, skeleton("hero"));
  const id = Number(route.params?.id);
  const spanOf = (value) => (SPANS.includes(Number(value)) ? Number(value) : null);
  const state = { p: offsetFrom(route.query?.p), scope: String(route.query?.accounts || ""), span: spanOf(route.query?.n) };
  const ui = { refocus: null, lastKey: 0 };
  let shown = null;
  let accountList = [];
  let limits = { first: 0 };
  let token = 0;
  const life = lifetime(view);
  let framed = false;
  const back = () => ({ label: "Ausgaben", href: `#/ausgaben${qs({ p: state.p || "", accounts: state.scope })}` });

  let slots = chartLayout(view).slots;
  /** The number of periods in the Verlauf: the owner's choice (6 or 12, SW-05), else what fits. */
  const span = () => state.span || slots;

  async function fetchAll() {
    const [accountData, groups] = await Promise.all([accounts(), categories().catch(() => [])]);
    accountList = list(accountData).filter((a) => a && !a.hidden);
    if (!accountList.length) return { empty: true };
    state.scope = validScope(state.scope, accountList);
    const n = span();
    const end = state.p > -n ? 0 : state.p;
    const get = (offset, months) => api.get(`/api/analysis/category/${id}${qs({ by: "period", months, offset: offset || "", accounts: state.scope })}`);
    // The Verlauf keeps its window while you tap through it: the window ends at the running period
    // as long as the chosen one is inside, otherwise at the chosen one. At least 7 periods are read,
    // so „üblich" on the running period is always the last 6 whole periods (phone and desktop alike).
    const months = Math.max(n, 7);
    const [data, windowData] = await Promise.all([get(state.p, end === state.p ? months : 1), end === state.p ? null : get(end, months)]);
    return { data, series: list((windowData || data)?.series), groups: list(groups) };
  }

  function frameFor(cat, groups, period) {
    const parent = cat.parent_id !== null && cat.parent_id !== undefined ? groups.find((g) => g && g.id === cat.parent_id) : null;
    const main = parent || groups.find((g) => g && g.id === cat.id) || cat;
    mount(view, html`${pageHeader({ title: cat.name || "Kategorie", subtitle: scopeSentence(state.scope, accountList) || undefined, back: back() })}
      <div class="ausgaben-filter" data-an-filter>${filterRow({ start: period.start, end: period.end, p: state.p, first: limits.first, scope: state.scope, accountList, menu: false })}</div>
      <p class="sr-only" aria-live="polite" data-an-live></p>
      <div class="an-content" data-an-content></div>`);
    const bar = view.querySelector(".titlebar");
    if (bar) {
      // pageHeader has no leading slot yet: the large avatar goes in front of the title (§5.7).
      bar.prepend(node(avatar(main.key || cat.key || "", main.icon || cat.icon || "dots", { size: 56 })));
      bar.classList.add("an-has-lead");
    }
    framed = true;
  }

  /** FR4-11: „Kategorie nicht gefunden" (`missing`) like Konto and Sparziel – the back bar only, the empty state at one height. */
  function showMessage({ title, text, iconName = "chart", missing = false }) {
    framed = false;
    mount(view, html`${pageHeader({ title: "Kategorie", back: back() })}
      <div class="an-empty ${missing ? "not-found" : ""}">${emptyState({ icon: iconName, title, text, action: { label: "Zu den Ausgaben", href: "#/ausgaben" } })}</div>`);
  }

  /** No accounts at all (§6.5): the same empty state as the Ausgaben page, with its one action. */
  function showNoData() {
    framed = false;
    mount(view, html`${pageHeader({ title: "Kategorie", back: back() })}
      <div class="an-empty">${emptyState({
        icon: "chart",
        title: "Noch keine Ausgaben",
        text: "Deine Bank verbindest du einmal am Mac – Kassensturz kann dort nur lesen. Danach siehst du hier, wofür dein Geld draufgeht.",
        action: { label: "Konto verbinden", href: "#/konten/verbinden", primary: true },
      })}</div>`);
  }

  function showFailure(error) {
    framed = false;
    mount(view, html`${pageHeader({ title: "Kategorie", back: back() })}${errorCard("Diese Kategorie konnte nicht geladen werden.", error)}`);
  }

  function paint({ data, series, groups }) {
    const d = data && typeof data === "object" ? data : {};
    const cat = d.category && idOk(d.category.id) ? d.category : null;
    const period = d.period && ISO_RE.test(d.period.start || "") && ISO_RE.test(d.period.end || "") ? d.period : null;
    if (!cat || !period) throw new ApiError("Diese Kategorie konnte nicht gelesen werden.", 0, {});
    state.p = offsetFrom(d.offset);
    limits = { first: Math.min(0, Number.isInteger(d.first_offset) ? d.first_offset : state.p) };
    shown = { p: state.p, scope: state.scope, span: state.span };
    app.setQuery({ p: state.p || "", accounts: state.scope, n: state.span || "" });
    const all = series.filter((s) => s && Number.isInteger(s.offset) && isCents(s.total) && MONTH_RE.test(s.label_month || ""))
      .map((s) => ({ ...s, value: s.total }));
    const rows = all.slice(-span());
    // „Üblich" (hero): the running period → the last 6 whole periods; a past one → the server's
    // average of the ≤ 6 periods before it (api-contract §3.5 `typical`, uncut for past periods).
    let usual = null;
    if (period.running) {
      const done = all.filter((s) => !s.running && s.offset < state.p).slice(-6);
      if (done.length) usual = Math.round(done.reduce((sum, s) => sum + s.value, 0) / done.length);
    } else if (isCents(d.typical)) {
      usual = d.typical;
    }
    const c = {
      data: d, cat, period, words: periodWords(period.mode), income: cat.kind === "income", series: rows, scope: state.scope, p: state.p, span: span(),
      average: usual,
      // The Ø line is the same „üblich" as in the hero explain line (one number per screen).
      chartAverage: isCents(usual) && usual > 0 ? usual : completeAverage(rows),
      never: rows.length >= 2 && !rows.some((s) => s.value !== 0) && !(d.current_total) && !list(d.bookings).length,
    };
    if (!framed) frameFor(cat, groups, period);
    else syncFilter(view, { start: period.start, end: period.end, p: state.p, first: limits.first, scope: state.scope, accountList });
    const content = view.querySelector("[data-an-content]");
    mount(content, categoryBody(c));
    content.classList.remove("is-stale");
    drawCategoryTrend(content, c);
    fitAmounts(content);
  }

  function drawCategoryTrend(content, c) {
    const el = content.querySelector("[data-an-cat-trend]");
    if (!el) return;
    const rows = c.series;
    // 12 periods on the phone: the chart scrolls inside its card (never the page), the newest at the right.
    const scroller = content.querySelector("[data-chart-scroll]");
    if (scroller) requestAnimationFrame(() => (scroller.scrollLeft = scroller.scrollWidth));
    const selected = rows.findIndex((s) => s.offset === c.p);
    columnChart(el, {
      data: rows.map((s) => ({
        label: s.label_short || monthName(s.label_month, { year: false }).slice(0, 3),
        title: `${c.words.one} ${monthName(s.label_month)} · ${periodLabel(s.start, s.end)}`,
        value: s.value,
        running: Boolean(s.running),
      })),
      selected: selected >= 0 ? selected : null,
      average: isCents(c.chartAverage) ? { value: c.chartAverage, label: `Ø ${eurWhole(c.chartAverage)}` } : null,
      height: 160,
      ariaLabel: trendAria(rows, selected, c.chartAverage, c.words, c.cat.name),
      onSelect: (i) => {
        const s = rows[i];
        if (!s || s.offset === state.p) return;
        ui.refocus = performance.now() - ui.lastKey < 800 ? s.offset : null;
        state.p = s.offset;
        load();
      },
    });
    if (ui.refocus !== null) {
      const index = rows.findIndex((s) => s.offset === ui.refocus);
      ui.refocus = null;
      el.querySelector(`.hit[data-i="${index}"]`)?.focus({ preventScroll: true });
    }
  }

  async function load({ first = false } = {}) {
    const my = ++token;
    const content = view.querySelector("[data-an-content]");
    content?.classList.add("is-stale");
    try {
      const result = await fetchAll();
      if (my !== token || !life.live()) return;
      if (result.empty) return showNoData();
      paint(result);
    } catch (error) {
      if (my !== token || !life.live()) return;
      content?.classList.remove("is-stale");
      if (error?.cancelled) {
        if (shown) Object.assign(state, shown);
        return;
      }
      if (error instanceof ApiError && error.status === 404) {
        const known = list(await categories().catch(() => [])).some((g) => g && (g.id === id || list(g.children).some((ch) => ch && ch.id === id)));
        if (my !== token || !life.live()) return;
        if (!known) return showMessage({ title: "Kategorie nicht gefunden", text: "Diese Kategorie gibt es nicht mehr.", iconName: "tag", missing: true });
        if (state.p !== 0) {
          state.p = 0;
          return load({ first });
        }
        return showMessage({ title: "Noch keine Ausgaben", text: "Sobald Buchungen da sind, siehst du hier, wofür dein Geld draufgeht." });
      }
      if (first || !framed || !shown) return showFailure(error);
      Object.assign(state, shown);
      showError(error);
    }
  }

  on(view, "click", "[data-step]", (_e, button) => {
    if (button.disabled) return;
    const next = state.p + (button.dataset.step === "1" ? 1 : -1);
    if (next > 0 || next < limits.first) return;
    state.p = next;
    load();
  });
  on(view, "click", "[data-retry]", (_e, button) => busy(button, () => load({ first: true })));
  on(view, "click", "[data-tx]", (_e, button) => {
    if (idOk(button.dataset.tx)) openTransaction(Number(button.dataset.tx), { onChange: () => life.live() && load() });
  });
  // SW-05: 6 or 12 Gehaltsmonate in the Verlauf.
  on(view, "change", "[data-seg=an-span]", (event) => {
    const next = spanOf(event.detail?.value);
    if (!next || next === span()) return;
    state.span = next;
    load();
  });
  const onKey = () => {
    ui.lastKey = performance.now();
  };
  view.addEventListener("keydown", onKey, true);
  let resizeTimer = 0;
  const onResize = () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (!view.isConnected) return life.stop();
      if (!life.live() || !framed) return;
      const next = chartLayout(view).slots;
      if (next === slots) return;
      slots = next;
      load();
    }, 250);
  };
  window.addEventListener("resize", onResize);
  life.onStop(() => {
    clearTimeout(resizeTimer);
    view.removeEventListener("keydown", onKey, true);
    window.removeEventListener("resize", onResize);
  });

  if (!Number.isInteger(id) || id <= 0) {
    showMessage({ title: "Kategorie nicht gefunden", text: "Diese Kategorie gibt es nicht mehr.", iconName: "tag", missing: true });
    return life.cleanup;
  }
  await load({ first: true });
  return life.cleanup;
}

// ---------------------------------------------------------------------------- entry

export async function render(view, route, app) {
  if (route.params?.id) return renderCategory(view, route, app);
  return renderOverview(view, route, app);
}
