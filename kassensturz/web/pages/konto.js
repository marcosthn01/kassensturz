// Konto `#/konten/:id` (design-spec §5.11.1): one account. Bookings and balance first, settings below
// (lead decision 4, SW-06): the wallet card is the hero; below it „Vorgemerkt", the depot positions, a
// 90-day balance line, „Letzte Buchungen" (5 rows and „Alle"), then „Einstellungen für dieses Konto": the
// connection or the manual balance, what the account counts for, the Kontowecker (§7.6), name / hide
// and delete. A depot reads „Depotwert" and offers no Alltagskonten or Gemeinschaftskonto switch (SW-17).
//
// Data: GET /api/accounts (find the id), GET /api/connections (the account's Bankverbindung),
// GET /api/accounts/{id}/history?days=90 (the line; left out when missing or shorter than 2 points),
// GET /api/transactions?account={id}&limit=5 and, for a depot, GET /api/wealth (positions).
// Writes: PATCH /api/accounts/{id} (flags, name, Kontowecker, manual balance), DELETE /api/accounts/{id}
// (manual accounts; step-up when it has bookings, handled by lib/api.js), POST /api/connections/{cid}/sync
// (read-only refresh, followed with followJob).
// Nothing here moves money. The IBAN only ever arrives masked („DE…5678") and stays masked.

import { api } from "../lib/api.js";
import { lineChart, tableView } from "../lib/charts.js";
import { followJob } from "../lib/jobs.js";
import { attentionMeta, openTransaction, txRow } from "../lib/shared.js";
import {
  $, actionSheet, amountInput, busy, chips, emptyState, errorCard, group, groupHead, hold, html, icon, iconTile, monogram, mount, on, pageHeader, row,
  section, segmented, sheet, showError, skeleton, switchRow, tag, toast,
} from "../lib/dom.js";
import { agoShort, dateShortDE, eur, eurParts, eurSpoken, eurWhole, maskIban, parseEuro, pct, sentence, timeHM, todayISO } from "../lib/format.js";
import { accountColor, accountGlyph, accountState, euroField, formatEuroInput, idOk, isCents, list, localDay, typeLabel } from "./vermoegen.js";

export const css = "vermoegen";
export const shell = 2;

const MAX_CENTS = 100_000_000_00;
const flag = (value) => value === true || value === 1;
const quantityFormat = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 4 });
let seq = 0;

/** „heute, 21:03", „gestern, 9:12", „28. Nov., 9:12" for a UTC timestamp. */
function stampText(isoUtc) {
  const day = localDay(isoUtc);
  if (!day) return "";
  const yesterday = new Date();
  yesterday.setDate(yesterday.getDate() - 1);
  const y = `${yesterday.getFullYear()}-${String(yesterday.getMonth() + 1).padStart(2, "0")}-${String(yesterday.getDate()).padStart(2, "0")}`;
  const word = day === todayISO() ? "heute" : day === y ? "gestern" : dateShortDE(day);
  return `${word}, ${timeHM(isoUtc)}`;
}

/** „DE •••• •••• 5678" from the masked „DE…5678" (nothing else is ever known here). */
function ibanText(iban) {
  const masked = maskIban(iban);
  const match = /^([A-Z]{2})\S*?(\d{4})$/.exec(masked.replace(/\s+/g, ""));
  return match ? `${match[1]} •••• •••• ${match[2]}` : "";
}

// ---------------------------------------------------------------------------- wallet card (the hero)

/** What the balance of this account is called: „Depotwert" for a depot (SW-17), else „Kontostand". */
const valueWord = (a) => (a.type === "depot" ? "Depotwert" : "Kontostand");

function walletCard(a) {
  const state = accountState(a);
  const [euros, cents] = isCents(a.balance_cents) ? eurParts(a.balance_cents) : ["–", ""];
  const iban = ibanText(a.iban);
  // An account made by hand has no institution (api-contract §2.2: `""`, older „Manuell" rows are migrated).
  const own = typeof a.institution === "string" ? a.institution.trim() : "";
  const institution = own || (!a.connection_id ? "Von Hand angelegt" : typeLabel(a));
  return html`<section class="wallet-card" style="--acct: ${accountColor(a)}" aria-labelledby="kt-card-name">
    <p class="wc-top">${icon(accountGlyph(a), { size: 17 })}<span class="wc-inst">${institution}</span>
      ${flag(a.shared) ? html`<span class="tag wc-tag">Gemeinsam</span>` : ""}</p>
    <p class="wc-name" id="kt-card-name">${a.name || "Konto"}</p>
    <p class="wc-balance"><span class="sr-only">${valueWord(a)} ${eurSpoken(a.balance_cents) || "unbekannt"}</span><span aria-hidden="true">${euros}<span class="cents">${cents}</span></span></p>
    <p class="wc-bottom">${iban ? html`<span class="sr-only">IBAN endet auf ${iban.slice(-4)}</span><span class="mono wc-iban" aria-hidden="true">${iban}</span>` : ""}
      <span class="wc-state">${state.problem ? html`${icon("triangle", { size: 13, cls: "warn-glyph" })}<span>${state.problem}</span>` : state.text}</span></p>
  </section>`;
}

// ---------------------------------------------------------------------------- Positionen (depot)

function signedPct(value) {
  if (!isCents(value)) return "";
  return `${value > 0 ? "+" : value < 0 ? "−" : ""}${pct(Math.abs(value), 1)}`;
}

/** „1. Mai 2026" style date of a timestamp or date (the year only when it is not this year). */
function stampDay(value) {
  const day = /^\d{4}-\d{2}-\d{2}$/.test(String(value || "")) ? String(value) : localDay(value);
  return day ? dateShortDE(day) : "";
}

function positionsSection(a, positions) {
  const items = list(positions).filter((p) => p && Number(p.account_id) === Number(a.id) && isCents(p.value_cents));
  if (!items.length) {
    return section({
      title: "Positionen",
      cls: "kt-positions",
      body: group([html`<div class="item no-lead kt-quiet"><span class="body"><span class="meta wrap">Noch keine Positionen. Sie kommen mit dem Import deines Depot-Exports.</span></span></div>`]),
    });
  }
  const rows = items.map((p) => {
    const price = isCents(p.price) ? Math.round(p.price * 100) : null;
    const gain = isCents(p.cost_cents) ? p.value_cents - p.cost_cents : null;
    const gainPct = gain !== null && p.cost_cents > 0 ? (gain / p.cost_cents) * 100 : null;
    const qty = isCents(p.quantity) ? quantityFormat.format(p.quantity) : "–";
    const tone = gain > 0 ? "up" : gain < 0 ? "down" : "";
    const arrow = gain ? icon(gain > 0 ? "arrow-up" : "arrow-down", { size: 13 }) : "";
    // „↑ +1.338,06 € (+15,6 %) seit Kauf" (W30, FR4-18): the gain says what it is measured against; the amount
    // and the percent never break inside, nor „seit Kauf": a narrow line breaks only between the groups; the arrow
    // sits on line 1 (W20).
    const gainText = gain !== null
      ? html`<span class="nowrap">${eur(gain, { sign: true })}</span>${gainPct !== null ? html` <span class="nowrap">(${signedPct(gainPct)})</span>` : ""} seit&nbsp;Kauf`
      : "";
    const name = p.name || p.isin || "Position";
    // FR4-18 (PH-06): VoiceOver reads the name and its value together, „Details" names its position.
    return html`<div class="item no-lead kt-position">
      <span class="body"><span class="title">${name}<span class="sr-only">, Wert ${eur(p.value_cents)}</span></span>
        <span class="meta">${qty} Stück${price !== null ? ` × ${eur(price)}` : ""}</span>
        ${gainText ? html`<span class="meta kt-gain ${tone}">${arrow}<span>${gainText}</span></span>` : ""}
        ${p.isin && p.name ? html`<details class="kt-isin"><summary>Details<span class="sr-only"> zu ${p.name}</span></summary><span class="kt-isin-text">ISIN ${p.isin}</span></details>` : ""}</span>
      <span class="end" aria-hidden="true"><span class="amount">${eur(p.value_cents)}</span></span>
    </div>`;
  });
  const stamp = items.map((p) => p.updated_at).filter(Boolean).sort().pop();
  let foot;
  if (flag(a.demo) || a.connection_type === "demo") foot = "Beispielkurse – sie ändern sich nicht.";
  else if (!a.connection_id) {
    // A depot from a CSV export (B16): `updated_at` is the date of the prices in that export.
    // „Trade-Republic-Export" (hyphens join the whole compound); „Stand 1. Mai." never ends in „..".
    const from = a.institution ? `deinem letzten ${String(a.institution).trim().replace(/\s+/g, "-")}-Export` : "deinem letzten Export";
    const day = stamp ? stampDay(stamp) : "";
    foot = `Kurse aus ${from}${day ? `, Stand ${day}` : ""}${day.endsWith(".") ? "" : "."} Neuer Stand mit dem nächsten Export.`;
  } else {
    foot = `Kurse von ${a.institution || "deiner Bank"}${stamp ? `, Stand ${stampText(stamp)}` : ""}.`;
  }
  return section({ title: "Positionen", cls: "kt-positions", body: group(rows), foot });
}

// ---------------------------------------------------------------------------- Kontowecker (§7.6)

function watched(a) {
  return flag(a.include_liquid) && !flag(a.hidden) && (a.type === "giro" || a.type === "cash");
}

function alarmValue(a) {
  const effective = isCents(a.low_balance_effective) && a.low_balance_effective > 0 ? a.low_balance_effective : null;
  return effective ? `unter ${eurWhole(effective)}` : "Aus";
}

function openAlarmSheet(a, { onSaved }) {
  const own = isCents(a.low_balance_cents) ? a.low_balance_cents : null;
  const effective = isCents(a.low_balance_effective) && a.low_balance_effective > 0 ? a.low_balance_effective : null;
  const uid = ++seq;
  const presets = [10000, 20000, 50000];
  const s = sheet("Kontowecker", html`<form class="kt-alarm-form" data-kt-alarm novalidate>
      ${group([switchRow({ name: "on", label: "Kontowecker für dieses Konto", checked: Boolean(effective) })])}
      <div class="kt-alarm-fields" data-fields ${effective ? "" : "hidden"}>
        <p class="kt-label kt-center" aria-hidden="true">Warnen unter</p>
        <div class="kt-amount">${amountInput("amount", effective, { label: "Warnen unter", placeholder: "0 €" })}</div>
        <p class="field-error kt-center" id="kt-alarm-err-${uid}" data-err hidden>${icon("exclamation-circle", { size: 13 })}<span>Bitte einen Betrag über 0 € eingeben, z. B. 200.</span></p>
        <div class="kt-presets">${chips(presets.map((value) => ({ value, label: eurWhole(value), active: effective === value })), { name: `kt-preset-${uid}`, radio: true, label: "Vorschläge" })}</div>
      </div>
      <p class="section-foot">Kassensturz sagt dir Bescheid, sobald der Kontostand darunter fällt.</p>
      ${own !== null ? html`<div class="kt-center-row"><button type="button" class="btn plain" data-kt-alarm-global>Allgemeine Einstellung verwenden</button></div>
        <p class="section-foot kt-center">Die allgemeine Einstellung für alle Alltagskonten findest du unter Einstellungen › Mitteilungen.</p>` : ""}
    </form>`, {
    detent: "auto",
    className: "kt-sheet",
    lead: { label: "Abbrechen" },
    trail: { label: "Sichern", strong: true, action: () => save() },
  });
  const form = $("[data-kt-alarm]", s.element);
  const toggle = $("input[name=on]", form);
  const fields = $("[data-fields]", form);
  const input = $("input[name=amount]", form);
  const errLine = $("[data-err]", form);
  const chipBox = $(`[data-chips="kt-preset-${uid}"]`, form);
  const saveButton = $("[data-sheet-trail]", s.element);
  input.setAttribute("aria-describedby", `kt-alarm-err-${uid}`);
  euroField(input);
  let saving = false;

  // A radio group without a checked chip must still be reachable with Tab.
  const syncChips = () => {
    const value = parseEuro(input.value);
    const radios = [...chipBox.querySelectorAll('[role="radio"]')];
    radios.forEach((chip) => {
      const on = Number(chip.dataset.value) === value;
      chip.setAttribute("aria-checked", on ? "true" : "false");
      chip.tabIndex = on ? 0 : -1;
    });
    if (!radios.some((chip) => chip.tabIndex === 0) && radios[0]) radios[0].tabIndex = 0;
  };
  const cents = () => {
    const value = parseEuro(input.value);
    return value && value > 0 && value <= MAX_CENTS ? value : null;
  };
  const showErr = (show) => {
    errLine.hidden = !show;
    if (show) input.setAttribute("aria-invalid", "true");
    else input.removeAttribute("aria-invalid");
  };
  syncChips();
  form.addEventListener("submit", (event) => event.preventDefault());
  toggle.addEventListener("change", () => {
    fields.hidden = !toggle.checked;
    if (!toggle.checked) showErr(false);
    s.markDirty();
  });
  input.addEventListener("input", () => {
    if (cents()) showErr(false);
    syncChips();
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      save();
    }
  });
  chipBox.addEventListener("change", (event) => {
    const value = Number(event.detail?.value);
    if (!isCents(value)) return;
    formatEuroInput(input, value);
    showErr(false);
    s.markDirty();
  });

  const send = async (value, button, message) => {
    if (saving) return;
    saving = true;
    try {
      await busy(button, () => api.patch(`/api/accounts/${Number(a.id)}`, { low_balance_cents: value }));
    } catch (error) {
      saving = false;
      if (!error?.cancelled) showError(error);
      return;
    }
    s.markClean();
    s.close("saved");
    toast(message);
    onSaved?.();
  };
  async function save() {
    if (!toggle.checked) {
      if (!effective) {
        s.markClean();
        s.close();
        return;
      }
      await send(0, saveButton, "Kontowecker aus.");
      return;
    }
    const value = cents();
    if (!value) {
      showErr(true);
      input.focus();
      return;
    }
    if (own === value) {
      s.markClean();
      s.close();
      return;
    }
    await send(value, saveButton, `Kontowecker: unter ${eurWhole(value)}.`);
  }
  on(form, "click", "[data-kt-alarm-global]", (_e, button) => send(null, button, "Es gilt die allgemeine Einstellung."));
}

// ---------------------------------------------------------------------------- manual balance

function openBalanceSheet(a, { onSaved }) {
  const balance = isCents(a.balance_cents) ? a.balance_cents : null;
  const minus = balance !== null ? balance < 0 : a.type === "credit";
  const uid = ++seq;
  const s = sheet("Kontostand", html`<form class="kt-amount-form" data-kt-balance novalidate>
      <div class="kt-seg">${segmented({ name: `kt-sign-${uid}`, label: "Guthaben oder im Minus", value: minus ? "minus" : "plus", options: [{ value: "plus", label: "Guthaben" }, { value: "minus", label: "Im Minus" }] })}</div>
      <div class="kt-amount">${amountInput("balance", balance, { label: "Kontostand" })}</div>
      <p class="field-error kt-center" id="kt-balance-err-${uid}" data-err hidden>${icon("exclamation-circle", { size: 13 })}<span>Bitte einen Betrag eingeben, z. B. 250,00.</span></p>
      <p class="section-foot kt-center">Trag ein, was gerade auf dem Konto ist. Kassensturz rechnet ab heute mit diesem Stand.</p>
    </form>`, {
    detent: "auto",
    className: "kt-sheet",
    lead: { label: "Abbrechen" },
    trail: { label: "Sichern", strong: true, action: () => save() },
  });
  const form = $("[data-kt-balance]", s.element);
  const input = $("input[name=balance]", form);
  const errLine = $("[data-err]", form);
  const saveButton = $("[data-sheet-trail]", s.element);
  input.setAttribute("aria-describedby", `kt-balance-err-${uid}`);
  euroField(input);
  let sign = minus ? -1 : 1;
  let saving = false;
  const cents = () => {
    const value = parseEuro(input.value);
    return value !== null && Math.abs(value) <= MAX_CENTS ? Math.abs(value) : null;
  };
  form.addEventListener("submit", (event) => event.preventDefault());
  $(`[data-seg="kt-sign-${uid}"]`, form).addEventListener("change", (event) => {
    sign = event.detail?.value === "minus" ? -1 : 1;
    s.markDirty();
  });
  input.addEventListener("input", () => {
    if (cents() !== null) {
      errLine.hidden = true;
      input.removeAttribute("aria-invalid");
    }
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      save();
    }
  });
  async function save() {
    if (saving) return;
    const value = cents();
    if (value === null) {
      errLine.hidden = false;
      input.setAttribute("aria-invalid", "true");
      input.focus();
      return;
    }
    const signed = value === 0 ? 0 : sign * value;
    // An amount text („-1234,56") as api-contract §3.3 asks for; never a float.
    const text = `${signed < 0 ? "-" : ""}${Math.floor(Math.abs(signed) / 100)},${String(Math.abs(signed) % 100).padStart(2, "0")}`;
    saving = true;
    try {
      await busy(saveButton, () => api.patch(`/api/accounts/${Number(a.id)}`, { balance: text }));
    } catch (error) {
      saving = false;
      if (!error?.cancelled) showError(error);
      return;
    }
    s.markClean();
    s.close("saved");
    toast("Kontostand gesichert.");
    onSaved?.();
  }
}

// ---------------------------------------------------------------------------- connection

const CONNECTION_STATE = {
  auth_needed: () => tag("warning", "Freigabe nötig"),
  error: () => tag("warning", "Abruf fehlgeschlagen"),
};

function connectionBlock(a, connection) {
  const demo = a.connection_type === "demo";
  if (demo) {
    return html`${groupHead("Verbindung")}
      ${group([html`<div class="item setting kt-conn-row">${iconTile("sparkle")}<span class="body"><span class="title">Beispieldaten</span>
        <span class="meta wrap">Dieses Konto gehört zu den Beispieldaten. Es wird nichts abgerufen.</span></span></div>`])}`;
  }
  const importRow = row({ lead: iconTile("upload"), title: "Ältere Umsätze importieren", href: `#/einstellungen/import?account=${Number(a.id)}`, kind: "setting" });
  if (!a.connection_id) {
    return html`${groupHead("Kontostand")}
      ${group([
        row({ lead: iconTile("edit"), title: "Kontostand ändern", value: eur(a.balance_cents), action: "kt-balance", kind: "setting" }),
        importRow,
      ], { footer: "Dieses Konto ist mit keiner Bank verbunden. Den Stand trägst du selbst ein oder importierst ihn." })}`;
  }
  const c = connection;
  let meta;
  let detail = "";
  let action = "";
  if (!c) {
    meta = a.connection_last_sync_at ? `Aktualisiert ${agoShort(a.connection_last_sync_at)}` : "Noch nicht abgerufen";
  } else if (c.status_kind === "running" || c.job) {
    meta = html`<span class="spinner kt-spinner" aria-hidden="true"></span>Wird aktualisiert …`;
  } else if (c.status_kind === "setup") {
    meta = "Einrichtung am Mac fehlt";
  } else if (CONNECTION_STATE[c.status_kind]) {
    meta = CONNECTION_STATE[c.status_kind]();
    // As on the attention rows (§4.22): how old the bookings are, else the server's fixed text.
    detail = attentionMeta(c);
    action = c.status_kind === "auth_needed"
      ? html`<a class="btn small" href="#/konten/verbindungen?login=${Number(c.id)}">Ansehen</a>`
      : html`<button type="button" class="btn small" data-kt-sync="${Number(c.id)}">Aktualisieren</button>`;
  } else {
    meta = c.last_sync_at ? `Aktualisiert ${agoShort(c.last_sync_at)}` : "Noch nicht abgerufen";
    action = html`<button type="button" class="btn small" data-kt-sync="${Number(c.id)}">Aktualisieren</button>`;
  }
  const name = c?.name || a.connection_name || a.institution || "Bankverbindung";
  return html`${groupHead("Verbindung")}
    ${group([
      html`<div class="item kt-conn-row">${monogram(c?.bank || a.institution || name)}<span class="body"><span class="title">${name}</span>
        <span class="meta">${meta}</span>${detail ? html`<span class="meta wrap kt-conn-detail">${detail}</span>` : ""}</span>${action}</div>`,
      importRow,
    ])}`;
}

// ---------------------------------------------------------------------------- balance line (SW-06)

const AXIS_DAY = new Intl.DateTimeFormat("de-DE", { day: "numeric", month: "short" });
const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

/** The day points of GET /api/accounts/{id}/history, oldest first; [] for anything unusable. */
function historyPoints(answer) {
  const seen = new Set();
  return list(answer?.points)
    .filter((p) => p && ISO_DAY.test(String(p.date || "")) && isCents(p.balance) && !seen.has(p.date) && seen.add(p.date))
    .sort((x, y) => x.date.localeCompare(y.date));
}

/** „heute", „2. Dez.", „2. Dez. 2025" for the table and the scrub text. */
const pointDay = (iso) => (iso === todayISO() ? "heute" : dateShortDE(iso));

/** The chart card, only with at least 2 points (the endpoint may be missing on an older server). */
function chartCard(a, points) {
  if (points.length < 2) return "";
  const word = valueWord(a);
  const since = new Date();
  since.setDate(since.getDate() - 85);
  const sub = points[0].date <= `${since.getFullYear()}-${String(since.getMonth() + 1).padStart(2, "0")}-${String(since.getDate()).padStart(2, "0")}`
    ? "letzte 90 Tage" : `seit ${dateShortDE(points[0].date)}`;
  return html`<div class="card kt-chart-card kt-balance-chart"><figure class="chart-card">
    <figcaption><span class="chart-title">${word}</span><span class="chart-sub">${sub}</span></figcaption>
    <div class="chart" data-kt-chart></div>
    ${tableView(["Tag", word], points.map((p) => [pointDay(p.date), eur(p.balance)]), [1])}
  </figure></div>`;
}

function drawChart(view, a, points) {
  const host = view.querySelector("[data-kt-chart]");
  if (!host || points.length < 2) return;
  const first = points[0];
  const last = points[points.length - 1];
  const diff = last.balance - first.balance;
  const from = pointDay(first.date);
  const compare = diff === 0 ? `genauso viel wie am ${from}` : `${eurWhole(Math.abs(diff))} ${diff > 0 ? "mehr" : "weniger"} als am ${from}`;
  lineChart(host, {
    points: points.map((p) => ({ x: p.date, y: p.balance, title: pointDay(p.date) })),
    height: 140,
    axis: "right",
    markers: [{ index: points.length - 1 }],
    format: (v) => eur(v),
    xLabel: (p) => (p.x === todayISO() ? "heute" : AXIS_DAY.format(new Date(`${p.x}T12:00:00`))),
    ariaLabel: sentence(`${valueWord(a)} ${last.date === todayISO() ? "heute" : `am ${pointDay(last.date)}`} ${eurWhole(last.balance)}, ${compare}`),
  });
}

// ---------------------------------------------------------------------------- Letzte Buchungen (SW-06, FR4-05)

function recentSection(a, id, answer) {
  // Without the list (an error) the way to the bookings stays: one row, as before.
  if (!answer) {
    return html`<div class="kt-block">${group([row({ lead: iconTile("list"), title: "Buchungen ansehen", href: `#/buchungen?account=${id}`, kind: "setting" })])}</div>`;
  }
  const items = list(answer.items).filter((tx) => tx && idOk(tx.id) && isCents(tx.amount_cents)).slice(0, 5);
  // A depot without bookings has its positions above: no empty section for it.
  if (!items.length && a.type === "depot") return "";
  if (!items.length) {
    return section({
      title: "Letzte Buchungen",
      cls: "kt-recent",
      body: group([html`<div class="item no-lead kt-quiet"><span class="body"><span class="meta wrap">Noch keine Buchungen auf diesem Konto.</span></span></div>`]),
    });
  }
  return section({
    title: "Letzte Buchungen",
    link: { label: "Alle", href: `#/buchungen?account=${id}`, aria: "Alle Buchungen dieses Kontos" },
    cls: "kt-recent",
    body: html`<div class="group kt-recent-list">${items.map((tx) => txRow(tx, { showDate: true }))}</div>`,
  });
}

// ---------------------------------------------------------------------------- settings (SW-06: below the data)

function settingsSection(a, id, connection) {
  const depot = a.type === "depot";
  // A depot never counts for „Noch frei" and is nobody's joint account (SW-17): those switches are left out.
  // One that was switched on anyway keeps its switch until it is off, so nothing gets stuck.
  const liquidSwitch = !depot || flag(a.include_liquid);
  const sharedSwitch = !depot || flag(a.shared);
  const flagsFoot = depot && !liquidSwitch
    ? "Ein Depot zählt zum Vermögen, nie zu „Noch frei“."
    : "Alltagskonten zählen für „Noch frei“ und die Prognose.";
  return html`<section class="section kt-settings" aria-labelledby="kt-settings-${id}">
    <div class="section-head"><h2 id="kt-settings-${id}">Einstellungen für dieses Konto</h2></div>
    ${connectionBlock(a, connection)}
    ${groupHead("Zählt zu")}
    ${group([
      liquidSwitch ? switchRow({ name: "include_liquid", label: "Alltagskonten", checked: flag(a.include_liquid) }) : "",
      switchRow({ name: "include_networth", label: "Vermögen", checked: flag(a.include_networth) }),
    ], { cls: "kt-flags", footer: flagsFoot })}
    ${sharedSwitch ? html`${groupHead("Art")}
    ${group([
      switchRow({ name: "shared", label: "Gemeinschaftskonto", checked: flag(a.shared) }),
    ], { cls: "kt-flags", footer: "Ein Gemeinschaftskonto teilst du mit deiner Partnerin oder deinem Partner." })}` : ""}
    ${watched(a) ? html`<div class="kt-block">${group([row({ lead: iconTile("bell"), title: "Kontowecker", value: alarmValue(a), action: "kt-alarm", kind: "setting" })])}</div>`
      : html`<p class="section-foot kt-no-alarm">Den Kontowecker gibt es für deine Alltags-Girokonten.</p>`}
    <div class="kt-block">
      <div class="form-group kt-last">
        <div class="form-row"><label for="kt-name-${id}">Name</label>
          <input id="kt-name-${id}" name="name" type="text" maxlength="60" value="${a.name || ""}" autocomplete="off" enterkeyhint="done"></div>
        ${switchRow({ name: "hidden", label: "Ausblenden", checked: flag(a.hidden) })}
      </div>
      <p class="section-foot">Ausgeblendete Konten zählen nirgends mit.</p>
    </div>
  </section>`;
}

// ---------------------------------------------------------------------------- render

function notFound(view, back) {
  mount(view, html`${pageHeader({ title: "Konto", back })}<div class="kt-empty not-found">${emptyState({
    icon: "wallet",
    title: "Konto nicht gefunden",
    text: "Vielleicht wurde es gelöscht. Alle deine Konten findest du unter Konten.",
    action: { label: "Zu den Konten", href: "#/konten" },
  })}</div>`);
}

export async function render(view, route, app) {
  mount(view, skeleton("hero"));
  view.classList.add("kt-detail");
  const back = route.parent || { label: "Konten", href: "#/konten" };
  const id = Number(route.params?.id);
  if (!idOk(route.params?.id)) {
    notFound(view, back);
    return null;
  }
  const settle = (promise) => promise.then((value) => ({ value }), (error) => ({ error }));
  const connPromise = settle(api.get("/api/connections"));
  // The line and the last bookings load beside the account list; either may fail without breaking the page.
  const historyPromise = settle(api.get(`/api/accounts/${id}/history?days=90`));
  const recentPromise = settle(api.get(`/api/transactions?account=${id}&limit=5`));
  let accounts;
  try {
    accounts = await api.get("/api/accounts");
  } catch (error) {
    if (error?.cancelled) return null;
    mount(view, html`${pageHeader({ title: "Konto", back })}${errorCard("Das Konto konnte nicht geladen werden.", error)}`);
    on(view, "click", "[data-retry]", () => app.refresh());
    return null;
  }
  const a = list(accounts).find((x) => x && Number(x.id) === id);
  if (!a) {
    notFound(view, back);
    return null;
  }
  let positions = [];
  if (a.type === "depot") {
    try {
      positions = list((await api.get("/api/wealth"))?.positions);
    } catch (error) {
      if (error?.cancelled) return null;
      positions = null;
    }
  }
  const [connOut, historyOut, recentOut] = await Promise.all([connPromise, historyPromise, recentPromise]);
  if (connOut.error?.cancelled || historyOut.error?.cancelled || recentOut.error?.cancelled) return null;
  const connection = list(connOut.value).find((c) => c && idOk(c.id) && Number(c.id) === Number(a.connection_id)) || null;
  const manual = !a.connection_id && a.connection_type !== "demo";
  const pending = isCents(a.pending) && a.pending !== 0 ? a.pending : 0;
  const points = historyOut.error ? [] : historyPoints(historyOut.value);
  const recent = recentOut.error ? null : recentOut.value;

  mount(view, html`
    ${pageHeader({ title: a.name || "Konto", back })}
    ${walletCard(a)}
    ${pending ? html`<div class="kt-block">${group([row({
      lead: iconTile("clock"), title: "Vorgemerkt", amount: eur(pending, { sign: true }), href: `#/buchungen?account=${id}&kind=pending`, kind: "setting",
    })], { footer: "Buchungen, die die Bank schon angekündigt, aber noch nicht gebucht hat." })}</div>` : ""}
    ${a.type === "depot" ? (positions === null ? errorCard("Die Positionen konnten nicht geladen werden.") : positionsSection(a, positions)) : ""}
    ${chartCard(a, points)}
    ${recentSection(a, id, recent)}
    ${settingsSection(a, id, connection)}
    ${manual ? html`<div class="kt-block">${group([row({ title: "Konto löschen", kind: "danger", action: "kt-delete", cls: "center" })])}</div>` : ""}
  `);
  drawChart(view, a, points);

  // Switches: each one saves at once; the page then reads everything again (sums, Kontowecker row).
  on(view, "change", "input.switch", async (_e, input) => {
    const key = input.name;
    if (!["include_liquid", "include_networth", "shared", "hidden"].includes(key)) return;
    const value = input.checked;
    // The switch keeps the focus while it saves; app.refresh() then puts it back on the same switch (W10).
    const release = hold(input);
    try {
      await api.patch(`/api/accounts/${id}`, { [key]: value });
    } catch (error) {
      input.checked = !value;
      release();
      if (!error?.cancelled) showError(error);
      return;
    }
    release();
    if (key === "hidden") toast(value ? "Ausgeblendet. Das Konto zählt jetzt nirgends mit." : "Das Konto ist wieder sichtbar.");
    app.refresh();
  });

  // Name: saves when the field is left (or with Enter).
  const nameInput = $(`#kt-name-${id}`, view);
  nameInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      nameInput.blur();
    }
  });
  nameInput.addEventListener("change", async () => {
    const name = nameInput.value.trim().replace(/\s+/g, " ");
    if (name === a.name) return;
    if (!name || name.length > 60) {
      nameInput.value = a.name || "";
      toast("Bitte einen Namen mit höchstens 60 Zeichen angeben.", { error: true });
      return;
    }
    try {
      await api.patch(`/api/accounts/${id}`, { name });
    } catch (error) {
      nameInput.value = a.name || "";
      if (!error?.cancelled) showError(error);
      return;
    }
    toast("Name gesichert.");
    app.refresh();
  });

  on(view, "click", "[data-tx]", (_e, button) => {
    if (idOk(button.dataset.tx)) openTransaction(Number(button.dataset.tx), { onChange: () => app.refresh() });
  });
  on(view, "click", "[data-action=kt-alarm]", () => openAlarmSheet(a, { onSaved: () => app.refresh() }));
  on(view, "click", "[data-action=kt-balance]", () => openBalanceSheet(a, { onSaved: () => app.refresh() }));
  on(view, "click", "[data-retry]", () => app.refresh());
  on(view, "click", "[data-kt-sync]", (_e, button) => busy(button, async () => {
    try {
      const job = await api.post(`/api/connections/${Number(button.dataset.ktSync)}/sync`);
      await followJob(job);
    } catch (error) {
      if (!error?.cancelled) showError(error);
      return;
    }
    if (view.isConnected) app.refresh();
  }));
  on(view, "click", "[data-action=kt-delete]", async (_e, button) => {
    const yes = await actionSheet({
      title: "Konto löschen?",
      message: "Das Konto und alle seine Buchungen verschwinden aus Kassensturz. Bei deiner Bank ändert sich nichts.",
      actions: [{ label: "Konto löschen", value: true, danger: true }],
    });
    if (yes !== true) return;
    try {
      await busy(button, () => api.del(`/api/accounts/${id}`, { confirmText: "Ein Konto mit Buchungen löschst du nur mit deinem Passwort." }));
    } catch (error) {
      if (!error?.cancelled) showError(error);
      return;
    }
    toast("Konto gelöscht.");
    app.navigate("#/konten", { replace: true });
  });

  // A sync that is already running: follow it quietly and show the result when it ends.
  if (connection?.job && connection.job.status === "running") {
    followJob(connection.job, { quiet: true }).then(() => {
      if (view.isConnected) app.refresh();
    });
  }
  return null;
}
