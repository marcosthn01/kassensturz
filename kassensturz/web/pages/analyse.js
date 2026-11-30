// Analyse: Monatsbilanz, 12-Monats-Verlauf, Fixkosten vs. variabel, Ausgaben nach Bereichen und Einnahmen.
// Sub-route #/analyse/kategorie/:id shows one category or group: monthly columns, average, top merchants,
// recent bookings and a budget sheet. Month and account scope live in the URL (?month=YYYY-MM&accounts=).

import { api, qs } from "../lib/api.js";
import { columnChart, GROUP_COLORS, legend, meter, OTHER_COLOR, segmentedBar, seriesColor, tableView } from "../lib/charts.js";
import { $, avatar, busy, emptyState, formData, html, icon, mount, on, sheet, showError, skeleton, toast } from "../lib/dom.js";
import { centsToInput, currentMonth, dateShort, eur, isoDate, monthLabel, parseEuro, parseISO, pct, shiftMonth } from "../lib/format.js";
import { accounts, categories, openTransaction, txRow } from "../lib/shared.js";

export const css = true;

const SCOPES = [["", "Alle"], ["shared", "Gemeinsam"], ["private", "Privat"]];
const SCOPE_TEXT = { "": "Alle Konten", shared: "Nur Gemeinschaftskonten", private: "Nur private Konten" };
const MONTH_RE = /^\d{4}-(0[1-9]|1[0-2])$/;
const INCOME_COLOR = seriesColor(0);
const EXPENSE_COLOR = seriesColor(1);
const FIXED_COLOR = seriesColor(6);
const VARIABLE_COLOR = seriesColor(2);
const BOOKINGS_VISIBLE = 8;

// ---------------------------------------------------------------------------- helpers

function validMonth(value) {
  const now = currentMonth();
  if (!value || !MONTH_RE.test(value)) return now;
  return value > now ? now : value;
}

const validScope = (value) => (value === "shared" || value === "private" ? value : "");

/** End of the 12-month window that shows `month`. It stays at the current month while possible,
 *  so clicking through the columns does not shift the chart. */
function windowEnd(month) {
  const now = currentMonth();
  const end = shiftMonth(month, 11);
  return end < now ? end : now;
}

function monthRange(month) {
  const [y, m] = month.split("-").map(Number);
  return { start: `${month}-01`, end: isoDate(new Date(y, m, 0)) };
}

/** Query for links inside the analysis (month only when it is not the current one). */
const linkQuery = (state) => qs({ month: state.month === currentMonth() ? "" : state.month, accounts: state.scope });
const bookingsLink = (params) => `#/buchungen${qs(params)}`;
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

function diffPct(value, base) {
  if (!base || base <= 0) return null;
  // A month with only a refund has a negative total: that is at most "100 % unter Ø".
  return Math.round(((Math.max(0, value) - base) / base) * 100);
}

/** "29 % über Ø" – colored only when the gap is clear; the words always carry the meaning. */
function vsAverage(value, average, { higherIsGood = false, withAmount = false } = {}) {
  const diff = diffPct(value, average);
  if (diff === null) return "";
  const amount = withAmount ? ` (${eur(average, { round: true })})` : "";
  if (Math.abs(diff) < 3) return html`<span>wie im Ø${amount}</span>`;
  const good = diff > 0 === higherIsGood;
  const tone = Math.abs(diff) >= 10 ? (good ? "pos" : "neg") : "";
  return html`<span class="${tone}">${pct(Math.abs(diff))} ${diff > 0 ? "über" : "unter"} Ø</span>${amount}`;
}

/** Percentage text that never claims "0 %" for something that exists. */
function share(part, whole) {
  if (!whole || whole <= 0) return "–";
  const value = (Math.max(0, part) / whole) * 100;
  return value > 0 && value < 1 ? "unter 1 %" : pct(value);
}

/** Month labels for columnChart. The chart always labels the last column; when the label before it would
 *  collide, blank that one (or the last one if the other is the selected month). */
function chartLabels(element, months, selected) {
  const labels = months.map((m) => monthLabel(m, true));
  const n = labels.length;
  const innerW = Math.max(260, element.clientWidth || 320) - 58;
  const step = Math.ceil(n / Math.max(1, Math.floor(innerW / 44)));
  const rest = (n - 1) % step;
  if (rest !== 0 && rest * (innerW / n) < 40) {
    const before = n - 1 - rest;
    labels[before === selected ? n - 1 : before] = "";
  }
  return labels;
}

/** Workaround: ticks() in lib/charts.js may stop below the largest value, so the tallest columns reach above
 *  the plot (the SVG has overflow: visible). Reserve that much room above the chart so they never hit the
 *  legend or the card head. Mirrors ticks(min, max, 4) and the column chart's paddings (top 12, bottom 24). */
function reserveHeadroom(element, values, height) {
  const max = Math.max(0, ...values);
  const min = Math.min(0, ...values);
  const hi = max === min ? min + 100 : max;
  const rough = (hi - min) / 4;
  const power = Math.pow(10, Math.floor(Math.log10(Math.max(rough, 1e-9))));
  const unit = rough / power;
  const step = (unit <= 1 ? 1 : unit <= 2 ? 2 : unit <= 2.5 ? 2.5 : unit <= 5 ? 5 : 10) * power;
  const bottom = Math.round(Math.floor(min / step) * step);
  let top = bottom;
  for (let v = Math.floor(min / step) * step; v <= hi + step * 0.5; v += step) top = Math.round(v);
  const above = ((max - top) / (top - bottom || 1)) * (height - 36) - 12;
  element.style.marginTop = above > 0 ? `${Math.ceil(above) + 14}px` : "";
}

function kpi(label, value, hint = "", tone = "") {
  return html`<div class="kpi"><div class="label">${label}</div><div class="value num ${tone}">${value}</div>${hint ? html`<div class="hint">${hint}</div>` : ""}</div>`;
}

function toolbar(state, { firstMonth, hasShared }) {
  const now = currentMonth();
  const prev = shiftMonth(state.month, -1);
  const next = shiftMonth(state.month, 1);
  return html`<div class="an-toolbar">
    <div class="an-monthnav" role="group" aria-label="Monat wählen">
      <button type="button" class="btn ghost icon" data-an-month="${prev}" ${prev < firstMonth ? "disabled" : ""} aria-label="Vorheriger Monat">${icon("left")}</button>
      <div class="an-monthlabel">
        <b>${monthLabel(state.month)}</b>
        ${state.month === now ? html`<span class="tiny faint">läuft noch</span>` : html`<button type="button" class="linklike tiny" data-an-month="${now}">zum aktuellen Monat</button>`}
      </div>
      <button type="button" class="btn ghost icon" data-an-month="${next}" ${next > now ? "disabled" : ""} aria-label="Nächster Monat">${icon("right")}</button>
    </div>
    ${hasShared ? html`<div class="segmented an-scope" role="group" aria-label="Welche Konten">${SCOPES.map(([value, label]) => html`<button type="button" class="${state.scope === value ? "active" : ""}" data-an-scope="${value}" aria-pressed="${state.scope === value}">${label}</button>`)}</div>` : ""}
  </div>`;
}

/** Common wiring for month and scope controls; `select` reloads the page content. */
function wireControls(root, state, reload) {
  on(root, "click", "[data-an-month]", (_e, target) => {
    if (target.disabled) return;
    state.month = validMonth(target.dataset.anMonth);
    reload();
  });
  on(root, "click", "[data-an-scope]", (_e, target) => {
    const scope = validScope(target.dataset.anScope);
    if (scope === state.scope) return;
    state.scope = scope;
    reload();
  });
}

// ---------------------------------------------------------------------------- month view

function emptyMonth(state, report, before) {
  const text = before
    ? `Deine Buchungen beginnen im ${monthLabel(report.first_month)}.`
    : `In diesem Monat gibt es weder Einnahmen noch Ausgaben${state.scope ? " auf diesen Konten" : ""}.`;
  const action = before
    ? html`<button type="button" class="btn" data-an-month="${report.first_month}">Zum ${monthLabel(report.first_month)}</button>`
    : state.scope ? html`<button type="button" class="btn" data-an-scope="">Alle Konten zeigen</button>` : "";
  return html`<section class="card">${emptyState("chart", `Keine Buchungen im ${monthLabel(state.month)}`, text, action)}</section>`;
}

function summaryCard(state, r) {
  const running = state.month === currentMonth();
  const prev = r.previous;
  const prevNet = prev ? prev.income - prev.expenses - prev.saved : null;
  const compare = (value, average, previous, higherIsGood) => {
    if (average) return vsAverage(value, average, { higherIsGood, withAmount: true });
    if (previous !== null && previous !== undefined) return html`Vormonat ${eur(previous, { round: true })}`;
    return "noch kein Vergleich";
  };
  return html`<section class="card an-summary">
    <div class="card-head"><h2>${running ? "Bisher in diesem Monat" : "Monatsbilanz"}</h2>
      ${r.history_months ? html`<span class="small faint">Ø = ${r.history_months === 1 ? "Vormonat" : `letzte ${r.history_months} Monate`}</span>` : ""}</div>
    <div class="kpis">
      ${kpi("Eingenommen", eur(r.income), compare(r.income, r.avg_income, prev?.income, true), "pos")}
      ${kpi("Ausgegeben", eur(r.expenses), compare(r.expenses, r.avg_expenses, prev?.expenses, false))}
      ${kpi("Gespart", eur(r.saved), r.savings_rate === null ? "keine Einnahmen" : `Sparquote ${pct(r.savings_rate, 1)}`, r.saved < 0 ? "neg" : "")}
      ${kpi("Übrig", eur(r.net, { sign: true }), prevNet === null ? "nach Ausgaben und Sparen" : html`Vormonat ${eur(prevNet, { sign: true, round: true })}`, r.net > 0 ? "pos" : r.net < 0 ? "neg" : "")}
    </div>
  </section>`;
}

function trendCard(trend) {
  const rows = trend.map((t) => [monthLabel(t.month, true), eur(t.income, { round: true }), eur(t.expenses, { round: true }), eur(t.net, { sign: true, round: true })]);
  return html`<section class="card an-o1">
    <div class="card-head"><h2>Verlauf</h2><span class="small faint">${monthLabel(trend[0].month, true)} – ${monthLabel(trend[trend.length - 1].month, true)}</span></div>
    ${legend([{ name: "Einnahmen", color: INCOME_COLOR }, { name: "Ausgaben", color: EXPENSE_COLOR }])}
    <div class="an-chart" data-an-trend></div>
    <p class="tiny faint an-hint">Wähle einen Monat, um ihn anzusehen.</p>
    <div class="an-table">${tableView(["Monat", "Einnahmen", "Ausgaben", "Übrig"], rows, [1, 2, 3])}</div>
  </section>`;
}

function splitCard(r) {
  if (r.expenses <= 0) return "";
  const parts = [
    { name: "Fixkosten", value: r.fixed, color: FIXED_COLOR },
    { name: "Variable Ausgaben", value: r.variable, color: VARIABLE_COLOR },
  ];
  return html`<section class="card an-o2">
    <div class="card-head"><h2>Fix und variabel</h2><a class="link" href="#/vertraege">Verträge</a></div>
    <div class="an-split">
      <div><span class="small muted">Fixkosten</span><b class="num">${eur(r.fixed)}</b><span class="tiny faint">in diesem Monat gebucht</span></div>
      <div><span class="small muted">Variable Ausgaben</span><b class="num">${eur(r.variable)}</b><span class="tiny faint">Einkäufe, Essen, Freizeit</span></div>
    </div>
    ${segmentedBar(parts)}
  </section>`;
}

function groupPanel(state, g) {
  const range = monthRange(state.month);
  const categoryLink = (id) => (id ? `#/analyse/kategorie/${id}${linkQuery(state)}` : bookingsLink({ kind: "uncategorized", ...range }));
  const merchants = g.merchants.slice(0, 5);
  return html`<div class="an-panel-cols">
      <div>
        <div class="an-mini-title">Kategorien</div>
        ${g.categories.map((c) => html`<a class="an-subrow" href="${categoryLink(c.id)}"><span class="ellipsis">${c.name}${c.total < 0 ? html` <span class="tiny faint">mehr erstattet als ausgegeben</span>` : ""}</span><span class="num ${c.total < 0 ? "pos" : ""}">${c.total < 0 ? eur(-c.total, { sign: true }) : eur(c.total)}</span></a>`)}
      </div>
      <div>
        <div class="an-mini-title">Top-Händler</div>
        ${merchants.map((m) => m.name === "Unbekannt"
          ? html`<div class="an-subrow"><span class="ellipsis">${m.name}</span><span class="num">${eur(m.total)}</span></div>`
          : html`<a class="an-subrow" href="${bookingsLink({ q: m.name, account: state.scope, ...range })}"><span class="ellipsis">${m.name}</span><span class="num">${eur(m.total)}</span></a>`)}
      </div>
    </div>
    <div class="an-panel-foot">
      <span class="small muted">${g.average !== null ? html`Ø ${eur(g.average)} pro Monat` : ""}${g.average !== null && g.previous !== null ? " · " : ""}${g.previous !== null ? html`Vormonat ${eur(g.previous)}` : ""}</span>
      ${g.id
        ? html`<a class="btn small" href="#/analyse/kategorie/${g.id}${linkQuery(state)}">Verlauf und Details ${icon("right")}</a>`
        : html`<a class="btn small" href="${categoryLink(null)}">Buchungen ansehen ${icon("right")}</a>`}
    </div>`;
}

function groupRow(state, g, max, open) {
  const width = Math.max(0, Math.min(100, (g.total / max) * 100));
  const compare = vsAverage(g.total, g.average);
  const extra = compare ? html` · ${compare}` : g.average === 0 ? " · in den Vormonaten nichts" : "";
  return html`<div class="an-group">
    <button type="button" class="item an-grow" data-an-group="${g.id}" aria-expanded="${open}">
      ${avatar(g.key, g.icon)}
      <span class="body">
        <span class="an-line"><span class="title">${g.name}</span><span class="amount">${eur(g.total)}</span></span>
        <span class="an-bar" aria-hidden="true"><span style="width:${width.toFixed(1)}%"></span></span>
        <span class="meta">${plural(g.count, "Buchung", "Buchungen")}${extra}</span>
      </span>
      ${icon("down", "an-chev")}
    </button>
    <div class="an-panel" data-an-panel="${g.id}" ${open ? "" : "hidden"}>${groupPanel(state, g)}</div>
  </div>`;
}

function groupsCard(state, r, openGroups) {
  const groups = r.groups;
  if (!groups.length) {
    return html`<section class="card an-o3"><div class="card-head"><h2>Ausgaben nach Bereichen</h2></div>
      ${emptyState("chart", "Keine Ausgaben", "In diesem Monat hast du auf diesen Konten nichts ausgegeben.")}</section>`;
  }
  const parts = [];
  let rest = 0;
  for (const g of groups) {
    if (GROUP_COLORS[g.key]) parts.push({ name: g.name, value: g.total, color: GROUP_COLORS[g.key] });
    else rest += g.total;
  }
  if (rest > 0) parts.push({ name: "Weitere", value: rest, color: OTHER_COLOR });
  const max = Math.max(1, ...groups.map((g) => g.total));
  return html`<section class="card tight an-o3">
    <div class="card-head"><h2>Ausgaben nach Bereichen</h2><span class="num small muted">${eur(r.expenses)}</span></div>
    <div class="an-segbar">${segmentedBar(parts)}</div>
    <div class="an-groups">${groups.map((g) => groupRow(state, g, max, openGroups.has(g.id)))}</div>
  </section>`;
}

function topMerchantsCard(state, r) {
  const totals = new Map();
  for (const g of r.groups) {
    for (const m of g.merchants) {
      if (m.name === "Unbekannt") continue;
      const entry = totals.get(m.name) || { name: m.name, total: 0, key: g.key, icon: g.icon, best: 0 };
      entry.total += m.total;
      if (m.total > entry.best) Object.assign(entry, { key: g.key, icon: g.icon, best: m.total });
      totals.set(m.name, entry);
    }
  }
  const top = [...totals.values()].filter((m) => m.total > 0).sort((a, b) => b.total - a.total).slice(0, 6);
  const range = monthRange(state.month);
  return html`<section class="card tight an-o4">
    <div class="card-head"><h2>Top-Händler</h2><span class="small faint">${monthLabel(state.month)}</span></div>
    ${top.length
      ? html`<div class="list">${top.map((m) => html`<a class="item" href="${bookingsLink({ q: m.name, account: state.scope, ...range })}">
          ${avatar(m.key, m.icon, true)}
          <span class="body"><span class="title">${m.name}</span><span class="meta">${share(m.total, r.expenses)} deiner Ausgaben</span></span>
          <span class="end"><span class="amount">${eur(m.total)}</span></span></a>`)}</div>`
      : html`<div class="an-empty-small">${icon("receipt")}<span>Keine Händler in diesem Monat.</span></div>`}
  </section>`;
}

function incomesCard(state, r, keyById) {
  const total = r.incomes.reduce((sum, i) => sum + Math.max(0, i.total), 0);
  return html`<section class="card tight an-o5 an-incomes">
    <div class="card-head"><h2>Einnahmen</h2><span class="num small muted">${eur(r.income)}</span></div>
    ${r.incomes.length
      ? html`<div class="list">${r.incomes.map((i) => {
          const part = share(i.total, total);
          const meta = keyById.get(i.id) === "partner" ? `${part} · Einzahlungen aufs Gemeinschaftskonto` : `${part} deiner Einnahmen`;
          return html`<a class="item" href="#/analyse/kategorie/${i.id}${linkQuery(state)}">
            ${avatar("einnahmen", "income", true)}
            <span class="body"><span class="title">${i.name}</span><span class="meta">${meta}</span></span>
            <span class="end"><span class="amount pos">${eur(i.total, { sign: true })}</span></span></a>`;
        })}</div>`
      : html`<div class="an-empty-small">${icon("income")}<span>Keine Einnahmen in diesem Monat${state.scope ? " auf diesen Konten" : ""}.</span></div>`}
  </section>`;
}

async function renderMonth(view, route, app) {
  const state = { month: validMonth(route.query.month), scope: validScope(route.query.accounts) };
  mount(view, html`<div class="an-page">${skeleton(5)}</div>`);
  const root = view.firstElementChild;
  const openGroups = new Set();
  const trendCache = new Map();
  let token = 0;

  const [accountList, groups] = await Promise.all([accounts(), categories().catch(() => [])]);
  if (!root.isConnected) return null;
  const keyById = new Map(groups.flatMap((g) => [[g.id, g.key], ...g.children.map((c) => [c.id, c.key])]));
  const hasShared = accountList.some((a) => a.shared);
  if (!hasShared) state.scope = "";

  if (!accountList.length) {
    mount(root, html`<div class="page-head"><div><h1>Analyse</h1></div></div>
      <section class="card">${emptyState("chart", "Noch keine Daten", "Verbinde deine Konten oder importiere Umsätze. Dann siehst du hier, wofür dein Geld draufgeht.",
        html`<a class="btn primary" href="#/mehr/verbindungen">${icon("bank")} Konten verbinden</a>`)}</section>`);
    return null;
  }

  async function load() {
    const my = ++token;
    root.classList.add("an-loading");
    const end = windowEnd(state.month);
    const trendKey = `${end}|${state.scope}`;
    const trendRequest = trendCache.get(trendKey) || api.get(`/api/analysis/trend${qs({ months: 12, end, accounts: state.scope })}`);
    trendCache.set(trendKey, trendRequest);
    let report;
    let trend;
    try {
      [report, trend] = await Promise.all([api.get(`/api/analysis/month${qs({ month: state.month, accounts: state.scope })}`), trendRequest]);
    } catch (error) {
      trendCache.delete(trendKey);
      throw error;
    }
    if (my !== token || !root.isConnected) return;
    app.setQuery({ month: state.month === currentMonth() ? "" : state.month, accounts: state.scope });

    const first = report.first_month;
    const before = state.month < first;
    const empty = !report.income && !report.expenses && !report.saved;
    const shown = trend.filter((t) => t.month >= first);
    const trendHasData = shown.some((t) => t.income || t.expenses);
    root.classList.remove("an-loading");
    mount(root, html`
      <div class="page-head"><div><h1>Analyse</h1><div class="sub">${SCOPE_TEXT[state.scope]}${empty ? "" : ` · ${plural(report.count, "Ausgabe", "Ausgaben")}`}</div></div></div>
      ${toolbar(state, { firstMonth: first, hasShared })}
      ${empty ? emptyMonth(state, report, before) : summaryCard(state, report)}
      <div class="an-grid">
        <div class="an-col">
          ${trendHasData ? trendCard(shown) : ""}
          ${empty ? "" : groupsCard(state, report, openGroups)}
        </div>
        <div class="an-col">
          ${empty ? "" : splitCard(report)}
          ${empty ? "" : topMerchantsCard(state, report)}
          ${empty ? "" : incomesCard(state, report, keyById)}
        </div>
      </div>`);

    const chart = $("[data-an-trend]", root);
    if (chart) {
      const selected = shown.findIndex((t) => t.month === state.month);
      const labels = chartLabels(chart, shown.map((t) => t.month), selected);
      reserveHeadroom(chart, shown.flatMap((t) => [t.income, t.expenses]), 210);
      columnChart(chart, {
        data: shown.map((t, i) => ({
          label: labels[i],
          title: monthLabel(t.month),
          values: { income: t.income, expenses: t.expenses },
          extra: `Übrig ${eur(t.net, { sign: true })}`,
        })),
        series: [
          { key: "income", name: "Einnahmen", color: INCOME_COLOR },
          { key: "expenses", name: "Ausgaben", color: EXPENSE_COLOR },
        ],
        height: 210,
        selected: selected >= 0 ? selected : null,
        onSelect: (i) => {
          if (shown[i].month === state.month) return;
          state.month = shown[i].month;
          reload();
        },
      });
    }
  }

  const reload = () =>
    load().catch((error) => {
      root.classList.remove("an-loading");
      showError(error);
    });

  wireControls(root, state, reload);
  on(root, "click", "[data-an-group]", (_e, target) => {
    const id = Number(target.dataset.anGroup);
    const panel = root.querySelector(`[data-an-panel="${id}"]`);
    const open = target.getAttribute("aria-expanded") !== "true";
    target.setAttribute("aria-expanded", String(open));
    if (panel) panel.hidden = !open;
    if (open) openGroups.add(id);
    else openGroups.delete(id);
  });

  await load();
  return null;
}

// ---------------------------------------------------------------------------- category view

/** Suggested budget: the monthly average, rounded up to 5 € (small) or 10 € (larger amounts). */
function suggestedBudget(average) {
  if (!average || average <= 0) return "";
  const euros = Math.ceil(average / 100);
  return String(euros >= 100 ? Math.ceil(euros / 10) * 10 : Math.ceil(euros / 5) * 5);
}

function openBudgetSheet({ category, budget, average, periodMode, onSaved }) {
  const per = periodMode === "salary" ? "Gehaltsmonat" : "Monat";
  const s = sheet(budget ? "Budget ändern" : "Budget festlegen", html`
    <form data-an-budget-form>
      <p class="muted small">Wie viel willst du pro ${per} höchstens für <b>${category.name}</b> ausgeben?</p>
      <label class="field"><span>Betrag pro ${per}</span>
        <input class="input" name="amount" inputmode="decimal" autocomplete="off" placeholder="z. B. 300" value="${budget ? centsToInput(budget.amount) : suggestedBudget(average)}">
        ${average > 0 ? html`<span class="help">Im Schnitt gibst du hier ${eur(average)} pro Monat aus${budget ? "" : " – der Vorschlag ist aufgerundet"}.</span>` : ""}
      </label>
      <label class="check"><input type="checkbox" name="rollover" ${budget?.rollover ? "checked" : ""}>
        <span><b>Rest übertragen</b><br><span class="small muted">Was übrig bleibt, kommt im nächsten ${per} dazu. Bist du drüber, wird es dort abgezogen.</span></span></label>
      <p class="small neg hidden" data-an-error></p>
      <p class="small muted mt-2">Alle Budgets siehst du unter <a href="#/budgets">Budgets</a>.</p>
      <div class="sheet-actions">
        <button type="button" class="btn" data-close>Abbrechen</button>
        <button class="btn primary">Speichern</button>
      </div>
    </form>`);
  on(s.element, "click", "a[href]", () => s.close());
  const form = $("[data-an-budget-form]", s.element);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = formData(form);
    const cents = parseEuro(data.amount);
    const error = $("[data-an-error]", form);
    if (!cents || cents <= 0) {
      error.textContent = "Bitte einen Betrag über 0 € eingeben.";
      error.classList.remove("hidden");
      form.amount.focus();
      return;
    }
    error.classList.add("hidden");
    await busy(event.submitter, async () => {
      try {
        await api.put(`/api/budgets/${category.id}`, { amount: centsToInput(cents), rollover: Boolean(data.rollover) });
        toast(`Budget für ${category.name} gespeichert.`);
        s.close();
        onSaved();
      } catch (e) {
        showError(e);
      }
    });
  });
}

function categoryHead(state, d) {
  const { category: cat, group, isGroup, childCount, budget, income } = d;
  const subParts = isGroup
    ? html`Bereich mit ${plural(childCount, "Kategorie", "Kategorien")}`
    : group ? html`Kategorie in <a href="#/analyse/kategorie/${group.id}${linkQuery(state)}">${group.name}</a>` : "Kategorie";
  return html`
    <a class="an-back" href="#/analyse${linkQuery(state)}">${icon("left")} Analyse · ${monthLabel(state.month)}</a>
    <div class="page-head an-cathead">
      <div class="an-cattitle">${avatar(group?.key || cat.key, group?.icon || cat.icon)}
        <div><h1>${cat.name}</h1><div class="sub">${subParts} · ${SCOPE_TEXT[state.scope]}</div></div></div>
      <div class="actions">
        ${income ? "" : html`<button type="button" class="btn" data-an-budget>${icon("target")} ${budget ? "Budget ändern" : "Budget festlegen"}</button>`}
        <a class="btn" href="${bookingsLink({ category: cat.id, account: state.scope })}">${icon("list")} Alle Buchungen</a>
      </div>
    </div>`;
}

/** Budget status of the running budget period (salary month or calendar month, see Einstellungen). */
function budgetBlock(budget, period) {
  if (!budget) return "";
  const start = parseISO(period.start).getTime();
  const end = parseISO(period.end).getTime();
  const elapsed = end > start ? Math.min(1, Math.max(0, (Date.now() - start) / (end - start))) : null;
  const ratio = budget.available > 0 ? budget.spent / budget.available : 1;
  const stateText = budget.left >= 0 ? `noch ${eur(budget.left)} übrig` : `${eur(-budget.left)} drüber`;
  const tone = budget.state === "over" ? "neg" : budget.state === "warn" ? "an-warn" : "";
  return html`<div class="an-budget">
    <div class="row between wrap an-budget-head">
      <span class="row" style="gap:8px"><b>Budget</b>${budget.rollover ? html`<span class="badge">mit Übertrag</span>` : ""}</span>
      <span class="num small"><b>${eur(budget.spent)}</b> von ${eur(budget.available)}</span>
    </div>
    ${meter(ratio, budget.state, elapsed)}
    <div class="small an-budget-foot">
      <span><span class="${tone}">${stateText}${budget.state !== "over" && budget.projected > budget.available ? ` · bei deinem Tempo ${eur(budget.projected, { round: true })}` : ""}</span>
        <span class="faint"> · ${period.mode === "salary" ? "Gehaltsmonat" : "Zeitraum"} ${dateShort(period.start)} – ${dateShort(period.end)}</span></span>
      <button type="button" class="linklike small" data-an-budget>Ändern</button></div>
  </div>`;
}

function categoryKpis(state, d) {
  const { monthTotal, monthBase, average, fullMonths, sum, series, budget, budgetPeriod, income } = d;
  const running = state.month === currentMonth();
  const monthName = monthLabel(state.month).split(" ")[0];
  return html`<section class="card an-summary"><div class="kpis">
    ${kpi(running ? `Bisher im ${monthName}` : `Im ${monthLabel(state.month)}`, eur(monthTotal), vsAverage(monthTotal, average, { higherIsGood: income }) || (average ? "" : "noch kein Vergleich"), income && monthTotal > 0 ? "pos" : "")}
    ${kpi("Ø pro Monat", eur(average), fullMonths ? `aus ${plural(fullMonths, "vollen Monat", "vollen Monaten")}` : "noch kein voller Monat")}
    ${kpi("Anteil", share(monthTotal, monthBase), `${income ? "deiner Einnahmen" : "deiner Ausgaben"} im ${monthName}`)}
    ${kpi(`${monthLabel(series[0].month, true)} – ${monthLabel(series[series.length - 1].month, true)}`, eur(sum), `zusammen in ${plural(series.length, "Monat", "Monaten")}`)}
  </div>
  ${budgetPeriod ? budgetBlock(budget, budgetPeriod) : ""}</section>`;
}

function categoryChartCard(d) {
  const { series, average, income } = d;
  return html`<section class="card an-o1">
    <div class="card-head"><h2>${income ? "Eingänge" : "Ausgaben"} pro Monat</h2><span class="small faint">Ø ${eur(average, { round: true })}</span></div>
    <div class="an-chart" data-an-catchart></div>
    <p class="tiny faint an-hint">Wähle einen Monat, um ihn anzusehen.</p>
    <div class="an-table">${tableView(["Monat", income ? "Eingänge" : "Ausgaben"], series.map((s) => [monthLabel(s.month), eur(s.total)]), [1])}</div>
  </section>`;
}

function breakdownCard(state, d) {
  const { parts, income } = d;
  const max = Math.max(1, ...parts.map((p) => p.total));
  return html`<section class="card tight an-o2">
    <div class="card-head"><h2>Aufteilung im ${monthLabel(state.month)}</h2></div>
    ${parts.length
      ? html`<div class="list">${parts.map((p) => html`<a class="item" href="#/analyse/kategorie/${p.id}${linkQuery(state)}">
          <span class="body"><span class="an-line"><span class="title">${p.name}</span><span class="amount ${income ? "pos" : ""}">${eur(p.total)}</span></span>
            <span class="an-bar" aria-hidden="true"><span style="width:${Math.max(0, (p.total / max) * 100).toFixed(1)}%"></span></span></span>
          ${icon("right")}</a>`)}</div>`
      : html`<div class="an-empty-small">${icon("chart")}<span>Im ${monthLabel(state.month)} ${income ? "keine Eingänge" : "keine Ausgaben"} in diesem Bereich.</span></div>`}
  </section>`;
}

function merchantsCard(state, d) {
  const { merchants, series, income, category } = d;
  const top = merchants.slice(0, 8);
  const max = Math.max(1, ...top.map((m) => m.total));
  const range = { start: `${series[0].month}-01`, end: monthRange(series[series.length - 1].month).end };
  return html`<section class="card tight an-o3">
    <div class="card-head"><h2>${income ? "Von wem" : "Top-Händler"}</h2><span class="small faint">${monthLabel(series[0].month, true)} – ${monthLabel(series[series.length - 1].month, true)}</span></div>
    ${top.length
      ? html`<div class="list">${top.map((m) => {
          const inner = html`<span class="body"><span class="an-line"><span class="title">${m.name}</span><span class="amount">${eur(m.total)}</span></span>
            <span class="an-bar" aria-hidden="true"><span style="width:${Math.max(0, (m.total / max) * 100).toFixed(1)}%"></span></span></span>`;
          return m.name === "Unbekannt"
            ? html`<div class="item">${inner}</div>`
            : html`<a class="item" href="${bookingsLink({ q: m.name, category: category.id, account: state.scope, ...range })}">${inner}${icon("right")}</a>`;
        })}</div>`
      : html`<div class="an-empty-small">${icon("receipt")}<span>Noch keine Buchungen in diesem Zeitraum.</span></div>`}
  </section>`;
}

function bookingsCard(state, d) {
  const { bookings, category } = d;
  const all = bookingsLink({ category: category.id, account: state.scope });
  return html`<section class="card tight an-o4">
    <div class="card-head"><h2>Letzte Buchungen</h2><a class="link" href="${all}">Alle Buchungen</a></div>
    ${bookings.length
      ? html`<div class="list" data-an-txlist>${bookings.map((tx, i) => html`<div class="an-tx ${i >= BOOKINGS_VISIBLE ? "hidden" : ""}">${txRow(tx, { showDate: true })}</div>`)}</div>
        ${bookings.length > BOOKINGS_VISIBLE ? html`<div class="an-more"><button type="button" class="btn small block" data-an-more>${plural(bookings.length - BOOKINGS_VISIBLE, "weitere Buchung", "weitere Buchungen")} anzeigen</button></div>` : ""}`
      : emptyState("list", "Keine Buchungen", "In diesem Zeitraum gibt es hier keine Buchungen.")}
  </section>`;
}

async function renderCategory(view, route, app) {
  const id = Number(route.parts[2]);
  const state = { month: validMonth(route.query.month), scope: validScope(route.query.accounts) };
  mount(view, html`<div class="an-page">${skeleton(5)}</div>`);
  const root = view.firstElementChild;
  let token = 0;
  let current = null;

  const notFound = () =>
    mount(root, html`<a class="an-back" href="#/analyse${linkQuery(state)}">${icon("left")} Analyse</a>
      <section class="card mt-2">${emptyState("tag", "Kategorie nicht gefunden", "Diese Kategorie gibt es nicht mehr.", html`<a class="btn" href="#/analyse${linkQuery(state)}">Zur Analyse</a>`)}</section>`);

  if (!Number.isInteger(id) || id <= 0) {
    notFound();
    return null;
  }

  async function load() {
    const my = ++token;
    root.classList.add("an-loading");
    const end = windowEnd(state.month);
    const [report, monthReport, groups, accountList, budgets] = await Promise.all([
      api.get(`/api/analysis/category/${id}${qs({ months: 12, end, accounts: state.scope })}`),
      api.get(`/api/analysis/month${qs({ month: state.month, accounts: state.scope })}`),
      categories(),
      accounts(),
      api.get("/api/budgets").catch(() => null),
    ]);
    if (my !== token || !root.isConnected) return;
    root.classList.remove("an-loading");
    const hasShared = accountList.some((a) => a.shared);
    if (!hasShared && state.scope) state.scope = "";
    app.setQuery({ month: state.month === currentMonth() ? "" : state.month, accounts: state.scope });

    const category = report.category;
    if (!category) {
      notFound();
      return;
    }
    const isGroup = category.parent_id === null || category.parent_id === undefined;
    const groupRow = groups.find((g) => g.id === (isGroup ? category.id : category.parent_id));
    const income = category.kind === "income";
    const first = monthReport.first_month;
    const now = currentMonth();
    const series = report.series.filter((s) => s.month >= first);
    const shownSeries = series.length ? series : report.series.slice(-1);
    const fullMonths = series.filter((s) => s.month < now);
    const average = fullMonths.length ? Math.round(fullMonths.reduce((sum, s) => sum + s.total, 0) / fullMonths.length) : report.average;
    const monthTotal = report.series.find((s) => s.month === state.month)?.total ?? 0;
    const sum = shownSeries.reduce((total, s) => total + s.total, 0);
    const byId = new Map(accountList.map((a) => [a.id, a]));
    const bookings = report.bookings.map((tx) => ({ ...tx, account_name: byId.get(tx.account_id)?.name, account_shared: byId.get(tx.account_id)?.shared }));
    const budget = budgets?.items?.find((b) => b.category_id === category.id) || null;
    let parts = [];
    if (isGroup) {
      if (income) {
        const childIds = new Set((groupRow?.children || []).map((c) => c.id));
        parts = monthReport.incomes.filter((i) => childIds.has(i.id));
      } else {
        parts = (monthReport.groups.find((g) => g.id === category.id)?.categories || []).filter((c) => c.id);
      }
    }
    const d = {
      category, group: groupRow, isGroup, childCount: groupRow?.children?.length || 0, income, series: shownSeries, average,
      fullMonths: fullMonths.length, monthTotal, sum, merchants: report.merchants, bookings, budget, parts,
      budgetPeriod: budgets?.period || null, monthBase: income ? monthReport.income : monthReport.expenses,
    };
    current = { category, budget, average, periodMode: budgets?.period?.mode };
    const hasAny = shownSeries.some((s) => s.total) || bookings.length;

    mount(root, html`
      ${categoryHead(state, d)}
      ${toolbar(state, { firstMonth: first, hasShared })}
      ${hasAny
        ? html`${categoryKpis(state, d)}
          <div class="an-grid">
            <div class="an-col">${categoryChartCard(d)}${bookingsCard(state, d)}</div>
            <div class="an-col">${isGroup ? breakdownCard(state, d) : ""}${merchantsCard(state, d)}</div>
          </div>`
        : html`<section class="card">${emptyState("chart", income ? "Keine Eingänge" : "Keine Ausgaben",
            `Zwischen ${monthLabel(shownSeries[0].month)} und ${monthLabel(shownSeries[shownSeries.length - 1].month)} gibt es in ${category.name} keine Buchungen${state.scope ? " auf diesen Konten" : ""}.`,
            state.scope ? html`<button type="button" class="btn" data-an-scope="">Alle Konten zeigen</button>` : "")}</section>`}`);

    const chart = $("[data-an-catchart]", root);
    if (chart) {
      const selected = shownSeries.findIndex((s) => s.month === state.month);
      const labels = chartLabels(chart, shownSeries.map((s) => s.month), selected);
      reserveHeadroom(chart, shownSeries.map((s) => s.total), 200);
      columnChart(chart, {
        data: shownSeries.map((s, i) => ({ label: labels[i], title: monthLabel(s.month), values: { total: s.total } })),
        series: [{ key: "total", name: income ? "Eingänge" : "Ausgaben", color: income ? INCOME_COLOR : GROUP_COLORS[groupRow?.key] || EXPENSE_COLOR }],
        height: 200,
        selected: selected >= 0 ? selected : null,
        onSelect: (i) => {
          if (shownSeries[i].month === state.month) return;
          state.month = shownSeries[i].month;
          reload();
        },
      });
    }
  }

  const reload = () =>
    load().catch((error) => {
      root.classList.remove("an-loading");
      showError(error);
    });

  wireControls(root, state, reload);
  on(root, "click", "[data-an-budget]", () => {
    if (!current) return;
    openBudgetSheet({ ...current, onSaved: reload });
  });
  on(root, "click", "[data-an-more]", (_e, target) => {
    root.querySelectorAll(".an-tx.hidden").forEach((row) => row.classList.remove("hidden"));
    target.closest(".an-more")?.remove();
  });
  on(root, "click", "[data-tx]", (_e, target) => {
    openTransaction(Number(target.dataset.tx), { onChange: reload });
  });

  await load();
  return null;
}

// ---------------------------------------------------------------------------- entry

export async function render(view, route, app) {
  if (route.parts[1] === "kategorie") return renderCategory(view, route, app);
  return renderMonth(view, route, app);
}
