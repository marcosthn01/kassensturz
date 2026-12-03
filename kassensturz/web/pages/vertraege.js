// Verträge `#/vertraege` and Vertrag `#/vertraege/:id` (design-spec §5.10, §7.10–§7.12):
// „Welche Verträge habe ich – und was kosten sie mich?"
//
// List: hero „Feste Kosten pro Monat", the Rücklage and Abos rows, „Jetzt wichtig" (computed here
// from cancel_by, price_increase.date and status, api-contract §3.7), the segmented control
// [Ausgaben | Einnahmen | Beendet] with the sort menu, the list, and „So erkennt Kassensturz Verträge".
// Query: seg=out|in|ended, sort=kategorie|datum|preis, filter=abos (anything else is ignored).
// Detail: the centred block, the price card (`id="preis"`, `?focus=preis` scrolls to it), „Kündigung"
// with the presets as a radio list (§7.11, W14), the letter button, „Demnächst", „Zahlungen", „Details" (saves on
// blur) and „Das ist kein Vertrag". Sheets: Kündigungsschreiben (§5.10.2), Rücklage (§5.10.3),
// Vertrag hinzufügen (§5.10.4).
//
// Security (security-model §3.8, §3.12, §3.21, §3.23): every string goes through html`` (escaped) and
// mount(); no raw(), no storage, network only through lib/api.js. Contract names, booking texts and
// the letter are third-party text: they are shown as data (a row title, the letter preview), never
// inside a sentence of the app. The owner's own address is never asked for or stored: the letter keeps
// „[Straße Hausnummer]" and „[PLZ Ort]". Nothing here moves money: the letter is a text the owner sends
// himself, by mail or by sharing it. The Sonderkündigungsrecht is always worded with „meist".

import { api, ApiError } from "../lib/api.js";
import {
  $, actionSheet, amountInput, avatar, busy, CHEVRON, chips, copyText, dateField, dateTile, disclosure, emptyState, errorCard, GLYPH, group, groupHead, hero,
  hold, html, icon, iconTile, menu, mount, on, pageHeader, row, section, segmented, sheet, showError, skeleton, submitState, switchRow, tag,
  toast,
} from "../lib/dom.js";
import {
  centsToInput, dateShortDE, eur, eurParts, eurSpoken, eurWhole, INTERVALS, isoDate, MONTHS, parseEuro, parseISO, relDay, relativeDays,
  todayISO, weekdayShort,
} from "../lib/format.js";
import { accounts as loadAccounts, categories as loadCategories, invalidateCaches, openTransaction, pickAccount, pickCategory } from "../lib/shared.js";

export const css = true;
export const shell = 2;

const ISO = /^\d{4}-\d{2}-\d{2}$/;
const ID = /^\d{1,9}$/;
const SEGS = ["out", "in", "ended"];
const SORTS = ["kategorie", "datum", "preis"];
const SORT_LABELS = { kategorie: "Kategorie", datum: "Nächste Zahlung", preis: "Preis" };
const MAX_CENTS = 10_000_000_000; // 100 Mio. €, the server's limit
const MAILTO_MAX = 1800; // api-contract §3.7: longer letters have no mailto
// The server's rule for provider_email (kassensturz/api/app.py EMAIL), anchored.
const EMAIL = /^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(\.[A-Za-z0-9-]{1,63})*\.[A-Za-z]{2,24}$/;
const SUBTITLE_EXPLAIN = "Alles, was regelmäßig abgebucht wird – automatisch erkannt.";
const BACK = { label: "Verträge", href: "#/vertraege" };
const NOW_DAYS = 30; // „Jetzt wichtig": Kündigungsfrist within 30 days
const PRICE_DAYS = 60; // „Jetzt wichtig": price increase at most 60 days ago

const PRESETS = [
  { value: "monthly", label: "Monatlich kündbar" },
  // Since March 2022 (§ 309 Nr. 9 BGB): after the minimum term, cancellable every month with 1 month notice (W02).
  { value: "minterm", label: "Mindestlaufzeit, danach monatlich" },
  { value: "term30", label: "1 Monat zum Laufzeitende" },
  { value: "term90", label: "3 Monate zum Laufzeitende" },
  { value: "custom", label: "Eigene …" },
];

let seq = 0;

// ---------------------------------------------------------------------------- small helpers

const list = (value) => (Array.isArray(value) ? value : []);
const isCents = (value) => typeof value === "number" && Number.isFinite(value);
const cents = (value) => (isCents(value) ? Math.round(value) : 0);
const validISO = (value) => typeof value === "string" && ISO.test(value) && isoDate(parseISO(value)) === value;
const text = (value, fallback = "") => (typeof value === "string" && value.trim() ? value.trim() : fallback);
const reducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
/** Keep „12. Dez." and „in 11 Tagen" on one line. */
const nb = (value) => String(value ?? "").replace(/ /g, "\u00a0");

/** Whole days from today to an ISO date (negative = past); null for anything else. */
function daysUntil(iso) {
  if (!validISO(iso)) return null;
  const today = parseISO(todayISO());
  return Math.round((parseISO(iso) - today) / 86400000);
}

/** „November", or „November 2027" when it is not this year. */
function monthName(iso) {
  if (!validISO(iso)) return "";
  const d = parseISO(iso);
  return `${MONTHS[d.getMonth()]}${d.getFullYear() === new Date().getFullYear() ? "" : ` ${d.getFullYear()}`}`;
}

/** Only well-formed contracts reach the page (fail closed on anything odd). */
function clean(c) {
  if (!c || typeof c !== "object" || !ID.test(String(c.id))) return null;
  return {
    ...c,
    id: Number(c.id),
    name: text(c.name, "Ohne Namen"),
    direction: c.direction === "in" ? "in" : "out",
    amount_cents: cents(c.amount_cents),
    monthly: Math.abs(cents(c.monthly)),
    yearly: Math.abs(cents(c.yearly)),
    user_state: ["confirmed", "ignored", "cancelled"].includes(c.user_state) ? c.user_state : "",
    status: ["active", "overdue", "ended"].includes(c.status) ? c.status : "active",
    interval_label: text(c.interval_label, "regelmäßig"),
    category: text(c.category, "Ohne Kategorie"),
    group: text(c.group, text(c.category, "Ohne Kategorie")),
    group_key: text(c.group_key, "ohne"),
    next_date: validISO(c.next_date) ? c.next_date : null,
    last_date: validISO(c.last_date) ? c.last_date : null,
    cancel_by: validISO(c.cancel_by) ? c.cancel_by : null,
    price_increase: c.price_increase && isCents(c.price_increase.old) && isCents(c.price_increase.new) && validISO(c.price_increase.date)
      ? c.price_increase : null,
    // A price change announced by e-mail (api-contract §2.9, B15): sender domain and subject are third-party text.
    price_notice: c.price_notice && typeof c.price_notice === "object" && validISO(String(c.price_notice.date || "").slice(0, 10))
      ? { date: String(c.price_notice.date).slice(0, 10), sender_domain: text(c.price_notice.sender_domain), subject: text(c.price_notice.subject_text) } : null,
  };
}

const isIgnored = (c) => c.user_state === "ignored";
const isCancelled = (c) => c.user_state === "cancelled";
const isInactive = (c) => c.status === "ended" || isIgnored(c) || isCancelled(c);
const isSaving = (c) => c.category_kind === "neutral";
const segOf = (c) => (isInactive(c) ? "ended" : c.direction === "in" ? "in" : "out");

/**
 * The price per payment. After a price increase the detected amount can still be the old one (the
 * median of the bookings, see the report): the newer price from `price_increase` wins then.
 */
function perPayment(c) {
  const amount = Math.abs(c.amount_cents);
  const pi = c.price_increase;
  return pi && pi.new > amount && (daysUntil(pi.date) ?? 1) <= 0 ? pi.new : amount;
}

/** The price increase when it happened at most 60 days ago (and the contract still runs). */
function recentIncrease(c) {
  if (c.direction !== "out" || isInactive(c) || !c.price_increase) return null;
  const days = daysUntil(c.price_increase.date);
  return days !== null && days <= 0 && days >= -PRICE_DAYS ? c.price_increase : null;
}

/** A price change announced by e-mail at most 60 days ago (W29), for a contract that still runs. */
function recentNotice(c) {
  if (c.direction !== "out" || isInactive(c) || !c.price_notice) return null;
  const days = daysUntil(c.price_notice.date);
  return days !== null && days <= 0 && days >= -PRICE_DAYS ? c.price_notice : null;
}

/** The Kündigungsfrist ends within 30 days. */
function deadlineSoon(c) {
  if (c.direction !== "out" || isInactive(c) || !c.cancel_by) return false;
  const days = daysUntil(c.cancel_by);
  return days !== null && days >= 0 && days <= NOW_DAYS;
}

const isOverdue = (c) => c.status === "overdue" && !isIgnored(c) && !isCancelled(c);

const DAY_MONTH = new Intl.DateTimeFormat("de-DE", { day: "numeric", month: "short" });

/**
 * A coming date in a list row: relative within 7 days, else „4. Jan."; the year only when the date
 * is more than 300 days away (a next payment within a year is never ambiguous, and rows are narrow).
 */
function comingDate(iso) {
  const days = daysUntil(iso);
  if (days === null) return "";
  if (days >= 0 && days <= 7) return relDay(iso);
  return days > 0 && days <= 300 ? DAY_MONTH.format(parseISO(iso)) : dateShortDE(iso);
}

/** „nächste am 4. Jan.", „nächste morgen", „nächste in 3 Tagen". */
function nextText(iso) {
  if (!validISO(iso)) return "";
  const days = daysUntil(iso);
  if (days < 0) return `erwartet am ${nb(dateShortDE(iso))}`;
  const when = nb(comingDate(iso));
  return /^\d/.test(when) ? `nächste am ${when}` : `nächste ${when}`;
}

function amountText(c) {
  return `${c.variable ? "≈ " : ""}${c.direction === "in" ? "+" : ""}${eur(perPayment(c))}`;
}

/** The state tag of a list row (§5.10 point 6), or "". */
function rowTag(c) {
  if (isCancelled(c)) return tag("neutral", c.direction === "in" || isSaving(c) ? "beendet" : "gekündigt", "close-circle");
  if (isIgnored(c)) return tag("neutral", "kein Vertrag", "eye-off");
  if (c.status === "ended") return tag("neutral", "beendet", "close-circle");
  if (deadlineSoon(c)) return tag("warning", "Frist läuft ab", "clock");
  if (recentIncrease(c)) return tag("warning", "teurer", GLYPH.priceUp);
  if (isOverdue(c)) return tag("neutral", "nicht abgebucht", "pause");
  return "";
}

/** Mark a contract as cancelled (or back), with „Rückgängig". */
async function setState(c, state, { after, quiet = false } = {}) {
  try {
    await api.patch(`/api/contracts/${c.id}`, { user_state: state });
  } catch (error) {
    if (!error?.cancelled) showError(error);
    return false;
  }
  invalidateCaches();
  const income = c.direction === "in" || isSaving(c);
  const messages = {
    cancelled: income ? "Als beendet markiert." : "Als gekündigt markiert.",
    ignored: "Zählt nicht mehr als Vertrag.",
    "": "Zurückgesetzt.",
  };
  if (!quiet) {
    const previous = c.user_state;
    toast(messages[state] || "Gespeichert.", {
      action: state !== previous ? {
        label: "Rückgängig",
        onClick: async () => {
          try {
            await api.patch(`/api/contracts/${c.id}`, { user_state: previous });
            invalidateCaches();
            await after?.();
          } catch (error) {
            if (!error?.cancelled) showError(error);
          }
        },
      } : null,
    });
  }
  await after?.();
  return true;
}

// ---------------------------------------------------------------------------- list page

function readListState(query = {}) {
  return {
    seg: SEGS.includes(query.seg) ? query.seg : "out",
    sort: SORTS.includes(query.sort) ? query.sort : "kategorie",
    filter: query.filter === "abos" ? "abos" : "",
  };
}

/**
 * One list row (§5.10 point 6): title = name (+ shared glyph), meta = the next payment or a state tag,
 * end = the amount per payment over its rhythm (every row the same, so the columns line up).
 */
function contractRow(c, { dateLead = false } = {}) {
  const t = rowTag(c);
  const dated = dateLead && c.next_date && !isInactive(c);
  // The words first („nächste am 4. Jan. · Gemeinsam"), the state tag after them without a separator, so
  // „Frist läuft ab" never hides the next payment and no „·" dangles (W19). A date tile already shows the
  // date: its row says only „morgen", „in 3 Tagen" (W17).
  let words;
  if (dated) {
    const days = daysUntil(c.next_date);
    words = days !== null && days >= 0 && days <= 7 ? relDay(c.next_date) : "";
  } else if (isInactive(c)) words = c.last_date ? `zuletzt am ${nb(dateShortDE(c.last_date))}` : "";
  else words = nextText(c.next_date) || "";
  // The joint account in words, never a symbol alone (design-spec §1.3 rule 2): „nächste am 4. Jan. · Gemeinsam".
  const text = [words, c.account_shared ? "Gemeinsam" : ""].filter(Boolean).join(" · ");
  const meta = text && t ? html`${text} ${t}` : text || t;
  return row({
    lead: dated ? dateTile(c.next_date) : avatar(c.group_key, c.icon),
    title: c.name,
    meta,
    amount: amountText(c),
    amountTone: isInactive(c) ? "muted" : c.direction === "in" ? "pos" : "",
    endMeta: c.interval_label,
    href: `#/vertraege/${c.id}`,
  });
}

function quiet(line) {
  return group([row({ title: line, kind: "plain", cls: "vt-quiet" })]);
}

/** The list for the chosen segment, sort and filter. */
function listMarkup(items, state) {
  let shown = items.filter((c) => segOf(c) === state.seg || (state.seg === "ended" && isIgnored(c)));
  if (state.filter === "abos") shown = shown.filter((c) => c.group_key === "freizeit");
  if (!shown.length) {
    if (state.filter === "abos") return quiet("Hier gibt es keine Abos.");
    if (state.seg === "in") return quiet("Keine regelmäßigen Einnahmen erkannt.");
    if (state.seg === "ended") return quiet("Hier landen Verträge, die du gekündigt hast oder die nicht mehr abgebucht werden.");
    return quiet("Keine laufenden Verträge.");
  }

  if (state.seg === "ended") {
    const ended = shown.filter((c) => !isIgnored(c)).sort((a, b) => String(b.last_date || "").localeCompare(String(a.last_date || "")));
    const ignored = shown.filter(isIgnored).sort((a, b) => a.name.localeCompare(b.name, "de"));
    const rows = ended.map((c) => contractRow(c));
    if (ignored.length) {
      rows.push(disclosure({ title: `Kein Vertrag (${ignored.length})`, body: ignored.map((c) => contractRow(c)), id: "vt-ignored" }));
    }
    return html`${group(rows, { cls: "vt-list-group" })}
      ${ignored.length ? html`<p class="section-foot">„Kein Vertrag“ zählt nicht bei den festen Kosten. Die Zahlungen bleiben in Buchungen.</p>` : ""}`;
  }

  if (state.sort === "datum") {
    const dated = shown.filter((c) => c.next_date).sort((a, b) => a.next_date.localeCompare(b.next_date) || b.monthly - a.monthly);
    const rest = shown.filter((c) => !c.next_date);
    return group([...dated.map((c) => contractRow(c, { dateLead: true })), ...rest.map((c) => contractRow(c))], { cls: "vt-list-group" });
  }
  if (state.sort === "preis") {
    return group(shown.slice().sort((a, b) => b.monthly - a.monthly || a.name.localeCompare(b.name, "de")).map((c) => contractRow(c)), { cls: "vt-list-group" });
  }

  // „Kategorie": one group per main category, largest first; savings last (they are no costs).
  const groups = new Map();
  for (const c of shown) {
    const key = c.group_key;
    if (!groups.has(key)) groups.set(key, { key, name: c.group, items: [], sum: 0, saving: isSaving(c) });
    const g = groups.get(key);
    g.items.push(c);
    g.sum += c.monthly;
  }
  const ordered = [...groups.values()].sort((a, b) => Number(a.saving) - Number(b.saving) || b.sum - a.sum);
  return html`${ordered.map((g) => html`
    ${groupHead(g.name, { end: `${eurWhole(g.sum)} pro Monat`, cls: "vt-group-head" })}
    ${group(g.items.sort((a, b) => b.monthly - a.monthly || a.name.localeCompare(b.name, "de")).map((c) => contractRow(c)), {
      cls: "vt-list-group",
      footer: g.saving ? "Sparraten zählen nicht zu den festen Kosten." : null,
    })}`)}`;
}

/** A contract's name as a row title (the joint account is named in the row meta, never as a bare glyph). */
const rowTitle = (c) => c.name;

/** „Jetzt wichtig" (§5.10 point 4): at most 3 rows, one per contract, the most urgent case first. */
function urgentRows(items) {
  const found = [];
  for (const c of items) {
    if (c.direction !== "out" || isSaving(c)) continue;
    if (deadlineSoon(c)) found.push({ c, rank: 0, order: daysUntil(c.cancel_by) });
    else if (recentIncrease(c)) found.push({ c, rank: 1, order: -daysUntil(c.price_increase.date) });
    else if (recentNotice(c)) found.push({ c, rank: 1, order: -daysUntil(c.price_notice.date) });
    else if (isOverdue(c) && c.next_date) found.push({ c, rank: 2, order: daysUntil(c.next_date) });
  }
  found.sort((a, b) => a.rank - b.rank || a.order - b.order);
  return found.slice(0, 3).map(({ c, rank }) => {
    if (rank === 0) {
      return row({
        lead: iconTile("clock", { tone: "warning" }), title: rowTitle(c),
        meta: `Spätestens kündigen bis ${nb(dateShortDE(c.cancel_by))} · ${nb(relativeDays(c.cancel_by))}`, href: `#/vertraege/${c.id}`,
      });
    }
    if (rank === 1) {
      return row({
        lead: iconTile(GLYPH.priceUp, { tone: "warning" }), title: rowTitle(c),
        meta: c.price_increase && recentIncrease(c)
          ? `${eur(cents(c.price_increase.per_month) || cents(c.price_increase.diff))} teurer im Monat · Sonderkündigung meist möglich`
          : `Preisänderung angekündigt am ${nb(dateShortDE(c.price_notice.date))} · Sonderkündigung meist möglich`,
        href: `#/vertraege/${c.id}?focus=preis`,
      });
    }
    return row({
      lead: iconTile("pause"), title: rowTitle(c),
      meta: `Nicht abgebucht, erwartet am ${nb(dateShortDE(c.next_date))} – gekündigt?`, href: `#/vertraege/${c.id}`,
    });
  });
}

function sortButton(sort) {
  return html`<button type="button" class="menu-btn vt-sort" data-action="vt-sort" aria-haspopup="menu" aria-expanded="false" aria-label="Sortieren: ${SORT_LABELS[sort]}">
    ${icon("sort", { cls: "vt-sort-glyph" })}<span>${SORT_LABELS[sort]}</span>${icon("chevron-down")}</button>`;
}

async function renderList(view, route, app) {
  view.classList.add("vt-page", "vt-list");
  mount(view, skeleton("hero"));
  let data;
  try {
    data = await api.get("/api/contracts");
  } catch (error) {
    if (error?.cancelled) return null;
    mount(view, html`${pageHeader({ title: "Verträge", subtitle: SUBTITLE_EXPLAIN })}${errorCard("Die Verträge konnten nicht geladen werden.", error)}`);
    const off = on(view, "click", "[data-retry]", () => app.refresh());
    return off;
  }
  data = data && typeof data === "object" ? data : {};
  const items = list(data.items).map(clean).filter(Boolean);
  const offs = [];
  // One sheet per tap: the sheets load data first, a second tap meanwhile does nothing.
  let opening = false;
  const once = (fn) => async () => {
    if (opening) return;
    opening = true;
    try {
      await fn();
    } finally {
      opening = false;
    }
  };
  const add = once(() => addContract(app));
  const header = (context) => pageHeader({
    title: "Verträge",
    subtitle: context ? { key: "vertraege", explain: SUBTITLE_EXPLAIN, context } : SUBTITLE_EXPLAIN,
    actions: [{ icon: "plus", label: "Vertrag hinzufügen", action: "vt-add" }],
  });

  // ------------------------------------------------------------------ nothing detected yet (§5.10 Empty, §6.5)
  if (!items.length) {
    mount(view, html`${header("")}
      <div class="vt-empty">${emptyState({
        icon: "doc",
        title: "Noch keine Verträge",
        text: "Sobald eine Zahlung zweimal im gleichen Abstand kommt, erkennt Kassensturz sie hier – meist gleich nach dem ersten Kontoabruf.",
        action: { label: "Vertrag selbst anlegen", action: "vt-add", primary: true },
      })}</div>`);
    offs.push(on(view, "click", "[data-action=vt-add]", add));
    return () => offs.forEach((off) => off());
  }

  const state = readListState(route.query);
  const counts = { out: 0, in: 0, ended: 0 };
  items.forEach((c) => (counts[segOf(c)] += 1));
  const running = counts.out;
  const context = running ? `${running} ${running === 1 ? "Vertrag" : "Verträge und Abos"}` : "";
  const reserve = data.reserve && typeof data.reserve === "object" ? data.reserve : { monthly: 0, items: [] };
  const reserveItems = list(reserve.items).filter((r) => r && ID.test(String(r.id)));
  const reserveMonthly = Math.max(0, cents(reserve.monthly));
  const abosYearly = Math.max(0, cents(data.subscriptions_yearly));

  const extras = [];
  if (reserveMonthly > 0 && reserveItems.length) {
    extras.push(row({
      lead: iconTile("piggy"),
      title: "Rücklage für Jahresverträge",
      meta: `${eurWhole(reserveMonthly)} im Monat für ${reserveItems.length} ${reserveItems.length === 1 ? "Vertrag" : "Verträge"}`,
      action: "vt-reserve",
      // Both rows under the hero lead somewhere, so both carry the chevron (SW-14).
      chevron: true,
    }));
  }
  if (abosYearly > 0) {
    extras.push(row({ lead: iconTile("repeat"), title: "Abos", amount: `${eurWhole(abosYearly)} im Jahr`, href: "#/vertraege?filter=abos", data: { "vt-abos": true } }));
  }
  const urgent = urgentRows(items);
  const segOptions = [
    { value: "out", label: html`Ausgaben <span class="vt-count">${counts.out}</span>` },
    { value: "in", label: html`Einnahmen <span class="vt-count">${counts.in}</span>` },
    { value: "ended", label: html`Beendet <span class="vt-count">${counts.ended}</span>` },
  ];

  mount(view, html`
    ${header(context)}
    ${hero({
      label: "Feste Kosten pro Monat",
      cents: Math.max(0, cents(data.monthly_out)),
      size: "md",
      explain: `${eurWhole(Math.max(0, cents(data.yearly_out)))} im Jahr. Kassensturz erkennt sie automatisch aus deinen Buchungen.`,
      id: "vt-hero",
    })}
    ${extras.length ? html`<div class="vt-extras">${group(extras)}</div>` : ""}
    ${urgent.length ? section({ title: "Jetzt wichtig", body: group(urgent, { cls: "vt-now" }), cls: "vt-now-section" }) : ""}
    <div class="vt-controls" id="vt-liste" data-vt-controls>
      ${segmented({ fit: true, name: "vt-seg", label: "Welche Verträge", value: state.seg, options: segOptions, panel: "vt-results" })}
      <div class="vt-tools" data-vt-tools></div>
    </div>
    <div class="vt-results" id="vt-results" role="tabpanel" aria-label="Verträge" data-vt-list></div>
    <div class="vt-how">${group([disclosure({
      title: "So erkennt Kassensturz Verträge",
      body: html`<p class="vt-how-text">Kommt eine Zahlung mindestens zweimal im gleichen Abstand vom gleichen Empfänger, gilt sie als Vertrag. Fehlt einer? Leg ihn mit + selbst an.</p>`,
      id: "vt-how",
    })])}</div>`);

  const results = $("[data-vt-list]", view);

  const syncQuery = () => app.setQuery({
    seg: state.seg === "out" ? "" : state.seg,
    sort: state.sort === "kategorie" ? "" : state.sort,
    filter: state.filter,
  });
  /** The filter chip (left) and the sort menu (right) above the list. */
  const paintTools = () => {
    const tools = $("[data-vt-tools]", view);
    if (!tools) return;
    const filterChip = state.filter === "abos"
      ? chips([{ label: "Nur Abos", value: "abos", removable: true }], { name: "vt-filter", label: "Aktiver Filter" })
      : html`<span></span>`;
    mount(tools, html`${filterChip}${state.seg === "ended" ? "" : sortButton(state.sort)}`);
    tools.hidden = state.filter !== "abos" && state.seg === "ended";
  };
  const paintList = () => mount(results, listMarkup(items, state));
  paintTools();
  paintList();

  offs.push(
    on(view, "click", "[data-action=vt-add]", add),
    on(view, "change", "[data-seg=vt-seg]", (event) => {
      const value = event.detail?.value;
      if (!SEGS.includes(value)) return;
      state.seg = value;
      syncQuery();
      paintTools();
      paintList();
    }),
    on(view, "click", "[data-action=vt-sort]", async (_event, button) => {
      const picked = await menu(button, SORTS.map((value) => ({ value, label: SORT_LABELS[value], checked: value === state.sort })), { label: "Sortieren" });
      if (!SORTS.includes(picked) || picked === state.sort || !view.isConnected) return;
      state.sort = picked;
      syncQuery();
      paintTools();
      paintList();
      $("[data-action=vt-sort]", view)?.focus({ preventScroll: true });
    }),
    on(view, "click", "[data-chips=vt-filter] [data-remove]", () => {
      state.filter = "";
      syncQuery();
      paintTools();
      paintList();
      $("[data-seg=vt-seg] [aria-selected=true]", view)?.focus({ preventScroll: true });
    }),
    // „Abos" stays on this page: filter the list and bring it into view instead of a new render at the top.
    on(view, "click", "[data-vt-abos]", (event) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.button > 0) return;
      event.preventDefault();
      state.filter = "abos";
      state.seg = "out";
      syncQuery();
      mount($("[data-vt-controls]", view), html`${segmented({ fit: true, name: "vt-seg", label: "Welche Verträge", value: "out", options: segOptions, panel: "vt-results" })}<div class="vt-tools" data-vt-tools></div>`);
      paintTools();
      paintList();
      $("[data-vt-controls]", view)?.scrollIntoView({ block: "start", behavior: reducedMotion() ? "auto" : "smooth" });
    }),
    on(view, "click", "[data-action=vt-reserve]", once(() => openReserve({ reserveMonthly, reserveItems }))),
  );

  return () => offs.forEach((off) => off());
}

// ---------------------------------------------------------------------------- Rücklage sheet (§5.10.3)

/** The reserve switch's label: word for word the same in Einstellungen › Berechnung (pages/mehr.js, D17). */
const RESERVE_SWITCH = "Rücklage von „Noch frei“ abziehen";

async function openReserve({ reserveMonthly, reserveItems }) {
  let settings;
  let overview = null;
  try {
    // ST-05: what has built up so far comes with the forecast (api-contract §2.6 `reserve_held`).
    [settings, overview] = await Promise.all([
      api.get("/api/settings"),
      api.get("/api/overview").catch((error) => {
        if (error?.cancelled) throw error;
        return null;
      }),
    ]);
  } catch (error) {
    if (!error?.cancelled) showError(error);
    return;
  }
  const heldValue = overview?.forecast?.reserve_held;
  const held = typeof heldValue === "number" && Number.isFinite(heldValue) ? Math.max(0, heldValue) : null;
  const period = settings?.period_mode === "salary" ? "Gehaltsmonat" : "Monat";
  const amount = eurWhole(reserveMonthly);
  // The rows with cents and one unit phrase, „18,36 € im Monat" (D05); the header above stays in whole euros.
  const rows = reserveItems.map((r) => row({
    lead: avatar(text(r.group_key, "ohne"), r.icon),
    title: text(r.name, "Ohne Namen"),
    meta: `${eurWhole(Math.abs(cents(r.amount)))}${validISO(r.next_date) ? ` im ${monthName(r.next_date)}` : ""} · ${text(r.interval_label, "regelmäßig")}`,
    // „18,36 €" over „im Monat", like the rhythm under a contract row's amount: the name keeps its width
    amount: eur(Math.abs(cents(r.monthly_share))),
    endMeta: "im Monat",
    href: `#/vertraege/${Number(r.id)}`,
    cls: "vt-reserve-row",
  }));
  const s = sheet("Rücklage für Jahresverträge", html`<div class="vt-reserve">
      <p class="sheet-amount vt-reserve-amount">${amount} im Monat</p>
      ${held !== null ? html`<p class="vt-reserve-held">Zurzeit angespart: ${eurWhole(held)}</p>` : ""}
      <p class="vt-reserve-text">Diese Verträge kommen nicht jeden Monat. Leg dafür jeden Monat ${amount} zurück, dann trifft dich keine Jahresrechnung unvorbereitet.</p>
      ${group(rows, { cls: "vt-reserve-list" })}
      <div class="group vt-reserve-switch">${switchRow({
        name: "reserve_in_free",
        // One label for this switch everywhere (D17), here and in Einstellungen › Berechnung.
        label: RESERVE_SWITCH,
        // ST-05: the reserve builds up per contract until its payment and is free again in that month.
        help: held !== null
          ? "Kassensturz hält für jeden Jahresvertrag zurück, was sich seit der letzten Zahlung angesammelt hat. Im Monat der Zahlung wird es frei."
          : `Dann zieht Kassensturz jeden ${period} ${amount} von „Noch frei“ ab.`,
        checked: settings?.reserve_in_free === true,
      })}</div>
      <p class="section-foot">Auch vierteljährliche und halbjährliche Zahlungen.</p>
    </div>`, { detent: "auto", className: "vt-sheet" });
  const input = $("input[name=reserve_in_free]", s.element);
  input?.addEventListener("change", async () => {
    const wanted = input.checked;
    const release = hold(input);
    try {
      await api.patch("/api/settings", { reserve_in_free: wanted });
      toast(wanted ? "Wird ab jetzt von „Noch frei“ abgezogen." : "Wird nicht mehr von „Noch frei“ abgezogen.");
    } catch (error) {
      input.checked = !wanted;
      if (!error?.cancelled) showError(error);
    } finally {
      release();
    }
  });
}

// ---------------------------------------------------------------------------- new contract (§5.10.4)

/**
 * „Rhythmus" as a menu row like every other (D22): the native select stays (its picker, its value), but it
 * shows the 13 px chevron-down of the menu rows instead of the system triangle.
 */
function rhythmRow(id) {
  return html`<div class="form-row vt-rhythm"><label for="vt-int-${id}">Rhythmus</label>
    <span class="vt-select-wrap"><select id="vt-int-${id}" name="interval" class="vt-select">${INTERVALS.map(([value, label]) => html`<option value="${value}" ${value === "monthly" ? "selected" : ""}>${label}</option>`)}</select>${icon("chevron-down", { size: 13, stroke: 2.4, cls: "vt-select-chev" })}</span></div>`;
}

const RHYTHM_MONTHS = { monthly: 1, bimonthly: 2, quarterly: 3, fourmonthly: 4, halfyearly: 6, yearly: 12 };

/** The booking date plus one rhythm (the server's default for `next_date`, api-contract §3.7). */
function nextAfter(iso, interval) {
  if (!validISO(iso)) return todayISO();
  const date = parseISO(iso);
  if (interval === "weekly" || interval === "biweekly") {
    date.setDate(date.getDate() + (interval === "weekly" ? 7 : 14));
    return isoDate(date);
  }
  const months = RHYTHM_MONTHS[interval] || 1;
  const day = date.getDate();
  const target = new Date(date.getFullYear(), date.getMonth() + months, 1);
  target.setDate(Math.min(day, new Date(target.getFullYear(), target.getMonth() + 1, 0).getDate()));
  return isoDate(target);
}

/**
 * „Als Vertrag merken" from the booking sheet (api-contract §3.7 `from_transaction`): Kassensturz takes
 * the amount, the account and the category from the booking; here only the name, the rhythm and the
 * next date can change. onSaved(id) runs after the contract exists (the booking sheet shows it then).
 */
function addContractFromBooking(booking, onSaved) {
  const id = ++seq;
  let dateTouched = false;
  const s = sheet("Vertrag hinzufügen", html`<form class="vt-add" data-vt-add novalidate>
      <div class="sheet-hero vt-from">
        ${avatar(booking.group_key, booking.icon, { size: 56 })}
        <p class="sheet-amount">${eur(Number(booking.amount) || 0, { sign: true })}</p>
        <p class="meta">${[booking.category, booking.account].filter(Boolean).join(" · ")}</p>
      </div>
      <div class="form-group">
        <div class="form-row"><label for="vt-name-${id}">Name</label><input id="vt-name-${id}" name="name" maxlength="80" value="${String(booking.name || "").slice(0, 80)}" autocomplete="off" enterkeyhint="next"></div>
        ${rhythmRow(id)}
        ${dateField({ id: `vt-date-${id}`, name: "next_date", label: "Nächste Zahlung", value: nextAfter(booking.date, "monthly"), required: true })}
      </div>
      <p class="section-foot">Betrag, Konto und Kategorie kommen aus der Buchung. Spätere Buchungen desselben Händlers mit ähnlichem Betrag zählen dann zu diesem Vertrag.</p>
    </form>`, {
    detent: "auto",
    className: "vt-sheet",
    lead: { label: "Abbrechen" },
    trail: { label: "Hinzufügen", strong: true, action: () => save() },
  });
  const root = $("[data-vt-add]", s.element);
  const name = $("input[name=name]", root);
  const date = $("input[name=next_date]", root);
  const interval = $("select[name=interval]", root);
  const saveButton = $("[data-sheet-trail]", s.element);
  let saving = false;
  const valid = () => Boolean(name.value.trim() && validISO(date.value));
  const refresh = () => {
    submitState(saveButton, { busy: saving, ready: valid() });
  };
  root.addEventListener("submit", (event) => event.preventDefault());
  root.addEventListener("input", refresh);
  date.addEventListener("change", () => {
    dateTouched = true;
    refresh();
  });
  interval.addEventListener("change", () => {
    if (!dateTouched) {
      date.value = nextAfter(booking.date, interval.value);
      date.dispatchEvent(new Event("input", { bubbles: true }));
    }
    s.markDirty();
    refresh();
  });

  async function save() {
    if (saving) return;
    if (!valid()) {
      (name.value.trim() ? date : name).focus(); // the first field that is not right (W12)
      return;
    }
    saving = true;
    refresh();
    const body = {
      from_transaction: Number(booking.id),
      name: name.value.replace(/\s+/g, " ").trim().slice(0, 80),
      interval: INTERVALS.some(([key]) => key === interval.value) ? interval.value : "monthly",
      next_date: date.value,
    };
    try {
      await busy(saveButton, async () => {
        const result = await api.post("/api/contracts", body);
        invalidateCaches();
        s.markClean();
        s.close();
        toast("Vertrag hinzugefügt.");
        await onSaved?.(ID.test(String(result?.id)) ? Number(result.id) : null);
      });
    } catch (error) {
      if (!error?.cancelled) showError(error);
    } finally {
      saving = false;
      if (s.element.isConnected) refresh();
    }
  }
  refresh();
  return s.done;
}

/**
 * „Vertrag hinzufügen" (§5.10.4). Also used by the booking sheet (lib/shared.js „Als Vertrag merken"):
 * addContract(null, {fromTransaction: {id, name, amount, account, category, group_key, icon, date}, onSaved}).
 */
export async function addContract(app, { fromTransaction = null, onSaved = null } = {}) {
  if (fromTransaction && ID.test(String(fromTransaction.id))) return addContractFromBooking(fromTransaction, onSaved);
  const id = ++seq;
  let groups = [];
  let accountList = [];
  try {
    [groups, accountList] = await Promise.all([loadCategories(), loadAccounts()]);
  } catch (error) {
    if (error?.cancelled) return;
    // The pickers load again on their own; the sheet works without these lists.
  }
  const findCategory = (categoryId) => {
    for (const g of list(groups)) {
      const child = list(g.children).find((c) => String(c.id) === String(categoryId));
      if (child) return { name: child.name, key: g.key, icon: g.icon, kind: g.kind };
    }
    return null;
  };
  const form = { direction: "out", categoryId: null, accountId: null };
  const categoryValue = () => {
    const category = form.categoryId ? findCategory(form.categoryId) : null;
    return category ? html`${avatar(category.key, category.icon, { size: 29 })}<span>${category.name}</span>${CHEVRON}` : html`<span>Optional</span>${CHEVRON}`;
  };
  const accountValue = () => {
    const account = list(accountList).find((a) => a.id === form.accountId);
    return html`<span>${account ? account.name : "Optional"}</span>${CHEVRON}`;
  };

  const s = sheet("Vertrag hinzufügen", html`<form class="vt-add" data-vt-add novalidate>
      ${segmented({ name: `vt-dir-${id}`, label: "Art des Vertrags", value: "out", options: [{ value: "out", label: "Ausgabe" }, { value: "in", label: "Einnahme" }] })}
      <div class="vt-amount-in">${amountInput("amount", null, { label: "Betrag pro Zahlung" })}</div>
      <p class="field-error vt-amount-error" id="vt-amount-error-${id}" data-vt-amount-error hidden>${icon("exclamation-circle", { size: 13 })}<span>Bitte einen Betrag eingeben, z. B. 12,99.</span></p>
      <div class="form-group">
        <div class="form-row"><label for="vt-name-${id}">Name</label><input id="vt-name-${id}" name="name" maxlength="80" placeholder="z. B. Fitnessstudio" autocomplete="off" enterkeyhint="next"></div>
        ${rhythmRow(id)}
        ${dateField({ id: `vt-date-${id}`, name: "next_date", label: "Nächste Zahlung", value: todayISO(), required: true })}
        <button type="button" class="form-row as-button" data-vt-pick="category"><span class="label">Kategorie</span><span class="form-value" data-vt-category>${categoryValue()}</span></button>
        <button type="button" class="form-row as-button" data-vt-pick="account"><span class="label">Konto</span><span class="form-value" data-vt-account>${accountValue()}</span></button>
      </div>
      <p class="section-foot">Für Verträge, die Kassensturz nicht selbst erkennt, z. B. weil du sie bar bezahlst.</p>
    </form>`, {
    detent: "large",
    className: "vt-sheet",
    lead: { label: "Abbrechen" },
    trail: { label: "Hinzufügen", strong: true, action: () => save() },
  });

  const root = $("[data-vt-add]", s.element);
  const amount = $("input[name=amount]", root);
  const name = $("input[name=name]", root);
  const date = $("input[name=next_date]", root);
  const interval = $("select[name=interval]", root);
  const errorLine = $("[data-vt-amount-error]", root);
  const saveButton = $("[data-sheet-trail]", s.element);
  amount.setAttribute("aria-describedby", `vt-amount-error-${id}`);
  let saving = false;

  const amountCents = () => {
    const value = parseEuro(amount.value);
    return value && Math.abs(value) <= MAX_CENTS ? Math.abs(value) : null;
  };
  const valid = () => Boolean(amountCents() && name.value.trim() && validISO(date.value));
  const refresh = () => {
    submitState(saveButton, { busy: saving, ready: valid() });
  };
  const showAmountError = (show) => {
    errorLine.hidden = !show;
    if (show) amount.setAttribute("aria-invalid", "true");
    else amount.removeAttribute("aria-invalid");
  };

  root.addEventListener("submit", (event) => event.preventDefault());
  root.addEventListener("input", () => {
    if (!errorLine.hidden && amountCents()) showAmountError(false);
    refresh();
  });
  refresh(); // D06: dimmed from the start until amount, name and date are there
  date.addEventListener("change", refresh);
  amount.addEventListener("blur", () => showAmountError(Boolean(amount.value.trim()) && !amountCents()));
  root.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || !(event.target instanceof HTMLInputElement)) return;
    event.preventDefault();
    if (valid()) save();
    else if (event.target === amount) showAmountError(!amountCents());
  });

  $(`[data-seg="vt-dir-${id}"]`, root).addEventListener("change", (event) => {
    form.direction = event.detail?.value === "in" ? "in" : "out";
    const category = form.categoryId ? findCategory(form.categoryId) : null;
    if (category && category.kind !== "neutral" && category.kind !== (form.direction === "in" ? "income" : "expense")) {
      form.categoryId = null;
      mount($("[data-vt-category]", root), categoryValue());
    }
    s.markDirty();
  });

  on(root, "click", "[data-vt-pick]", async (_event, button) => {
    const kind = button.dataset.vtPick;
    if (kind === "category") {
      const picked = await pickCategory({ current: form.categoryId, kind: form.direction === "in" ? "income" : "expense" });
      if (!picked) return;
      form.categoryId = picked;
      if (!groups.length) groups = await loadCategories().catch(() => []);
      mount($("[data-vt-category]", root), categoryValue());
    } else {
      const picked = await pickAccount({ title: "Konto wählen", current: form.accountId });
      if (!picked) return;
      form.accountId = picked;
      if (!accountList.length) accountList = await loadAccounts().catch(() => []);
      mount($("[data-vt-account]", root), accountValue());
    }
    s.markDirty();
    refresh();
    button.focus({ preventScroll: true });
  });

  async function save() {
    if (saving) return;
    if (!valid()) {
      // The first field that is not right gets the focus (W12).
      showAmountError(!amountCents());
      (!amountCents() ? amount : !name.value.trim() ? name : date).focus();
      return;
    }
    saving = true;
    refresh();
    const body = {
      name: name.value.replace(/\s+/g, " ").trim().slice(0, 80),
      amount: centsToInput(amountCents()),
      interval: INTERVALS.some(([key]) => key === interval.value) ? interval.value : "monthly",
      next_date: date.value,
      direction: form.direction,
    };
    if (form.categoryId) body.category_id = Number(form.categoryId);
    if (form.accountId) body.account_id = Number(form.accountId);
    try {
      await busy(saveButton, async () => {
        const result = await api.post("/api/contracts", body);
        invalidateCaches();
        s.markClean();
        s.close();
        toast("Vertrag hinzugefügt.");
        if (ID.test(String(result?.id))) app.navigate(`#/vertraege/${Number(result.id)}`);
        else app.refresh();
      });
    } catch (error) {
      if (!error?.cancelled) showError(error);
    } finally {
      saving = false;
      if (s.element.isConnected) refresh();
    }
  }
}

// ---------------------------------------------------------------------------- detail page (§5.10.1)

function presetOf(c) {
  if (c.notice_kind === "monthly") return "monthly";
  if (c.notice_kind === "min_term") return "minterm";
  if (c.notice_kind === "term_end") return Number(c.cancel_notice_days) === 90 ? "term90" : "term30";
  if (c.notice_kind === "custom") return "custom";
  return "";
}

/** Can this contract be cancelled with a letter? (Outgoing costs that still run; no savings.) */
const letterable = (c) => c.direction === "out" && !isSaving(c) && !isInactive(c);

function topBlock(c, back) {
  const pay = perPayment(c);
  const [euros, rest] = eurParts(pay);
  const monthly = c.interval === "monthly";
  const per = monthly ? "im Monat" : c.interval === "yearly" ? "im Jahr" : c.interval_label;
  const tags = [];
  if (isCancelled(c)) tags.push(tag("neutral", c.direction === "in" || isSaving(c) ? "beendet" : "gekündigt", "close-circle"));
  else if (isIgnored(c)) tags.push(tag("neutral", "kein Vertrag", "eye-off"));
  else if (c.status === "ended") tags.push(tag("neutral", "beendet", "close-circle"));
  else if (isOverdue(c)) tags.push(tag("neutral", "nicht abgebucht", "pause"));
  if (c.is_salary === true) tags.push(tag("neutral", "Gehalt", "income"));
  if (c.account_shared) tags.push(tag("shared", "Gemeinsam"));
  let when = "";
  if (!isInactive(c) && c.next_date) {
    const rel = relDay(c.next_date);
    when = daysUntil(c.next_date) < 0 ? `Erwartet am ${dateShortDE(c.next_date)}` : `Nächste Zahlung ${rel}`;
  }
  // When the owner marked it (api-contract §2.9 `cancelled_at`): the day of the mark, not a claim about the letter.
  else if (isCancelled(c) && validISO(c.cancelled_at)) when = `Als ${c.direction === "in" || isSaving(c) ? "beendet" : "gekündigt"} markiert am ${dateShortDE(c.cancelled_at)}`;
  else if (c.last_date) when = `Zuletzt am ${dateShortDE(c.last_date)}`;
  // The account name keeps to one line and ends in „…" (QA-17): a long bank name never turns the meta into a
  // block of five lines. Details › Konto shows it whole.
  const account = text(c.account_name);
  const meta = when || account
    ? html`${when ? html`<span class="vt-meta-when">${when}</span>` : ""}${when && account ? " · " : ""}${account ? html`<span class="vt-meta-acct">${account}</span>` : ""}`
    : "";
  // A <p> may not carry an aria-label (axe aria-prohibited-attr, W11): the spoken amount sits in a
  // visually hidden span and the visible digits are hidden from VoiceOver, as in hero() in dom.js.
  const spoken = `${c.variable ? "etwa " : ""}${c.direction === "in" ? "plus " : ""}${eurSpoken(pay)} ${per}`;
  return html`<div class="vt-top" data-vt-top>
    <span class="vt-avatar" data-vt-avatar>${avatar(c.group_key, c.icon, { size: 56 })}</span>
    ${pageHeader({ title: c.name, back, inline: true })}
    <p class="hero-value vt-amount ${c.direction === "in" ? "is-in" : ""} ${isInactive(c) ? "is-off" : ""}"><span class="sr-only">${spoken}</span><span aria-hidden="true">${c.variable ? "≈ " : ""}${c.direction === "in" ? "+" : ""}${euros}<span class="cents">${rest}</span></span></p>
    <p class="vt-per" aria-hidden="true">${per}</p>
    ${!monthly && c.monthly ? html`<p class="vt-per2">≈ ${eur(c.monthly)} im Monat</p>` : ""}
    ${c.variable ? html`<p class="vt-per2">Der Betrag schwankt, das ist der übliche.</p>` : ""}
    ${isSaving(c) && c.direction === "out" ? html`<p class="vt-per2">Sparrate: zählt nicht zu den festen Kosten.</p>` : ""}
    ${meta ? html`<p class="vt-meta">${meta}</p>` : ""}
    ${tags.length ? html`<div class="tag-row">${tags}</div>` : ""}
  </div>`;
}

/**
 * The price card (#preis, Hinweis „Preisänderung angekündigt" → ?focus=preis): the announcement by e-mail
 * (W29: date, sender domain, and the subject only under its label as third-party text) and the increase
 * itself, with the plain button „Wegen der Preiserhöhung kündigen" (the same letter sheet, reason=price).
 */
function priceCard(c) {
  const pi = c.direction === "out" ? c.price_increase : null;
  const pn = c.direction === "out" ? c.price_notice : null;
  if (!pi && !pn) return "";
  const recent = recentIncrease(c);
  const announced = recentNotice(c);
  const sentence = announced
    ? "Bis die neuen Preise gelten, darfst du meist kündigen (Sonderkündigungsrecht)."
    : recent
      ? "Nach einer Preiserhöhung darfst du meist kündigen (Sonderkündigungsrecht)."
      : "Ein Sonderkündigungsrecht gilt meist nur kurz nach einer Preiserhöhung. Die Frist steht in den Unterlagen des Anbieters.";
  return html`<div class="card vt-price" id="preis" tabindex="-1">
    ${pn ? html`<p class="vt-price-title">${icon("mail", { size: 17 })}<span>Preisänderung angekündigt am ${nb(dateShortDE(pn.date))}${pn.sender_domain ? ` · ${pn.sender_domain}` : ""}</span></p>
      ${pn.subject ? html`<p class="vt-sender-label">Betreff (Text des Absenders)</p><p class="vt-sender-text">${pn.subject}</p>` : ""}` : ""}
    ${pi ? html`<p class="vt-price-title ${pn ? "vt-price-next" : ""}">${icon(GLYPH.priceUp, { size: 17 })}<span>${eur(Math.abs(cents(pi.diff)) || Math.abs(pi.new - pi.old))} teurer seit ${monthName(pi.date)}</span></p>
      <p class="vt-price-text">Vorher ${eur(Math.abs(cents(pi.old)))}: ${eurWhole(Math.abs(cents(pi.per_year)))} mehr im Jahr.</p>` : ""}
    <p class="vt-price-text">${sentence}</p>
    ${letterable(c) && (recent || announced) ? html`<button type="button" class="btn plain vt-price-btn" data-action="vt-letter-price">Wegen der Preiserhöhung kündigen</button>` : ""}
  </div>`;
}

/** The computed line and the footer of „Kündigung" (§5.10.1 point 4). */
function noticeTexts(c, preset) {
  const saved = presetOf(c);
  let computed = null;
  if (saved && saved === preset) {
    if (c.notice_kind === "monthly") computed = { title: `Kündigen: ${text(c.cancel_text, "jederzeit, mit 1 Monat Frist")}` };
    else if (c.notice_kind === "min_term") {
      // Until the minimum term: the last day to cancel for its end; afterwards every month (W02).
      const days = c.cancel_by ? daysUntil(c.cancel_by) : null;
      computed = c.cancel_by
        ? { title: `Kündigen bis ${nb(dateShortDE(c.cancel_by))}`, meta: days !== null && days >= 0 && days <= 60 ? relativeDays(c.cancel_by) : "", soon: days !== null && days >= 0 && days <= NOW_DAYS }
        : { title: "Kündigen: jederzeit, mit 1 Monat Frist" };
    } else if (c.cancel_by) {
      const days = daysUntil(c.cancel_by);
      computed = { title: `Spätestens kündigen bis ${nb(dateShortDE(c.cancel_by))}`, meta: days !== null && days >= 0 && days <= 60 ? relativeDays(c.cancel_by) : "", soon: days !== null && days >= 0 && days <= NOW_DAYS };
    } else if (c.notice_kind === "custom" && Number(c.cancel_notice_days) > 0) {
      computed = { title: `Kündigungsfrist: ${Number(c.cancel_notice_days)} Tage` };
    }
  }
  let foot = "Wähle, wie der Vertrag gekündigt werden kann. Kassensturz erinnert dich 30 Tage vor der Frist.";
  if (preset === "term30" || preset === "term90") {
    foot = saved === preset
      ? "Läuft die Laufzeit ab, ohne dass du kündigst, verlängert sich der Vertrag meist um 12 Monate."
      : "Trag ein, bis wann der Vertrag läuft. Das steht in deinen Vertragsunterlagen.";
  } else if (preset === "custom") {
    foot = saved === "custom" && c.cancel_by
      ? "Kassensturz erinnert dich 30 Tage vor der Frist."
      : "Trag die Frist in Tagen ein. Mit dem Ende der Laufzeit rechnet Kassensturz aus, bis wann du kündigen musst.";
  } else if (preset === "monthly") {
    foot = "";
  } else if (preset === "minterm") {
    foot = "Seit März 2022 gilt das für die meisten neuen Verträge (Fitness, Handy, Streaming), nicht für Versicherungen.";
  }
  return { computed, foot };
}

const TERM_PRESETS = ["minterm", "term30", "term90", "custom"];
const termLabel = (preset) => (preset === "minterm" ? "Mindestlaufzeit bis" : "Laufzeit bis");

/** „Kündigung" (§5.10.1 point 4, W14): the question, the presets as an iOS radio list, the computed line. */
function noticeSection(c, uid) {
  const preset = presetOf(c);
  const term = validISO(c.effective_term_end) ? c.effective_term_end : validISO(c.term_end) ? c.term_end : "";
  const { computed, foot } = noticeTexts(c, preset);
  const question = "Was steht in deinem Vertrag?";
  const radio = (p) => html`<label class="item setting no-lead vt-radio"><span class="body"><span class="title">${p.label}</span></span>
    <input type="radio" class="sr-only" name="vt-preset-${uid}" value="${p.value}" ${p.value === preset ? "checked" : ""}>${icon("check", { size: 20, stroke: 2.4, cls: "vt-check-mark" })}</label>`;
  const fields = TERM_PRESETS.includes(preset) || Boolean(computed);
  return html`<section class="section vt-notice" id="kuendigung" data-vt-notice>
    <div class="section-head"><h2>Kündigung</h2></div>
    ${groupHead(question, { cls: "vt-question", id: `vt-question-${uid}` })}
    <div class="group vt-presets" role="radiogroup" aria-labelledby="vt-question-${uid}">${PRESETS.map(radio)}</div>
    <div class="form-group vt-notice-fields" data-vt-fields ${fields ? "" : "hidden"}>
      <div class="form-row date-row" data-vt-term-row ${TERM_PRESETS.includes(preset) ? "" : "hidden"}>
        <label for="vt-term-${uid}" data-vt-term-label>${termLabel(preset)}</label>
        <span class="date-field"><span class="date-text" aria-hidden="true">${term ? dateShortDE(term) : "Datum wählen"}</span><input type="date" class="date-native" id="vt-term-${uid}" name="term_end" value="${term}"></span></div>
      <div class="form-row" data-vt-days-row ${preset === "custom" ? "" : "hidden"}>
        <label for="vt-days-${uid}">Frist in Tagen</label><input type="number" id="vt-days-${uid}" name="cancel_notice_days" inputmode="numeric" min="1" max="730" step="1" placeholder="z. B. 30" value="${preset === "custom" && Number(c.cancel_notice_days) > 0 ? Number(c.cancel_notice_days) : ""}" enterkeyhint="done"></div>
      <div class="item no-lead vt-computed" data-vt-computed ${computed ? "" : "hidden"}>${computedMarkup(computed)}</div>
    </div>
    <p class="field-error" data-vt-notice-error hidden>${icon("exclamation-circle", { size: 13 })}<span data-vt-notice-error-text></span></p>
    <p class="section-foot" data-vt-notice-foot ${foot ? "" : "hidden"}>${foot}</p>
  </section>`;
}

function computedMarkup(computed) {
  if (!computed) return "";
  const meta = computed.soon ? tag("warning", nb(computed.meta), "clock") : computed.meta;
  return html`<span class="body"><span class="title">${computed.title}</span>${meta ? html`<span class="meta">${meta}</span>` : ""}</span>`;
}

/** One „Kündigungsschreiben" button per page, always the tinted secondary style (W14). */
function buttonsMarkup(c) {
  const income = c.direction === "in" || isSaving(c);
  if (isIgnored(c)) return "";
  if (isCancelled(c)) {
    return html`<div class="vt-buttons"><button type="button" class="btn plain" data-action="vt-uncancel">${income ? "Doch nicht beendet" : "Doch nicht gekündigt"}</button></div>`;
  }
  if (c.status === "ended") return "";
  return html`<div class="vt-buttons">
    ${letterable(c) ? html`<button type="button" class="btn block" data-action="vt-letter">Kündigungsschreiben</button>` : ""}
    <button type="button" class="btn plain" data-action="vt-mark">${income ? "Als beendet markieren" : "Als gekündigt markieren"}</button>
  </div>`;
}

function upcomingSection(c) {
  // A cancelled contract only runs until its end (when it is known); afterwards nothing is due.
  const end = isCancelled(c) ? (validISO(c.effective_term_end) ? c.effective_term_end : validISO(c.term_end) ? c.term_end : "") : null;
  const dates = list(c.upcoming).filter((d) => validISO(d) && daysUntil(d) >= 0 && (end === null || (end && d <= end))).slice(0, 3);
  if (!dates.length || isIgnored(c) || c.status === "ended") return "";
  const signed = c.direction === "in" ? perPayment(c) : -perPayment(c);
  const account = text(c.account_name);
  return section({
    title: "Demnächst",
    // D12: the title is the date („Mo. 14. Dez."), the meta how far away it is and from which account
    // („in 12 Tagen · DKB Girokonto"), like the day heads of Buchungen.
    body: group(dates.map((d) => row({
      lead: dateTile(d),
      // the year only for a date more than 300 days away, as in the list rows (comingDate)
      title: `${weekdayShort(d)} ${nb(daysUntil(d) <= 300 ? DAY_MONTH.format(parseISO(d)) : dateShortDE(d))}`,
      meta: html`<span class="nowrap">${relativeDays(d)}</span>${account ? html` · <span class="vt-acct">${account}</span>` : ""}`,
      amount: signed,
    }))),
    cls: "vt-upcoming",
  });
}

function paymentsSection(c) {
  const bookings = list(c.bookings).filter((b) => b && ID.test(String(b.id)) && validISO(b.booking_date) && isCents(b.amount_cents));
  // The first booking at a new, higher price gets „teurer" – only for a payment: a salary raise (or the
  // partial first month before the full salary) is no price increase, so income shows no tag.
  const raised = new Set();
  for (const change of c.direction !== "in" ? list(c.price_history) : []) {
    if (!change || !validISO(change.date) || !isCents(change.old) || !isCents(change.new) || Math.abs(change.new) <= Math.abs(change.old)) continue;
    const first = bookings.filter((b) => b.booking_date >= change.date).sort((a, b) => a.booking_date.localeCompare(b.booking_date))[0];
    if (first) raised.add(first.id);
  }
  const rows = bookings.slice(0, 6).map((b) => row({
    title: dateShortDE(b.booking_date),
    titleGlyph: raised.has(b.id) ? tag("warning", "teurer", GLYPH.priceUp) : null,
    amount: b.amount_cents,
    action: "vt-tx",
    data: { tx: b.id },
    cls: "vt-pay",
  }));
  if (!rows.length) {
    return section({
      title: "Zahlungen",
      body: quiet(c.manual ? "Selbst angelegt: Kassensturz rechnet mit den Zahlungen, auch ohne Buchung." : "Noch keine Buchung zugeordnet."),
      cls: "vt-payments",
    });
  }
  rows.push(row({ title: "Alle in Buchungen", href: `#/buchungen?contract=${c.id}`, cls: "vt-all" }));
  return section({ title: "Zahlungen", body: group(rows), cls: "vt-payments" });
}

function categoryValue(c) {
  return html`<span>${c.category}</span>${CHEVRON}`;
}

/** „monatlich" for an interval key (INTERVALS of lib/format.js), "" for anything else. */
const intervalLabel = (key) => INTERVALS.find(([value]) => value === key)?.[1] || "";

/**
 * Rhythmus and Betrag of a detected contract can be corrected (SW-04): the payload then carries the detected
 * values `interval_auto` / `amount_auto`; without them (an older server, a contract made by hand) the rows
 * stay plain text.
 */
const intervalEditable = (c) => Boolean(intervalLabel(c.interval_auto));
const amountEditable = (c) => isCents(c.amount_auto) && c.amount_auto !== 0;

/** Days per payment of each rhythm of the menu (FR4-17). */
const INTERVAL_DAYS = { weekly: 7, biweekly: 14, monthly: 30, bimonthly: 61, quarterly: 91, fourmonthly: 122, halfyearly: 182, yearly: 365 };

/**
 * FR4-17: a rhythm the owner chose that does not fit the last 3 payments (median gap more than 35 % away from the
 * rhythm's days) gets one line under the row. Fewer than 3 payments, or the detected rhythm: nothing.
 */
export function rhythmMismatch(c) {
  const key = intervalLabel(c?.user_interval) ? c.user_interval : null;
  if (!key) return "";
  const dates = list(c.bookings).map((b) => b?.booking_date).filter((d) => validISO(d)).sort().reverse().slice(0, 3);
  if (dates.length < 3) return "";
  const gaps = [Date.parse(dates[0]) - Date.parse(dates[1]), Date.parse(dates[1]) - Date.parse(dates[2])].map((ms) => ms / 86_400_000).sort((a, b) => a - b);
  const median = (gaps[0] + gaps[1]) / 2;
  const expected = INTERVAL_DAYS[key];
  if (!(median > 0) || Math.abs(median - expected) <= 0.35 * expected) return "";
  return `Deine letzten Zahlungen kamen etwa alle ${Math.round(median)} Tage – „Noch frei“ rechnet jetzt ${intervalLabel(key)}.`;
}

function detailRhythmRow(c) {
  if (!intervalEditable(c)) return html`<div class="form-row"><span class="label">Rhythmus</span><span class="form-value">${c.interval_label}</span></div>`;
  const mismatch = rhythmMismatch(c);
  return html`<button type="button" class="form-row as-button vt-menu-row" data-action="vt-interval" aria-haspopup="menu" aria-expanded="false">
    <span class="label">Rhythmus</span><span class="form-value"><span>${c.interval_label}</span>${icon("chevron-down", { size: 13, stroke: 2.4, cls: "vt-menu-chev" })}</span></button>
    ${mismatch ? html`<div class="form-row vt-rhythm-note" data-vt-rhythm-note><span class="meta wrap">${mismatch}</span></div>` : ""}`;
}

function detailAmountRow(c) {
  if (!amountEditable(c)) return "";
  return html`<button type="button" class="form-row as-button" data-action="vt-amount"><span class="label">Betrag</span>
    <span class="form-value"><span>${eur(Math.abs(c.amount_cents))}</span>${CHEVRON}</span></button>`;
}

function detailsSection(c, uid) {
  return section({
    title: "Details",
    cls: "vt-details",
    body: html`<div class="form-group" data-vt-details>
      <div class="form-row"><label for="vt-dname-${uid}">Name</label><input id="vt-dname-${uid}" name="user_name" maxlength="80" value="${c.name}" autocomplete="off" enterkeyhint="done"></div>
      <button type="button" class="form-row as-button" data-action="vt-category"><span class="label">Kategorie</span><span class="form-value" data-vt-category>${categoryValue(c)}</span></button>
      <div class="form-row"><span class="label">Konto</span><span class="form-value">${text(c.account_name, "Kein bestimmtes Konto")}</span></div>
      ${detailRhythmRow(c)}
      ${detailAmountRow(c)}
      ${c.direction === "out" && !isSaving(c) ? html`
        <div class="form-row"><label for="vt-demail-${uid}">Anbieter-E‑Mail</label><input type="email" id="vt-demail-${uid}" name="provider_email" inputmode="email" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false" maxlength="254" placeholder="Optional" value="${text(c.provider_email)}" enterkeyhint="done" aria-describedby="vt-demail-error-${uid}"></div>
        <div class="form-row vt-stack"><label for="vt-daddr-${uid}">Anbieter-Adresse</label><textarea id="vt-daddr-${uid}" name="provider_address" rows="${rowsFor(c.provider_address)}" maxlength="300" placeholder="Optional, für das Kündigungsschreiben">${text(c.provider_address)}</textarea></div>` : ""}
      <div class="form-row vt-stack"><label for="vt-dnote-${uid}">Notiz</label><textarea id="vt-dnote-${uid}" name="note" rows="${rowsFor(c.note, 2)}" maxlength="500" placeholder="Optional">${typeof c.note === "string" ? c.note : ""}</textarea></div>
    </div>
    <p class="field-error" id="vt-demail-error-${uid}" data-vt-email-error hidden>${icon("exclamation-circle", { size: 13 })}<span>Bitte eine gültige E‑Mail-Adresse eingeben, z. B. kuendigung@anbieter.de.</span></p>`,
  });
}

const MAX_CONTRACT_CENTS = 100_000_000; // 1 Mio. €, the server's limit for a corrected amount (SW-04)

/**
 * „Betrag" of a detected contract (SW-04): the amount per payment Kassensturz counts with. „Automatisch
 * erkannt (12,99 €)" goes back to the detected amount (only offered while a corrected one is set).
 * onSaved() runs after a successful PATCH /api/contracts/{id} {user_amount_cents}.
 */
function openAmountSheet(c, { onSaved }) {
  const uid = ++seq;
  const auto = Math.abs(cents(c.amount_auto));
  const corrected = isCents(c.user_amount_cents) && c.user_amount_cents !== 0;
  const s = sheet("Betrag", html`<form class="vt-amount-form" data-vt-amount-form novalidate>
      <div class="vt-amount-in vt-amount-unit">${amountInput("amount", Math.abs(c.amount_cents), { label: "Betrag pro Zahlung", placeholder: "0,00" })}<span class="vt-unit" aria-hidden="true">€</span></div>
      <p class="field-error vt-amount-error" id="vt-amount-err-${uid}" data-err hidden>${icon("exclamation-circle", { size: 13 })}<span>Bitte einen Betrag über 0 € eingeben, z. B. 12,99.</span></p>
      <p class="section-foot vt-amount-foot">Mit diesem Betrag pro Zahlung rechnet Kassensturz ab jetzt: in den festen Kosten, der Prognose und der Rücklage. An deinen Buchungen ändert sich nichts.</p>
      ${corrected ? html`<div class="vt-reset"><button type="button" class="btn plain" data-vt-amount-auto>Automatisch erkannt (${eur(auto)})</button></div>` : ""}
    </form>`, {
    detent: "auto",
    className: "vt-sheet vt-amount-sheet",
    lead: { label: "Abbrechen" },
    trail: { label: "Sichern", strong: true, action: () => save() },
  });
  const form = $("[data-vt-amount-form]", s.element);
  const input = $("input[name=amount]", form);
  const errLine = $("[data-err]", form);
  const saveButton = $("[data-sheet-trail]", s.element);
  input.setAttribute("aria-describedby", `vt-amount-err-${uid}`);
  let saving = false;
  // The field as wide as its text (Safari has no field-sizing), so the amount and its „€" stay centred.
  const fit = () => {
    input.style.width = `${Math.max(2, (input.value || input.placeholder || "").length) + 0.5}ch`;
  };
  fit();
  const value = () => {
    const parsed = parseEuro(input.value);
    return parsed !== null && parsed > 0 && parsed <= MAX_CONTRACT_CENTS ? parsed : null;
  };
  const send = async (body, button) => {
    if (saving) return;
    saving = true;
    try {
      await busy(button, () => api.patch(`/api/contracts/${c.id}`, body));
    } catch (error) {
      saving = false;
      if (!error?.cancelled) showError(error);
      return;
    }
    invalidateCaches();
    s.markClean();
    s.close("saved");
    toast(body.user_amount_cents === null ? "Es gilt wieder der erkannte Betrag." : "Gespeichert.");
    onSaved?.();
  };
  async function save() {
    const cents = value();
    if (cents === null) {
      errLine.hidden = false;
      input.setAttribute("aria-invalid", "true");
      input.focus();
      return;
    }
    if (cents === Math.abs(c.amount_cents)) {
      s.markClean();
      s.close();
      return;
    }
    await send({ user_amount_cents: cents }, saveButton);
  }
  form.addEventListener("submit", (event) => event.preventDefault());
  input.addEventListener("input", () => {
    if (value() !== null) {
      errLine.hidden = true;
      input.removeAttribute("aria-invalid");
    }
    fit();
    s.markDirty();
  });
  input.addEventListener("blur", () => {
    const parsed = parseEuro(input.value);
    if (parsed !== null && parsed > 0) input.value = (parsed / 100).toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    fit();
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      save();
    }
  });
  on(form, "click", "[data-vt-amount-auto]", (_event, button) => send({ user_amount_cents: null }, button));
  return s;
}

function dangerMarkup(c) {
  if (c.manual) return html`<div class="vt-danger">${group([row({ title: "Vertrag löschen", kind: "danger", action: "vt-delete", cls: "center" })])}</div>`;
  if (isIgnored(c)) return html`<div class="vt-danger">${group([row({ title: "Doch ein Vertrag", kind: "plain", action: "vt-unignore", cls: "vt-undo" })])}</div>`;
  return html`<div class="vt-danger">${group([row({ title: "Das ist kein Vertrag", kind: "danger", action: "vt-ignore", cls: "center" })])}</div>`;
}

const normAddress = (value) => String(value || "").replace(/\r\n?/g, "\n").trim().split("\n").map((line) => line.split(/\s+/).filter(Boolean).join(" ")).join("\n").trim();
const normName = (value) => String(value || "").replace(/\s+/g, " ").trim();
/** Enough rows for the stored lines (no inner scrolling for a normal address), at most 6. */
const rowsFor = (value, min = 3) => Math.min(6, Math.max(min, String(value || "").split("\n").length + 1));

async function renderDetail(view, route, app) {
  view.classList.add("vt-page", "vt-detail");
  const back = route.parent || BACK;
  const id = String(route.params?.id ?? route.parts?.[1] ?? "");
  mount(view, skeleton("hero"));
  // FR4-11: like Konto and Sparziel – the back bar only (the title stays for screen readers), the empty state at one height
  const notFound = () => html`${pageHeader({ title: "Vertrag", back })}<div class="not-found">${emptyState({
    icon: "doc", title: "Vertrag nicht gefunden", text: "Vielleicht wurde er gelöscht oder neu erkannt.", action: { label: "Zu den Verträgen", href: "#/vertraege" },
  })}</div>`;
  if (!ID.test(id)) {
    mount(view, notFound());
    return null;
  }

  let c;
  try {
    c = clean(await api.get(`/api/contracts/${id}`));
  } catch (error) {
    if (error?.cancelled) return null;
    if (error?.status === 404) {
      mount(view, notFound());
      return null;
    }
    mount(view, html`${pageHeader({ title: "Vertrag", back })}${errorCard("Dieser Vertrag konnte nicht geladen werden.", error)}`);
    return on(view, "click", "[data-retry]", () => app.refresh());
  }
  if (!c) {
    mount(view, notFound());
    return null;
  }

  const uid = ++seq;
  const offs = [];
  const timers = new Set();
  let disposed = false;
  const later = (fn, ms) => {
    const t = setTimeout(() => {
      timers.delete(t);
      if (!disposed) fn();
    }, ms);
    timers.add(t);
    return t;
  };

  mount(view, html`
    ${topBlock(c, back)}
    ${priceCard(c)}
    ${letterable(c) ? noticeSection(c, uid) : ""}
    <div data-vt-buttons>${buttonsMarkup(c)}</div>
    ${upcomingSection(c)}
    ${paymentsSection(c)}
    ${detailsSection(c, uid)}
    ${dangerMarkup(c)}`);
  // W12: the back bar sits before and outside the centred .vt-top (top-left like every detail page, and the
  // sticky desktop bar spans the column); the title stays inside, centred under the avatar.
  const bar = $(".vt-top > .navbar", view);
  if (bar) view.prepend(bar);

  /** Fresh contract data without drawing the page again (fields keep their focus). */
  const reload = async () => {
    try {
      const next = clean(await api.get(`/api/contracts/${c.id}`));
      if (next) c = next;
    } catch (error) {
      if (!error?.cancelled) showError(error);
    }
    return c;
  };
  const paintButtons = () => mount($("[data-vt-buttons]", view), buttonsMarkup(c));
  const refreshPage = () => app.refresh();

  // ------------------------------------------------------------------ Kündigung (§7.11)

  const notice = $("[data-vt-notice]", view);
  if (notice) {
    const termRow = $("[data-vt-term-row]", notice);
    const daysRow = $("[data-vt-days-row]", notice);
    const termInput = $("input[name=term_end]", notice);
    const daysInput = $("input[name=cancel_notice_days]", notice);
    const computedRow = $("[data-vt-computed]", notice);
    const footLine = $("[data-vt-notice-foot]", notice);
    const errorLine = $("[data-vt-notice-error]", notice);
    let preset = presetOf(c);
    let saving = Promise.resolve();

    const fieldsBox = $("[data-vt-fields]", notice);
    const termLabelEl = $("[data-vt-term-label]", notice);
    const paintNotice = () => {
      termRow.hidden = !TERM_PRESETS.includes(preset);
      if (termLabelEl) termLabelEl.textContent = termLabel(preset);
      daysRow.hidden = preset !== "custom";
      const { computed, foot } = noticeTexts(c, preset);
      computedRow.hidden = !computed;
      fieldsBox.hidden = termRow.hidden && daysRow.hidden && computedRow.hidden;
      mount(computedRow, computedMarkup(computed));
      footLine.hidden = !foot;
      footLine.textContent = foot;
    };
    const showNoticeError = (message) => {
      errorLine.hidden = !message;
      $("[data-vt-notice-error-text]", errorLine).textContent = message || "";
    };
    const body = () => {
      if (preset === "monthly") return { notice_kind: "monthly" };
      if (preset === "minterm") return validISO(termInput.value) ? { notice_kind: "min_term", term_end: termInput.value } : null;
      if (preset === "term30" || preset === "term90") {
        if (!validISO(termInput.value)) return null;
        return { notice_kind: "term_end", cancel_notice_days: preset === "term90" ? 90 : 30, term_end: termInput.value };
      }
      if (preset === "custom") {
        const days = Number(daysInput.value);
        if (!Number.isInteger(days) || days < 1 || days > 730) return null;
        return { notice_kind: "custom", cancel_notice_days: days, term_end: validISO(termInput.value) ? termInput.value : null };
      }
      return null;
    };
    const sameAsSaved = (b) => b && presetOf(c) === preset && (b.notice_kind === "monthly"
      || (b.notice_kind === "min_term" && (b.term_end || null) === (validISO(c.term_end) ? c.term_end : null))
      || (b.notice_kind !== "min_term" && (b.term_end || null) === (validISO(c.effective_term_end) ? c.effective_term_end : c.term_end || null)
        && Number(b.cancel_notice_days) === Number(c.cancel_notice_days)));
    // Saves run one after the other; each one looks at the values only when it is its turn, so a
    // second change event for the same value sends nothing.
    const saveNotice = () => {
      saving = saving.then(async () => {
        const b = body();
        if (disposed) return;
        if (!b || sameAsSaved(b)) {
          paintNotice();
          return;
        }
        showNoticeError("");
        try {
          await api.patch(`/api/contracts/${c.id}`, b);
        } catch (error) {
          if (!error?.cancelled) showNoticeError(error instanceof ApiError && error.message ? error.message : "Das hat nicht geklappt. Versuch es noch einmal.");
          return;
        }
        invalidateCaches();
        await reload();
        if (disposed) return;
        paintNotice();
        paintButtons();
        toast("Gespeichert.");
      });
      return saving;
    };

    offs.push(
      on(notice, "change", "input[name^=vt-preset]", (_event, input) => {
        const value = input.value;
        if (!PRESETS.some((p) => p.value === value)) return;
        preset = value;
        showNoticeError("");
        paintNotice();
        if (body()) saveNotice();
        else later(() => (preset === "custom" ? daysInput : termInput).focus({ preventScroll: false }), 30);
      }),
      on(notice, "change", "input[name=term_end], input[name=cancel_notice_days]", (_event, input) => {
        if (input === daysInput && daysInput.value && body() === null) {
          showNoticeError("Bitte eine Frist zwischen 1 und 730 Tagen eingeben.");
          daysInput.setAttribute("aria-invalid", "true");
          return;
        }
        daysInput.removeAttribute("aria-invalid");
        saveNotice();
      }),
      on(notice, "keydown", "input", (event, input) => {
        if (event.key === "Enter") {
          event.preventDefault();
          input.blur();
        }
      }),
    );
  }

  // ------------------------------------------------------------------ Details: save on blur (§5.10.1 point 7)

  const details = $("[data-vt-details]", view);
  const emailError = $("[data-vt-email-error]", view);
  const saveField = async (key, value, { undo = null } = {}) => {
    try {
      await api.patch(`/api/contracts/${c.id}`, { [key]: value });
    } catch (error) {
      if (!error?.cancelled) showError(error);
      return false;
    }
    invalidateCaches();
    await reload();
    // FR4-17: a change that redraws the whole page (Rhythmus) can be taken back, like „Als gekündigt markieren"
    toast("Gespeichert.", undo ? {
      action: {
        label: "Rückgängig",
        onClick: async () => {
          try {
            await undo();
          } catch (error) {
            if (!error?.cancelled) showError(error);
          }
        },
      },
    } : undefined);
    return true;
  };
  const setName = (name) => {
    const title = $(".inline-title", view);
    const bar = $(".navbar-title", view);
    if (title) title.textContent = name;
    if (bar) bar.textContent = name;
  };
  offs.push(
    on(details, "change", "input, textarea", async (_event, field) => {
      const key = field.name;
      if (key === "user_name") {
        const value = normName(field.value);
        if (value === c.name) return;
        if (await saveField("user_name", value) && !disposed) {
          field.value = c.name;
          setName(c.name);
        }
      } else if (key === "provider_email") {
        const value = field.value.trim();
        if (value && !EMAIL.test(value)) {
          emailError.hidden = false;
          field.setAttribute("aria-invalid", "true");
          return;
        }
        emailError.hidden = true;
        field.removeAttribute("aria-invalid");
        if (value === text(c.provider_email)) return;
        await saveField("provider_email", value);
      } else if (key === "provider_address") {
        const value = normAddress(field.value);
        if (value === normAddress(c.provider_address)) return;
        await saveField("provider_address", value);
      } else if (key === "note") {
        const value = field.value.trim().slice(0, 500);
        if (value === (typeof c.note === "string" ? c.note.trim() : "")) return;
        await saveField("note", value);
      }
    }),
    on(details, "keydown", "input", (event, input) => {
      if (event.key === "Enter") {
        event.preventDefault();
        input.blur();
      }
    }),
    on(details, "input", "input[name=provider_email]", (_event, field) => {
      if (!emailError.hidden && (!field.value.trim() || EMAIL.test(field.value.trim()))) {
        emailError.hidden = true;
        field.removeAttribute("aria-invalid");
      }
    }),
    on(view, "click", "[data-action=vt-category]", async (_event, button) => {
      const picked = await pickCategory({ title: "Kategorie für den Vertrag", current: c.category_id, kind: c.direction === "in" ? "income" : "expense" });
      if (!picked || picked === c.category_id || disposed) return;
      if (await saveField("user_category_id", picked) && !disposed) {
        mount($("[data-vt-category]", view), categoryValue(c));
        mount($("[data-vt-avatar]", view), avatar(c.group_key, c.icon, { size: 56 }));
        button.focus({ preventScroll: true });
      }
    }),
    // Rhythmus (SW-04): the intervals and „Automatisch erkannt (monatlich)"; the whole page follows the new
    // rhythm (per-month amount, Demnächst), so it is drawn again.
    on(view, "click", "[data-action=vt-interval]", async (_event, button) => {
      if (!intervalEditable(c)) return;
      const own = intervalLabel(c.user_interval) ? c.user_interval : null;
      const picked = await menu(button, [
        { value: "auto", label: `Automatisch erkannt (${intervalLabel(c.interval_auto)})`, checked: own === null },
        ...INTERVALS.map(([value, label], i) => ({ value, label, checked: own === value, separatorBefore: i === 0 })),
      ], { label: "Rhythmus" });
      if (picked === undefined || disposed) return;
      const next = picked === "auto" ? null : intervalLabel(picked) ? picked : undefined;
      if (next === undefined || next === own) return;
      const page = location.hash.split("?")[0];
      const undo = async () => {
        await api.patch(`/api/contracts/${c.id}`, { user_interval: own });
        invalidateCaches();
        if (location.hash.split("?")[0] === page) app.refresh();
      };
      if (await saveField("user_interval", next, { undo }) && !disposed) refreshPage();
    }),
    on(view, "click", "[data-action=vt-amount]", () => {
      if (amountEditable(c)) openAmountSheet(c, { onSaved: refreshPage });
    }),
  );

  // ------------------------------------------------------------------ actions

  offs.push(
    on(view, "click", "[data-action=vt-letter], [data-action=vt-letter-price]", (_event, button) => busy(button, () => openLetter({
      c, view, app, later, alive: () => !disposed, registerOff: (off) => offs.push(off), price: button.dataset.action === "vt-letter-price",
    }))),
    on(view, "click", "[data-action=vt-mark]", (_event, button) => busy(button, () => setState(c, "cancelled", { after: refreshPage }))),
    on(view, "click", "[data-action=vt-uncancel]", (_event, button) => busy(button, () => setState(c, "", { after: refreshPage }))),
    on(view, "click", "[data-action=vt-unignore]", (_event, button) => busy(button, () => setState(c, "", { after: refreshPage }))),
    on(view, "click", "[data-action=vt-ignore]", async () => {
      const counted = c.direction === "in" ? "regelmäßige Einnahme" : isSaving(c) ? "Sparrate" : "feste Kosten";
      const choice = await actionSheet({
        title: "Kein Vertrag?",
        message: `Die Zahlungen bleiben in Buchungen, zählen aber nicht mehr als ${counted}.`,
        actions: [{ label: "Das ist kein Vertrag", value: "ignore", danger: true }],
      });
      if (choice !== "ignore" || disposed) return;
      await setState(c, "ignored", { after: refreshPage });
    }),
    on(view, "click", "[data-action=vt-delete]", async () => {
      const choice = await actionSheet({
        title: "Vertrag löschen?",
        message: "Der Vertrag verschwindet aus den Verträgen und der Prognose. Buchungen bleiben erhalten.",
        actions: [{ label: "Vertrag löschen", value: "delete", danger: true }],
      });
      if (choice !== "delete" || disposed) return;
      try {
        await api.del(`/api/contracts/${c.id}`);
      } catch (error) {
        if (!error?.cancelled) showError(error);
        return;
      }
      invalidateCaches();
      toast("Vertrag gelöscht.");
      app.navigate("#/vertraege", { replace: true });
    }),
    on(view, "click", "[data-action=vt-tx]", (_event, button) => {
      const tx = Number(button.dataset.tx);
      if (ID.test(String(tx))) openTransaction(tx, { onChange: refreshPage });
    }),
  );

  // ?focus=preis: scroll to the price card once the page is on screen.
  if (route.query?.focus === "preis" && $("#preis", view)) {
    let tries = 0;
    const go = () => {
      const card = $("#preis", view);
      if (!card || !view.isConnected) return;
      if (view.classList.contains("is-pending") && tries++ < 20) return later(go, 50);
      card.scrollIntoView({ block: "start", behavior: reducedMotion() ? "auto" : "smooth" });
      card.focus({ preventScroll: true });
    };
    later(go, 80);
  }

  return () => {
    disposed = true;
    timers.forEach((t) => clearTimeout(t));
    timers.clear();
    offs.forEach((off) => off());
  };
}

// ---------------------------------------------------------------------------- Kündigungsschreiben (§5.10.2, §7.12)

/** The server's mailto, only when it is exactly what we expect (RFC 6068 encoded, our address). */
function checkedMailto(link, to) {
  if (typeof link !== "string" || link.length > 20000) return null;
  const match = /^mailto:([^?#\s]+)\?subject=([A-Za-z0-9%._~-]*)&body=([A-Za-z0-9%._~-]*)$/.exec(link);
  if (!match) return null;
  try {
    return decodeURIComponent(match[1]) === to ? link : null;
  } catch {
    return null;
  }
}

const addressPart = (to) => encodeURIComponent(to).replace(/%40/g, "@");

/** The preview with the placeholders („[PLZ Ort]") marked. */
function previewMarkup(letterText) {
  const parts = String(letterText).split(/(\[[^\]\n]{1,40}\])/);
  return parts.map((part, i) => (i % 2 ? html`<mark class="vt-ph">${part}</mark>` : part));
}

async function openLetter({ c, view, app, later, alive, registerOff, price = false }) {
  // The Sonderkündigung sentence only for a recent increase or announcement (≤ 60 days); it is on by default
  // then, and always when the letter was opened with „Wegen der Preiserhöhung kündigen" (reason=price).
  const recent = recentIncrease(c) || recentNotice(c) || (price ? c.price_increase || c.price_notice : null);
  let usePrice = Boolean(recent);
  const path = () => `/api/contracts/${c.id}/letter${usePrice ? "?reason=price" : ""}`;
  const valid = (l) => l && typeof l.subject === "string" && typeof l.text === "string" && l.text.length > 0;
  let letter;
  try {
    letter = await api.get(path());
  } catch (error) {
    if (!error?.cancelled) showError(error);
    return;
  }
  if (!valid(letter)) {
    toast("Das Kündigungsschreiben konnte nicht geladen werden.", { error: true });
    return;
  }

  const id = ++seq;
  const canShare = typeof navigator.share === "function";
  let saved = { to: text(c.provider_email), address: normAddress(c.provider_address) };
  let changed = false;
  let chain = Promise.resolve(true);
  let timer = null;
  let asked = false;

  const s = sheet("Kündigungsschreiben", html`<form class="vt-letter" data-vt-letter novalidate>
      <div class="form-group">
        <div class="form-row"><label for="vt-to-${id}">An</label><input type="email" id="vt-to-${id}" name="to" inputmode="email" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false" maxlength="254" placeholder="E‑Mail des Anbieters" value="${saved.to}" enterkeyhint="done" aria-describedby="vt-to-error-${id}"></div>
        <div class="form-row vt-stack"><label for="vt-addr-${id}">Anschrift des Anbieters</label><textarea id="vt-addr-${id}" name="address" rows="${rowsFor(c.provider_address)}" maxlength="300" placeholder="Straße, PLZ und Ort (optional)">${text(c.provider_address)}</textarea></div>
      </div>
      <p class="field-error" id="vt-to-error-${id}" data-vt-to-error hidden>${icon("exclamation-circle", { size: 13 })}<span>Bitte eine gültige E‑Mail-Adresse eingeben, z. B. kuendigung@anbieter.de.</span></p>
      <p class="section-foot">E‑Mail und Anschrift des Anbieters merkt sich Kassensturz für diesen Vertrag.</p>
      ${recent ? html`<div class="group vt-gap">${switchRow({ name: "vt-price", label: "Wegen der Preiserhöhung kündigen", checked: usePrice })}</div>` : ""}
      ${groupHead("Vorschau", { cls: "vt-preview-head" })}
      <div class="card vt-preview" role="region" aria-label="Vorschau des Kündigungsschreibens" data-vt-preview>${previewMarkup(letter.text)}</div>
      <div data-vt-hints></div>
      <p class="section-foot">Viele Anbieter haben auf ihrer Website einen Kündigungsbutton – oft der schnellste Weg.</p>
    </form>`, {
    detent: "large",
    className: "vt-sheet vt-letter-sheet",
    foot: html`<button type="button" class="btn primary block" data-vt-mail disabled aria-describedby="vt-mail-hint-${id}">${icon("mail")}<span>In Mail öffnen</span></button>
      <p class="vt-mail-hint" id="vt-mail-hint-${id}" data-vt-mail-hint>Trag oben die E‑Mail-Adresse des Anbieters ein.</p>
      ${canShare ? html`<button type="button" class="btn block" data-vt-share>${icon("share")}<span>Teilen …</span></button>` : ""}
      <button type="button" class="btn plain" data-vt-copy>Text kopieren</button>`,
    onClose: () => {
      clearTimeout(timer);
      // Not after a lock or logout: the shell closes the sheets after it cleaned up the page.
      if (changed && alive() && view.isConnected) app.refresh();
    },
  });

  const root = $("[data-vt-letter]", s.element);
  const toInput = $("input[name=to]", root);
  const addrInput = $("textarea[name=address]", root);
  const toError = $("[data-vt-to-error]", root);
  const preview = $("[data-vt-preview]", root);
  const hints = $("[data-vt-hints]", root);
  const mailButton = $("[data-vt-mail]", s.element);
  const mailHint = $("[data-vt-mail-hint]", s.element);
  /** The mail button and, while it is off, the reason under it (W14). */
  const syncMail = () => {
    mailButton.disabled = !EMAIL.test(toValue());
    if (mailHint) mailHint.hidden = !mailButton.disabled;
  };

  const toValue = () => toInput.value.trim();
  const paintHints = () => {
    const lines = [];
    if (/\[(Straße Hausnummer|PLZ Ort)\]/.test(letter.text)) {
      lines.push(html`<p class="section-foot">Was in [eckigen Klammern] steht, ergänzt du vor dem Senden. Deine eigene Adresse speichert Kassensturz nicht.</p>`);
    }
    if (letter.text.includes("[Dein Name]")) {
      lines.push(html`<p class="section-foot">Deinen Namen trägst du einmal unter <a href="#/einstellungen/angaben">Einstellungen › Angaben</a> ein.</p>`);
    }
    mount(hints, lines);
  };
  const paint = () => {
    mount(preview, previewMarkup(letter.text));
    paintHints();
    syncMail();
  };
  paint();

  const showToError = (show) => {
    toError.hidden = !show;
    if (show) toInput.setAttribute("aria-invalid", "true");
    else toInput.removeAttribute("aria-invalid");
  };

  const fetchLetter = async () => {
    try {
      const next = await api.get(path());
      if (!valid(next)) throw new Error("ungültig");
      letter = next;
      if (s.element.isConnected) paint();
      return true;
    } catch (error) {
      if (!error?.cancelled) toast("Das Kündigungsschreiben konnte nicht neu geladen werden.", { error: true });
      return false;
    }
  };

  /** Saves the address fields (an invalid e-mail stays unsaved) and reloads the letter. */
  const saveNow = async () => {
    const now = { to: toValue(), address: normAddress(addrInput.value) };
    const body = {};
    if (now.to !== saved.to && (!now.to || EMAIL.test(now.to))) body.provider_email = now.to;
    if (now.address !== saved.address) body.provider_address = now.address;
    if (!Object.keys(body).length) return true;
    try {
      await api.patch(`/api/contracts/${c.id}`, body);
    } catch (error) {
      if (!error?.cancelled) showError(error);
      return false;
    }
    changed = true;
    saved = { to: "provider_email" in body ? body.provider_email : saved.to, address: "provider_address" in body ? body.provider_address : saved.address };
    invalidateCaches();
    return fetchLetter();
  };
  const flush = () => {
    clearTimeout(timer);
    timer = null;
    chain = chain.then(saveNow, saveNow);
    return chain;
  };
  const queue = () => {
    clearTimeout(timer);
    timer = setTimeout(flush, 700);
  };

  root.addEventListener("submit", (event) => event.preventDefault());
  toInput.addEventListener("input", () => {
    const value = toValue();
    if (!toError.hidden && (!value || EMAIL.test(value))) showToError(false);
    syncMail();
    queue();
  });
  toInput.addEventListener("change", () => {
    const value = toValue();
    showToError(Boolean(value) && !EMAIL.test(value));
    flush();
  });
  toInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      toInput.blur();
    }
  });
  addrInput.addEventListener("input", queue);
  addrInput.addEventListener("change", flush);
  $("input[name=vt-price]", root)?.addEventListener("change", (event) => {
    usePrice = event.target.checked;
    chain = chain.then(fetchLetter, fetchLetter);
  });

  // „Hast du die Kündigung abgeschickt?" once the page is visible again (§5.10.2 „After sending").
  const ask = () => {
    if (asked || isCancelled(c) || !alive() || !view.isConnected || document.visibilityState !== "visible") return;
    asked = true;
    actionSheet({
      title: "Hast du die Kündigung abgeschickt?",
      actions: [{ label: "Als gekündigt markieren", value: "yes", bold: true }],
      cancel: "Später",
    }).then(async (choice) => {
      if (choice !== "yes" || !alive() || !view.isConnected) return;
      changed = false;
      s.close();
      await setState(c, "cancelled", { after: () => app.refresh() });
    });
  };
  const askWhenBack = () => {
    let wentAway = false;
    const onVisibility = () => {
      if (document.visibilityState === "hidden") wentAway = true;
      else if (wentAway) {
        stop();
        later(ask, 400);
      }
    };
    const stop = () => document.removeEventListener("visibilitychange", onVisibility);
    document.addEventListener("visibilitychange", onVisibility);
    registerOff(stop);
    // A mail program that opens beside the browser (desktop) does not hide the page.
    later(() => {
      if (!wentAway) {
        stop();
        ask();
      }
    }, 2500);
  };

  const go = (href) => {
    window.location.href = href;
  };

  on(s.element, "click", "[data-vt-mail]", async (_event, button) => {
    const to = toValue();
    if (!EMAIL.test(to)) {
      showToError(true);
      toInput.focus();
      return;
    }
    await busy(button, async () => {
      const ok = await flush();
      if (!ok || letter.to !== to) {
        if (ok) toast("Die E‑Mail-Adresse konnte nicht gespeichert werden.", { error: true });
        return;
      }
      const link = letter.text.length <= MAILTO_MAX ? checkedMailto(letter.mailto, to) : null;
      if (link) {
        go(link);
      } else {
        await copyText(letter.text, { message: "Text kopiert – füge ihn in die E‑Mail ein.", error: "Kopieren hat nicht geklappt. Kopiere den Text aus der Vorschau." });
        go(`mailto:${addressPart(to)}?subject=${encodeURIComponent(letter.subject)}`);
      }
      askWhenBack();
    });
  });

  on(s.element, "click", "[data-vt-share]", async (_event, button) => {
    if (timer || toValue() !== saved.to || normAddress(addrInput.value) !== saved.address) await flush();
    try {
      await navigator.share({ title: letter.subject, text: letter.text });
    } catch (error) {
      if (error?.name === "AbortError") return;
      toast(error?.name === "NotAllowedError" ? "Tippe noch einmal auf „Teilen …“." : "Teilen hat nicht geklappt. Kopiere den Text stattdessen.", { error: true });
      return;
    }
    if (button.isConnected) ask();
  });

  on(s.element, "click", "[data-vt-copy]", async () => {
    if (timer || normAddress(addrInput.value) !== saved.address) await flush();
    const copied = await copyText(letter.text, { error: "Kopieren hat nicht geklappt. Markiere den Text in der Vorschau." });
    if (!copied) return;
    later(ask, 600);
  });
}

// ---------------------------------------------------------------------------- entry

export async function render(view, route, app) {
  const id = route.params?.id ?? (route.parts?.length > 1 ? route.parts[1] : null);
  return id !== null && id !== undefined ? renderDetail(view, route, app) : renderList(view, route, app);
}
