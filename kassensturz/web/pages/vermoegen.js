// Vermögen: net worth today and over the last 12 months, composition, accounts, depot, emergency fund.

import { api } from "../lib/api.js";
import { lineChart, meter, segmentedBar, seriesColor, tableView } from "../lib/charts.js";
import { $, emptyState, html, icon, mount, skeleton } from "../lib/dom.js";
import { dateDE, dateShort, eur, eurParts, isoDate, monthLabel, MONTHS, parseISO, pct } from "../lib/format.js";

export const css = true;

// Fixed order of account types: decides the composition order and each type's series color.
const TYPE_ORDER = ["giro", "savings", "depot", "cash", "other", "credit"];
const ACCOUNT_ICON = { depot: "wealth", credit: "card", savings: "landmark", cash: "banknote" };
const quantityFormat = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 4 });

const typeRank = (type) => {
  const i = TYPE_ORDER.indexOf(type);
  return i < 0 ? TYPE_ORDER.length : i;
};
const accountIcon = (a) => ACCOUNT_ICON[a.type] || (a.shared ? "shared" : "bank");
const signClass = (cents) => (cents > 0 ? "pos" : cents < 0 ? "neg" : "");

function monthsText(value) {
  const text = value.toLocaleString("de-DE", { maximumFractionDigits: 1 });
  return `${text} ${value === 1 ? "Monat" : "Monate"}`;
}

function signedPct(value) {
  if (value === null || !Number.isFinite(value)) return "–";
  return `${value > 0 ? "+" : value < 0 ? "−" : ""}${pct(Math.abs(value), 1)}`;
}

// ---------------------------------------------------------------------------- cards

function heroCard(data) {
  const [whole, cents] = eurParts(data.total);
  const first = data.history[0];
  // The server compares only accounts that existed back then: a newly added account is no gain.
  const sinceStart = data.history.length > 1 ? (data.change_since_start ?? data.total - first.value) : null;
  return html`<section class="card wl-hero">
    <span class="hero-label">Gesamtvermögen</span>
    <div class="hero-value num ${data.total < 0 ? "neg" : ""}">${whole}<span class="cents">${cents}</span></div>
    <div class="wl-changes">
      ${data.change_30 !== null && data.change_30 !== undefined
        ? html`<span><b class="num ${signClass(data.change_30)}">${eur(data.change_30, { sign: true })}</b> in 30 Tagen</span>`
        : html`<span class="faint">Noch kein Vergleich zum Vormonat</span>`}
      ${sinceStart !== null ? html`<span><b class="num ${signClass(sinceStart)}">${eur(sinceStart, { sign: true })}</b> seit Ende ${MONTHS[parseISO(first.date).getMonth()]} ${parseISO(first.date).getFullYear()}</span>` : ""}
    </div>
    <div class="mt-3">
      <div class="row between wrap" style="gap:4px 10px"><h3>Verlauf</h3><span class="small faint">Stand am Monatsende</span></div>
      ${data.history.length > 1
        ? html`<div id="wealth-chart" class="mt-1"></div>
          ${tableView(["Monat", "Vermögen"], data.history.map((h) => [pointTitle(h), eur(h.value)]), [1])}`
        : html`<p class="small muted mt-1">Für einen Verlauf braucht es Kontostände aus mindestens zwei Monaten.</p>`}
    </div>
  </section>`;
}

function pointTitle(point) {
  if (point.date === isoDate(new Date())) return `Heute, ${dateDE(point.date)}`;
  return `Ende ${monthLabel(point.date.slice(0, 7))}`;
}

function compositionCard(groups) {
  const assets = groups.filter((g) => g.total > 0).sort((a, b) => typeRank(a.type) - typeRank(b.type));
  const debts = groups.filter((g) => g.total < 0).sort((a, b) => typeRank(a.type) - typeRank(b.type));
  const assetSum = assets.reduce((s, g) => s + g.total, 0);
  const total = groups.reduce((s, g) => s + g.total, 0);
  const parts = assets.map((g) => ({ name: g.label, value: g.total, color: seriesColor(typeRank(g.type)) }));
  return html`<section class="card wl-comp">
    <div class="card-head"><h2>Zusammensetzung</h2></div>
    ${parts.length ? segmentedBar(parts) : html`<p class="small muted">Kein Guthaben vorhanden.</p>`}
    <table class="data mt-2 wl-balance">
      <tbody>
        <tr><td>Guthaben und Depots</td><td class="r">${eur(assetSum)}</td></tr>
        ${debts.map((g) => html`<tr><td>${g.label}<span class="faint"> · offener Betrag</span></td><td class="r neg">${eur(g.total)}</td></tr>`)}
        <tr class="wl-sum"><th>Vermögen</th><th class="r">${eur(total)}</th></tr>
      </tbody>
    </table>
    ${debts.length ? html`<p class="tiny faint mt-1" style="margin-bottom:0">Schulden wie offene Kreditkartenbeträge ziehe ich vom Guthaben ab.</p>` : ""}
  </section>`;
}

function accountItem(a) {
  const institution = a.institution && !a.name.toLowerCase().includes(a.institution.toLowerCase()) ? a.institution : "";
  const meta = [institution, a.balance_date ? `Stand ${dateShort(a.balance_date)}` : "ohne Kontostand"].filter(Boolean).join(" · ");
  const inner = html`
    <span class="avatar sm">${icon(accountIcon(a))}</span>
    <span class="body">
      <span class="title">${a.name}</span>
      <span class="wl-meta">${a.shared ? html`<span class="badge info">${icon("shared")} Gemeinschaftskonto</span>` : ""}<span>${meta}</span></span>
    </span>
    <span class="end"><span class="amount ${(a.balance_cents || 0) < 0 ? "neg" : ""}">${eur(a.balance_cents)}</span></span>`;
  if (a.type === "depot") return html`<div class="item">${inner}</div>`;
  return html`<a class="item" href="#/buchungen?account=${a.id}">${inner}</a>`;
}

function accountsCard(groups) {
  const sorted = [...groups].sort((a, b) => typeRank(a.type) - typeRank(b.type));
  return html`<section class="card tight wl-accounts">
    <div class="card-head"><h2>Konten</h2><a class="link" href="#/mehr/konten">Verwalten</a></div>
    ${sorted.map((g) => html`<div class="wl-group"><span>${g.label}</span><span class="num">${eur(g.total)}</span></div>
      <div class="list">${g.accounts.map(accountItem)}</div>`)}
    <p class="tiny faint wl-foot">Welche Konten zum Vermögen zählen, stellst du unter Mehr → Konten ein.</p>
  </section>`;
}

function positionsCard(positions) {
  if (!positions.length) return "";
  const multi = new Set(positions.map((p) => p.account_id)).size > 1;
  const rows = positions.map((p) => {
    const gain = p.cost_cents !== null && p.cost_cents !== undefined ? p.value_cents - p.cost_cents : null;
    const gainPct = gain !== null && p.cost_cents > 0 ? (gain / p.cost_cents) * 100 : null;
    return { ...p, gain, gainPct, price_cents: p.price !== null && p.price !== undefined ? Math.round(p.price * 100) : null };
  });
  const value = rows.reduce((s, r) => s + r.value_cents, 0);
  const known = rows.filter((r) => r.gain !== null);
  const gain = known.reduce((s, r) => s + r.gain, 0);
  const cost = known.reduce((s, r) => s + r.cost_cents, 0);
  const gainPct = cost > 0 ? (gain / cost) * 100 : null;
  const gainText = (r) => (r.gain === null ? "–" : `${eur(r.gain, { sign: true })}`);

  return html`<section class="card tight wl-positions">
    <div class="card-head"><h2>Depot</h2><span class="small muted">${rows.length} ${rows.length === 1 ? "Position" : "Positionen"}</span></div>
    <div class="list wl-pos-list">${rows.map((r) => html`<div class="item">
      <span class="body">
        <span class="title">${r.name}</span>
        <span class="meta mono">${r.isin}${multi ? ` · ${r.account_name}` : ""}</span>
        <span class="meta num">${quantityFormat.format(r.quantity)} Stück × ${eur(r.price_cents)}</span>
      </span>
      <span class="end">
        <span class="amount">${eur(r.value_cents)}</span>
        <span class="small num ${signClass(r.gain || 0)}">${gainText(r)}</span>
        <span class="tiny num ${signClass(r.gain || 0)}">${signedPct(r.gainPct)}</span>
      </span>
    </div>`)}</div>
    <div class="wl-pos-table">
      <table class="data">
        <thead><tr><th>Name</th><th class="r">Stück</th><th class="r">Kurs</th><th class="r">Wert</th><th class="r">Gewinn/Verlust</th></tr></thead>
        <tbody>${rows.map((r) => html`<tr>
          <td><div class="wl-pos-name">${r.name}</div><div class="tiny faint mono">${r.isin}${multi ? ` · ${r.account_name}` : ""}</div></td>
          <td class="r">${quantityFormat.format(r.quantity)}</td>
          <td class="r">${eur(r.price_cents)}</td>
          <td class="r"><b>${eur(r.value_cents)}</b></td>
          <td class="r"><span class="${signClass(r.gain || 0)}">${gainText(r)}</span><div class="tiny ${signClass(r.gain || 0)}">${signedPct(r.gainPct)}</div></td>
        </tr>`)}</tbody>
      </table>
    </div>
    <div class="wl-pos-total">
      <span class="muted">Depotwert</span><b class="num">${eur(value)}</b>
      ${known.length ? html`<span class="muted">Gewinn/Verlust</span><b class="num ${signClass(gain)}">${eur(gain, { sign: true })} <span class="small">(${signedPct(gainPct)})</span></b>` : ""}
    </div>
  </section>`;
}

function emergencyCard(e) {
  const header = (badge) => html`<div class="card-head"><h2>${icon("shield")} Notgroschen</h2>${badge}</div>`;
  const link = html`<a class="small wl-em-link" href="#/mehr/einstellungen">${icon("settings")} Ziel ändern (aktuell ${monthsText(e.target_months)})</a>`;
  if (e.months === null || e.months === undefined) {
    return html`<section class="card wl-emergency">${header("")}
      <p class="muted">Sobald Ausgaben aus mindestens einem ganzen Monat da sind, rechne ich aus, wie lange deine Rücklagen reichen.</p>
      ${link}</section>`;
  }
  const target = e.target_months || 0;
  const reached = e.months >= target;
  const state = reached ? "ok" : e.months >= 1 ? "warn" : "over";
  const badge = reached
    ? html`<span class="badge good">${icon("check")} Ziel erreicht</span>`
    : e.months >= 1
      ? html`<span class="badge warn">${icon("alert")} unter dem Ziel</span>`
      : html`<span class="badge alert">${icon("alert")} unter 1 Monat</span>`;
  const goal = target * e.monthly_expenses;
  const diff = e.reserves - goal;
  return html`<section class="card wl-emergency">
    ${header(badge)}
    <p class="wl-em-lead">Deine Rücklagen decken <b>${monthsText(e.months)}</b> deiner üblichen Ausgaben.</p>
    ${meter(target > 0 ? Math.min(1, e.months / target) : 1, state)}
    <div class="row between tiny faint mt-1"><span>0</span><span>Ziel: ${monthsText(target)}</span></div>
    <p class="small mt-2" style="margin-bottom:0">${reached
      ? html`Du hast <b class="num">${eur(diff)}</b> mehr als dein Ziel von ${eur(goal, { round: true })}.`
      : html`Bis zum Ziel von ${eur(goal, { round: true })} fehlen noch <b class="num">${eur(-diff)}</b>.`}</p>
    <table class="data mt-2 wl-em-table"><tbody>
      <tr><td>Rücklagen<div class="tiny faint">Giro-, Spar- und Bargeldkonten, abzüglich offener Kreditkartenbeträge</div></td><td class="r">${eur(e.reserves)}</td></tr>
      <tr><td>Ausgaben pro Monat<div class="tiny faint">${(e.basis_months ?? 6) === 1 ? "Der letzte abgeschlossene Monat" : `Durchschnitt der letzten ${e.basis_months ?? 6} abgeschlossenen Monate`}</div></td><td class="r">${eur(e.monthly_expenses)}</td></tr>
      <tr class="wl-sum"><th>Reicht für</th><th class="r">${monthsText(e.months)}</th></tr>
    </tbody></table>
    <p class="tiny faint mt-1">Depots zählen nicht mit, weil sich Kurse schnell ändern und Verkäufe dauern.</p>
    ${link}
  </section>`;
}

// ---------------------------------------------------------------------------- page

export async function render(view) {
  mount(view, skeleton(4));
  const data = await api.get("/api/wealth");
  const accountCount = data.groups.reduce((s, g) => s + g.accounts.length, 0);
  const latest = data.groups.flatMap((g) => g.accounts.map((a) => a.balance_date)).filter(Boolean).sort().pop();

  if (!accountCount) {
    mount(view, html`
      <div class="page-head"><div><h1>Vermögen</h1><div class="sub">Noch keine Konten</div></div></div>
      <section class="card wl-empty">${emptyState(
        "wealth",
        "Noch keine Konten",
        "Sobald du Konten verbindest oder Umsätze importierst, siehst du hier dein Vermögen, wie es sich entwickelt und wie lange deine Rücklagen reichen.",
        html`<a class="btn primary" href="#/mehr/verbindungen">${icon("bank")} Konten verbinden</a>`,
      )}</section>`);
    return null;
  }

  mount(view, html`
    <div class="page-head">
      <div><h1>Vermögen</h1><div class="sub">${accountCount} ${accountCount === 1 ? "Konto" : "Konten"}${latest ? ` · Stand ${dateDE(latest)}` : ""}</div></div>
      <div class="actions wl-head-actions"><a class="btn" href="#/mehr/konten">${icon("settings")} Konten verwalten</a></div>
    </div>
    <div class="wl-grid">
      <div class="wl-col">
        ${heroCard(data)}
        ${accountsCard(data.groups)}
      </div>
      <div class="wl-col">
        ${compositionCard(data.groups)}
        ${emergencyCard(data.emergency)}
        ${positionsCard(data.positions)}
      </div>
    </div>`);

  const chart = $("#wealth-chart", view);
  if (chart) {
    lineChart(chart, {
      points: data.history.map((h) => ({ x: h.date, y: h.value, title: pointTitle(h), label: "Vermögen" })),
      height: 190,
      zero: false,
      xLabel: (p) => monthLabel(p.x.slice(0, 7), true),
    });
  }
  return null;
}
