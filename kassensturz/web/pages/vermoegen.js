// Konten `#/konten` (design-spec §5.11): „Was habe ich wo – und ist alles verbunden?"
//
// Data: GET /api/wealth (Vermögen, Verlauf, Notgroschen, Kapitalerträge), GET /api/accounts (every
// account, also hidden ones, so nothing becomes unreachable), GET /api/goals?archived=all (Sparziele)
// and GET /api/connections (counts and the attention rows). Order on the phone: attention rows,
// hero, chart, Wallet, Konto verbinden / Bankverbindungen, Sparziele, Rücklagen. At >= 1200 px two
// columns (§2.7): hero, chart, Wallet | Sparziele, Rücklagen, Verbindungen.
//
// Read-only: nothing here moves money. The only writes happen in the goal sheet (ziele.js).
// Account and connection names come from the bank: they are shown as data (row titles, strip names),
// never inside a sentence.

import { api } from "../lib/api.js";
import { lineChart, meter, tableView } from "../lib/charts.js";
import {
  avatar, busy, emptyState, GLYPH, group, groupHead, hero, html, icon, iconTile, mount, on, pageHeader, row, section, sheet, showError, skeleton, tag, toast,
} from "../lib/dom.js";
import { ACCOUNT_TYPES, agoShort, dateShortDE, eur, eurWhole, isoDate, monthShortDE, parseEuro, relDay, todayISO } from "../lib/format.js";
import { attentionRows, needsAttention } from "../lib/shared.js";
import { goalRow, openGoalSheet } from "./ziele.js";

export const css = "vermoegen";
export const shell = 2;

// ---------------------------------------------------------------------------- shared with konto.js and ziele.js

export const isCents = (value) => typeof value === "number" && Number.isFinite(value);
export const idOk = (value) => /^\d{1,9}$/.test(String(value ?? ""));
export const list = (value) => (Array.isArray(value) ? value : []);
const flag = (value) => value === true || value === 1;

const ACCOUNT_GLYPH = { giro: "bank", credit: "card", savings: "piggy", depot: "trend", cash: "banknote", other: "wallet" };
const ACCOUNT_COLOR = { credit: "var(--acct-card)", savings: "var(--acct-savings)", depot: "var(--acct-depot)" };

/** Wallet colour per account type (§4.20); the joint account gets its own blue. */
export function accountColor(a) {
  if (a.type === "giro") return flag(a.shared) ? "var(--acct-shared)" : "var(--acct-giro)";
  return ACCOUNT_COLOR[a.type] || "var(--acct-cash)";
}

export function accountGlyph(a) {
  return flag(a.shared) ? "shared" : ACCOUNT_GLYPH[a.type] || "wallet";
}

export function typeLabel(a) {
  return flag(a.shared) ? "Gemeinschaftskonto" : ACCOUNT_TYPES[a.type] || "Konto";
}

/** UTC timestamp → local „YYYY-MM-DD" (null when unreadable). */
export function localDay(isoUtc) {
  const text = String(isoUtc || "");
  if (!text) return null;
  const date = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(text) ? text : `${text}Z`);
  return Number.isNaN(date.getTime()) ? null : isoDate(date);
}

/**
 * The state line of a strip or card: a connection problem (shown with a triangle), else
 * „{Kontoart} · vor 2 Std." / „Kreditkarte · offen" / „Sparkonto · Stand heute" (accounts without a
 * connection: their balance is as old as the last import or entry).
 */
export function accountState(a) {
  if (a.connection_status === "needs_login") return { problem: "Freigabe nötig" };
  if (a.connection_status === "error") return { problem: "Abruf fehlgeschlagen" };
  const parts = [typeLabel(a)];
  // Sample accounts never sync (W18): „Girokonto · Beispiel" instead of a sync time that looks live.
  if (flag(a.demo) || a.connection_type === "demo") parts.push("Beispiel");
  else if (a.type === "credit" && isCents(a.balance_cents) && a.balance_cents < 0) parts.push("offen");
  else if (a.manual || !a.connection_id) parts.push(a.balance_date ? `Stand ${relDay(a.balance_date)}` : "von Hand");
  else if (a.connection_last_sync_at) parts.push(agoShort(a.connection_last_sync_at));
  return { text: parts.join(" · ") };
}

/** „1.240,00" in an amount field, the same look amountInput() starts with. */
export function formatEuroInput(input, cents) {
  input.value = (Math.abs(cents) / 100).toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

/** An amount typed as „1200" or „1200,5" reads „1.200,00" once the field is left. */
export function euroField(input) {
  if (!input) return;
  input.addEventListener("blur", () => {
    const value = parseEuro(input.value);
    if (value !== null && input.value.trim()) formatEuroInput(input, value);
  });
}

/** „3,9 Monate", „1 Monat"; never „-0 Monate" (QA-08: a value at or below zero reads „0 Monate"). */
export function monthsText(value) {
  const n = Number(value) > 0 ? Number(value) : 0;
  const text = n.toLocaleString("de-DE", { maximumFractionDigits: 1 });
  return `${text} ${n === 1 ? "Monat" : "Monate"}`;
}

/** Error card with „Erneut versuchen" (data-retry). */
export function errorCard(title, error) {
  const text = typeof error?.message === "string" && error.status !== undefined && error.message ? error.message : "Bitte versuch es gleich noch einmal.";
  return html`<div class="card kt-error" role="alert">
    <p class="kt-error-title">${title}</p>
    <p class="kt-error-text">${text}</p>
    <button type="button" class="btn small" data-retry>${icon("refresh", { size: 16 })}Erneut versuchen</button>
  </div>`;
}

// ---------------------------------------------------------------------------- hero and chart

/** „Heute", else the point's day („2. Nov.", „2. Dez. 2025"): the history is sampled on today's day of month (B14). */
function pointTitle(point) {
  if (point.date === todayISO()) return "Heute";
  return dateShortDE(point.date);
}

/** „heute", „Jan.", „Juli", „Sept." (D16: the short month of the Verlauf); another year adds „25". */
function axisLabel(point) {
  if (point.x === todayISO()) return "heute";
  const text = monthShortDE(point.x);
  const year = Number(String(point.x).slice(0, 4));
  return year !== new Date().getFullYear() ? `${text} ${String(year).slice(2)}` : text;
}

/**
 * The hero change matches the chart's last segment (W17): history[-1] (today) minus history[-2] (the same
 * day a month earlier, B14) „seit {Datum}"; with fewer than two points the server's 30-day change.
 */
function heroDelta(w, points) {
  if (points.length >= 2) {
    const before = points[points.length - 2];
    const change = points[points.length - 1].value - before.value;
    const since = `seit ${dateShortDE(before.date)}`;
    if (change > 0) return { dir: "up", good: true, text: `${eur(change)} ${since}` };
    if (change < 0) return { dir: "down", good: null, text: `${eur(-change)} ${since}` };
    return { dir: "flat", good: null, text: `Unverändert ${since}` };
  }
  const change = isCents(w.change_30) ? w.change_30 : null;
  if (change === null) return undefined;
  if (change > 0) return { dir: "up", good: true, text: `${eur(change)} in 30 Tagen` };
  if (change < 0) return { dir: "down", good: null, text: `${eur(-change)} in 30 Tagen` };
  return { dir: "flat", good: null, text: "Unverändert in 30 Tagen" };
}

/** „Depotwert vom 1. Mai." when a counted depot's value is older than 7 days (W30: CSV depots). */
function depotStamp(accounts) {
  const weekAgo = new Date();
  weekAgo.setDate(weekAgo.getDate() - 7);
  const limit = isoDate(weekAgo);
  const old = accounts
    .filter((a) => a.type === "depot" && !flag(a.hidden) && flag(a.include_networth) && /^\d{4}-\d{2}-\d{2}/.test(String(a.balance_date || "")))
    .map((a) => String(a.balance_date).slice(0, 10))
    .filter((day) => day < limit)
    .sort();
  const day = old.length ? dateShortDE(old[0]) : "";
  return day ? `Depotwert vom ${day}${day.endsWith(".") ? "" : "."}` : "";
}

/**
 * ST-22: the household's Vermögen includes the joint account – said in the hero's own words, like the Übersicht
 * (D17): „Das Gemeinschaftskonto (3.128 €) zählt mit." "" when no shared account counts.
 */
export function sharedNote(accounts) {
  const shared = list(accounts).filter((a) => a && flag(a.shared) && !flag(a.hidden) && flag(a.include_networth) && isCents(a.balance_cents));
  if (!shared.length) return "";
  const sum = shared.reduce((total, a) => total + a.balance_cents, 0);
  return shared.length === 1
    ? `Das Gemeinschaftskonto (${eurWhole(sum)}) zählt mit.`
    : `Die ${shared.length} Gemeinschaftskonten (${eurWhole(sum)}) zählen mit.`;
}

function heroBlock(w, points, accounts) {
  const stamp = depotStamp(accounts);
  const shared = sharedNote(accounts);
  return hero({
    label: "Vermögen",
    cents: isCents(w.total) ? w.total : 0,
    size: "md",
    delta: heroDelta(w, points),
    explain: `Alles, was du hast: Konten, Tagesgeld und Depot, minus offene Kreditkarte.${shared ? ` ${shared}` : ""}${stamp ? ` ${stamp}` : ""}`,
  });
}

function historyPoints(w) {
  return list(w.history).filter((h) => h && /^\d{4}-\d{2}-\d{2}$/.test(h.date || "") && isCents(h.value));
}

function chartCard(points) {
  if (points.length < 2) return "";
  // „Verlauf · letzte 12 Monate" (D16): the hero right above already says „Vermögen".
  const sub = points.length >= 12 ? "letzte 12 Monate" : `seit ${pointTitle(points[0])}`;
  return html`<div class="card kt-chart-card"><figure class="chart-card">
    <figcaption><span class="chart-title">Verlauf</span><span class="chart-sub">${sub}</span></figcaption>
    <div class="chart" data-kt-chart></div>
    ${tableView(["Stand", "Vermögen"], points.map((p) => [pointTitle(p), eur(p.value)]), [1])}
  </figure></div>`;
}

function drawChart(view, points) {
  const host = view.querySelector("[data-kt-chart]");
  if (!host || points.length < 2) return;
  const first = points[0];
  const last = points[points.length - 1];
  const diff = last.value - first.value;
  const compare = diff === 0 ? `genauso viel wie am ${pointTitle(first)}` : `${eurWhole(Math.abs(diff))} ${diff > 0 ? "mehr" : "weniger"} als am ${pointTitle(first)}`;
  lineChart(host, {
    points: points.map((p) => ({ x: p.date, y: p.value, title: pointTitle(p) })),
    height: 140,
    axis: "right",
    markers: [{ index: points.length - 1 }],
    format: (v) => eurWhole(v),
    xLabel: axisLabel,
    ariaLabel: `Vermögen ${last.date === todayISO() ? "heute" : pointTitle(last)} ${eurWhole(last.value)}, ${compare}.`,
  });
}

// ---------------------------------------------------------------------------- Wallet (§4.20)

function strip(a, index) {
  const state = accountState(a);
  // The list item wraps the link, so the strip keeps its link role (W12).
  return html`<div class="wallet-item" role="listitem" style="z-index: ${index + 1}"><a class="wallet-strip" href="#/konten/${Number(a.id)}" style="--acct: ${accountColor(a)}">
    <span class="ws-top">${icon(accountGlyph(a))}<span class="ws-name">${a.name || "Konto"}</span><span class="ws-balance">${eur(a.balance_cents)}</span></span>
    <span class="ws-sub">${state.problem
      ? html`${icon("triangle", { size: 13, cls: "warn-glyph" })}<span>${state.problem}</span>`
      : html`<span class="ws-sub-text">${state.text}</span>`}</span>
  </a></div>`;
}

function bucket(title, accounts, total) {
  if (!accounts.length) return "";
  const sum = accounts.reduce((s, a) => s + (isCents(a.balance_cents) ? a.balance_cents : 0), 0);
  return html`${groupHead(title, { end: eur(sum), cls: "kt-bucket-head" })}
    <div class="wallet" role="list" aria-label="${title}">${accounts.slice(0, 6).map(strip)}</div>
    ${accounts.length > 6 ? html`<div class="kt-more">${group([row({ title: `Alle ${total} Konten`, href: "#/einstellungen/konten", kind: "setting" })])}</div>` : ""}`;
}

/** Hidden accounts and those that count nowhere: plain rows, so their settings stay reachable. */
function otherAccounts(items) {
  if (!items.length) return "";
  return html`${groupHead("Weitere Konten")}
    ${group(items.map((a) => row({
      lead: iconTile(accountGlyph(a)),
      title: a.name || "Konto",
      meta: flag(a.hidden) ? "Ausgeblendet" : "Zählt nirgends mit",
      amount: eur(a.balance_cents),
      amountTone: "muted",
      href: `#/konten/${Number(a.id)}`,
      kind: "setting",
      cls: "kt-other acct-row",
    })), { cls: "kt-others" })}`;
}

function walletBlock(accounts) {
  const visible = accounts.filter((a) => !flag(a.hidden));
  const daily = visible.filter((a) => flag(a.include_liquid));
  const reserves = visible.filter((a) => !flag(a.include_liquid) && flag(a.include_networth));
  const others = accounts.filter((a) => flag(a.hidden) || (!flag(a.include_liquid) && !flag(a.include_networth)));
  return html`<div class="kt-wallet">
    ${bucket("Alltagskonten", daily, visible.length)}
    ${bucket("Rücklagen & Depots", reserves, visible.length)}
    ${otherAccounts(others)}
    <p class="section-foot kt-wallet-foot">Geld, das zwischen deinen Konten wandert, zählt weder als Ausgabe noch als Einnahme.</p>
  </div>`;
}

// ---------------------------------------------------------------------------- Konto verbinden / Bankverbindungen

function connectionsGroup(connections, failed) {
  const real = connections.filter((c) => c && idOk(c.id));
  const login = real.filter((c) => c.status_kind === "auth_needed").length;
  const broken = real.filter((c) => c.status_kind === "error").length;
  const setup = real.filter((c) => c.status_kind === "setup").length;
  let meta = "";
  let value = "";
  if (failed) value = "";
  else if (login) meta = tag("warning", `${login} Freigabe nötig`);
  else if (broken) meta = tag("warning", broken === 1 ? "1 Abruf fehlgeschlagen" : `${broken} Abrufe fehlgeschlagen`);
  else if (setup) meta = tag("warning", "Einrichtung fehlt");
  else value = real.length ? `${real.length} aktiv` : "Noch keine";
  return section({
    cls: "kt-conn",
    body: group([
      row({ lead: iconTile("plus", { tint: true }), title: "Konto verbinden", href: "#/konten/verbinden", kind: "setting", chevron: false, cls: "kt-connect" }),
      row({ lead: iconTile(GLYPH.connections), title: "Bankverbindungen", meta: meta || undefined, value, href: "#/konten/verbindungen", kind: "setting" }),
    ]),
  });
}

// ---------------------------------------------------------------------------- Sparziele

function goalsSection(goals, failed) {
  const active = goals.filter((g) => !g.archived);
  const archived = goals.filter((g) => g.archived);
  let rows;
  if (failed) {
    rows = [html`<div class="item no-lead kt-goals-error"><span class="body"><span class="title">Die Sparziele konnten nicht geladen werden.</span></span>
      <button type="button" class="btn small" data-retry>Erneut versuchen</button></div>`];
  } else if (active.length) {
    rows = active.map(goalRow);
  } else {
    rows = [html`<div class="item no-lead kt-goal-empty"><span class="body"><span class="meta wrap">Spar auf etwas hin – Urlaub, Umzug, neues Rad. Kassensturz zeigt dir, wie viel du pro Monat zurücklegen musst.</span></span>
      <button type="button" class="btn small" data-goal-new>Sparziel anlegen</button></div>`];
  }
  if (archived.length) {
    rows.push(row({ lead: iconTile("check"), title: "Archiviert", value: String(archived.length), action: "kt-archived", kind: "setting" }));
  }
  return html`<section class="section kt-goals" aria-labelledby="kt-goals-title">
    <div class="section-head"><h2 id="kt-goals-title">Sparziele</h2>
      <button type="button" class="section-link kt-new" data-goal-new aria-label="Neu: Sparziel">${icon("plus", { size: 17, stroke: 2.2 })}<span>Neu</span></button></div>
    ${group(rows, { cls: "kt-goal-list" })}
    ${active.length && active.some((g) => g.deadline_month && g.status !== "done") ? html`<p class="section-foot">Der Strich zeigt, wo du heute stehen solltest.</p>` : ""}
  </section>`;
}

function openArchived(goals) {
  const items = goals.filter((g) => g.archived && idOk(g.id));
  sheet("Archivierte Sparziele", html`
    <p class="sheet-sub">Erreichte Ziele, die du weggelegt hast. Tippe eins an, um es anzusehen oder zurückzuholen.</p>
    ${group(items.map((g) => row({
      lead: avatar("", g.icon || "target"),
      title: g.name || "Sparziel",
      meta: `${eurWhole(g.saved)} von ${eurWhole(g.target)}`,
      href: `#/konten/ziel/${Number(g.id)}`,
    })))}`, { detent: "auto", className: "kt-sheet" });
}

// ---------------------------------------------------------------------------- Rücklagen

function emergencyRow(e) {
  const months = isCents(e?.months) ? e.months : null;
  const target = isCents(e?.target_months) && e.target_months > 0 ? e.target_months : 0;
  if (months === null) {
    return html`<div class="item no-lead kt-reserve"><span class="body">
      <span class="kt-head"><span class="title">Notgroschen</span></span>
      <span class="meta wrap">Sobald es Ausgaben aus einem ganzen Monat gibt, rechnet Kassensturz aus, wie lange deine Rücklagen reichen.</span>
    </span></div>`;
  }
  const reserves = isCents(e.reserves) ? e.reserves : 0;
  // In the minus there is no Notgroschen (QA-08): a critical tag and one plain sentence, never „-0 Monate".
  if (reserves <= 0 || months <= 0) {
    return html`<div class="item no-lead kt-reserve kt-reserve-minus"><span class="body">
      <span class="kt-head"><span class="title">Notgroschen</span>${tag("critical", "reicht nicht")}</span>
      <span class="meta wrap">Deine Konten sind im Minus – es gibt keinen Notgroschen.</span>
    </span></div>`;
  }
  const enough = target ? months >= target : true;
  const meta = `${eurWhole(reserves)} decken ${monthsText(months)} deiner üblichen Ausgaben${target ? ` · Ziel ${monthsText(target)}` : ""}`;
  return html`<div class="item no-lead kt-reserve"><span class="body">
    <span class="kt-head"><span class="title">Notgroschen</span>${tag(enough ? "good" : "warning", `reicht ${monthsText(months)}`)}</span>
    ${target ? meter(Math.min(1, months / target), enough ? "ok" : "warn", null, { hidden: true }) : ""}
    <span class="meta wrap">${meta}</span>
  </span></div>`;
}

function capitalRow(w) {
  const ytd = isCents(w.capital_income_ytd) ? w.capital_income_ytd : 0;
  const allowance = isCents(w.saver_allowance) && w.saver_allowance > 0 ? w.saver_allowance : 0;
  const year = Number.isInteger(w.capital_income_year) ? w.capital_income_year : new Date().getFullYear();
  const over = allowance > 0 && ytd > allowance;
  return html`<div class="item no-lead kt-reserve"><span class="body">
    <span class="kt-head"><span class="title">Kapitalerträge ${year}</span>${over ? tag("warning", "über dem Sparer-Pauschbetrag") : html`<span class="kt-head-value">${eurWhole(ytd)}</span>`}</span>
    ${allowance ? meter(Math.max(0, ytd) / allowance, "neutral", null, { hidden: true }) : ""}
    <span class="meta wrap">${allowance ? `${eurWhole(ytd)} von ${eurWhole(allowance)} steuerfrei (Sparer-Pauschbetrag)` : `${eurWhole(ytd)} Zinsen und Dividenden`}</span>
    ${allowance ? html`<span class="meta wrap kt-capital-note">Ohne Gewinne aus Verkäufen und ohne Vorabpauschale. Ausschüttungen von Aktienfonds zählen nur zu 70 %.</span>` : ""}
  </span></div>`;
}

function reservesSection(w) {
  return html`<section class="section kt-reserves" aria-labelledby="kt-reserves-title">
    <div class="section-head"><h2 id="kt-reserves-title">Rücklagen</h2></div>
    ${group([emergencyRow(w.emergency), capitalRow(w)])}
    <p class="section-foot">Der Notgroschen zeigt, wie viele Monate deine Alltagskonten und Rücklagen deine üblichen Ausgaben decken.
      Ziel und Sparer-Pauschbetrag stellst du unter <a href="#/einstellungen/berechnung">Einstellungen <span aria-hidden="true">›</span> Berechnung</a> ein.</p>
  </section>`;
}

// ---------------------------------------------------------------------------- states

function emptyBlock(state) {
  const action = state.test_instance
    ? html`<button type="button" class="btn primary" data-demo>Erst mit Beispieldaten ansehen</button>`
    : html`<a class="btn primary" href="#/konten/verbinden">Konto verbinden</a>
      <a class="btn plain" href="#/einstellungen/import">Oder eine CSV-Datei importieren</a>`;
  return html`<div class="kt-empty">${emptyState({
    icon: "wallet",
    title: "Noch keine Konten",
    text: state.test_instance
      ? "In der Testversion probierst du Kassensturz mit Beispieldaten aus. Bankverbindungen sind hier aus."
      : "Deine Bank verbindest du einmal am Mac – Kassensturz kann dort nur lesen. Trade Republic und andere Banken kommen per CSV-Datei dazu.",
    action,
  })}</div>`;
}

function subtitle(accounts, connections) {
  const n = accounts.filter((a) => !flag(a.hidden)).length;
  const c = connections.length;
  const parts = [`${n} ${n === 1 ? "Konto" : "Konten"}`];
  if (c) parts.push(`${c} ${c === 1 ? "Bankverbindung" : "Bankverbindungen"}`);
  return { key: "konten", explain: "Alle Konten, Depot und Sparziele – und was du insgesamt besitzt.", context: parts.join(" · ") };
}

// ---------------------------------------------------------------------------- render

export async function render(view, _route, app) {
  mount(view, skeleton("hero"));
  view.classList.add("kt-page");
  const settle = (promise) => promise.then((value) => ({ value }), (error) => ({ error }));
  let wealth;
  let accounts;
  const [goalsResult, connResult] = [settle(api.get("/api/goals?archived=all")), settle(api.get("/api/connections"))];
  try {
    [wealth, accounts] = await Promise.all([api.get("/api/wealth"), api.get("/api/accounts")]);
  } catch (error) {
    if (error?.cancelled) return null;
    mount(view, html`${pageHeader({ title: "Konten" })}
      ${errorCard("Die Konten konnten nicht geladen werden.", error)}`);
    on(view, "click", "[data-retry]", () => app.refresh());
    return null;
  }
  const [goalsOut, connOut] = await Promise.all([goalsResult, connResult]);
  if (goalsOut.error?.cancelled || connOut.error?.cancelled) return null;
  wealth = wealth && typeof wealth === "object" ? wealth : {};
  accounts = list(accounts).filter((a) => a && idOk(a.id));
  const goals = list(goalsOut.value).filter((g) => g && idOk(g.id) && isCents(g.target) && g.target > 0);
  const connections = list(connOut.value).filter((c) => c && idOk(c.id));
  // The gear dot counts every connection that needs the owner, like the attention rows below.
  const attention = connections.filter(needsAttention).length;

  const header = pageHeader({
    title: "Konten",
    subtitle: subtitle(accounts, connections),
    // No title-row plus: „Konto verbinden" is a row on the page (design-spec §2.2, W19).
    attention: connOut.error ? undefined : attention,
  });

  if (!accounts.length) {
    mount(view, html`${header}${attentionRows(connections)}${emptyBlock(app.state)}
      ${goals.length ? goalsSection(goals, Boolean(goalsOut.error)) : ""}`);
  } else {
    const points = historyPoints(wealth);
    mount(view, html`
      ${header}
      ${attentionRows(connections)}
      <div class="kt-grid">
        <div class="kt-main">
          ${heroBlock(wealth, points, accounts)}
          ${chartCard(points)}
          ${walletBlock(accounts)}
        </div>
        ${connectionsGroup(connections, Boolean(connOut.error))}
        ${goalsSection(goals, Boolean(goalsOut.error))}
        ${reservesSection(wealth)}
      </div>`);
    drawChart(view, points);
  }

  on(view, "click", "[data-retry]", () => app.refresh());
  on(view, "click", "[data-goal-new]", () => openGoalSheet(null, {
    onSaved: () => {
      toast("Sparziel angelegt.");
      app.refresh();
    },
  }));
  on(view, "click", "[data-action=kt-archived]", () => openArchived(goals));
  on(view, "click", "[data-demo]", (_e, button) => busy(button, async () => {
    try {
      await api.post("/api/demo/load");
      toast("Beispieldaten geladen.");
      await app.refresh();
    } catch (error) {
      if (!error?.cancelled) showError(error);
    }
  }));
  return null;
}
