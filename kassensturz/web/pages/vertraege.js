// Verträge & Abos: regular payments and incomes (detected from bookings or added by hand),
// and one contract in detail with status, notice period and a cancellation letter.

import { api } from "../lib/api.js";
import { columnChart, GROUP_COLORS, OTHER_COLOR, segmentedBar, seriesColor, tableView } from "../lib/charts.js";
import { $, $$, avatar, busy, confirmDialog, copyText, emptyState, formData, html, icon, mount, on, sheet, showError, skeleton, toast } from "../lib/dom.js";
import { centsToInput, dateDE, dateShort, dayLabel, eur, eurParts, INTERVALS, isoDate, monthLabel, parseEuro, parseISO, relativeDays, WEEKDAYS } from "../lib/format.js";
import { accounts, categories, invalidateCaches, openTransaction, pickCategory } from "../lib/shared.js";

export const css = true;

const TABS = [
  { key: "out", label: "Ausgaben" },
  { key: "in", label: "Einnahmen" },
  { key: "ended", label: "Beendet & ignoriert" },
];

// ---------------------------------------------------------------------------- helpers

function today() {
  const d = new Date();
  d.setHours(0, 0, 0, 0);
  return d;
}

/** Whole days from today to an ISO date (negative = in the past). */
function daysFrom(iso) {
  return Math.round((parseISO(iso) - today()) / 86400000);
}

function addDays(iso, days) {
  const d = parseISO(iso);
  d.setDate(d.getDate() + days);
  return isoDate(d);
}

const isInactive = (c) => c.status === "ended" || c.user_state === "ignored" || c.user_state === "cancelled";
const tabOf = (c) => (isInactive(c) ? "ended" : c.direction === "in" ? "in" : "out");

/** The last price change if it is an increase within the last ~90 days. */
function recentIncrease(c) {
  const last = c.price_history?.[c.price_history.length - 1];
  if (!last || Math.abs(last.new) <= Math.abs(last.old)) return null;
  return daysFrom(last.date) >= -90 ? last : null;
}

/** Last day to cancel: contract end minus notice period. */
function deadlineOf(c) {
  if (!c.term_end) return null;
  return addDays(c.term_end, -(Number(c.cancel_notice_days) || 0));
}

function percentChange(oldCents, newCents) {
  const before = Math.abs(oldCents);
  if (!before) return null;
  return ((Math.abs(newCents) - before) / before) * 100;
}

function signedPercent(value) {
  if (value === null) return "";
  const text = Math.abs(value).toLocaleString("de-DE", { maximumFractionDigits: 1 });
  return `${value > 0 ? "+" : value < 0 ? "−" : "±"}${text} %`;
}

/** "in 5 Tagen" up to two months ahead, a date after that. */
function whenText(iso) {
  const diff = daysFrom(iso);
  return diff >= 0 && diff <= 60 ? relativeDays(iso) : `am ${dateShort(iso)}`;
}

function scheduleText(c) {
  if (c.user_state === "cancelled") {
    if (!c.term_end) return c.direction === "in" ? "beendet" : "gekündigt";
    return daysFrom(c.term_end) >= 0 ? `läuft bis ${dateShort(c.term_end)}` : `beendet am ${dateShort(c.term_end)}`;
  }
  if (c.status === "ended" || c.user_state === "ignored") return c.last_date ? `zuletzt ${dateShort(c.last_date)}` : "";
  if (!c.next_date) return "";
  if (daysFrom(c.next_date) < 0) return `erwartet seit ${dateShort(c.next_date)}`;
  return `nächste Zahlung ${whenText(c.next_date)}`;
}

function amountText(c, cents = c.amount_cents) {
  const value = eur(Math.abs(cents));
  return `${c.variable ? "≈ " : ""}${c.direction === "in" ? "+" : ""}${value}`;
}

function badges(c, { detail = false } = {}) {
  const out = [];
  if (c.direction === "out" && !isInactive(c) && recentIncrease(c)) out.push(html`<span class="badge warn">${icon("up")} teurer</span>`);
  if (c.status === "overdue" && !["cancelled", "ignored"].includes(c.user_state)) out.push(html`<span class="badge info">überfällig</span>`);
  if (c.user_state === "cancelled") out.push(html`<span class="badge">${c.direction === "in" ? "beendet" : "gekündigt"}</span>`);
  else if (c.status === "ended") out.push(html`<span class="badge">beendet</span>`);
  if (c.user_state === "ignored") out.push(html`<span class="badge">kein Vertrag</span>`);
  if (detail && c.user_state === "confirmed") out.push(html`<span class="badge good">${icon("check")} bestätigt</span>`);
  if (c.variable) out.push(html`<span class="badge">schwankt</span>`);
  if (c.account_shared) out.push(html`<span class="badge">${icon("shared")} Gemeinsam</span>`);
  if (c.manual) out.push(html`<span class="badge">manuell</span>`);
  return out;
}

function chartColor(c) {
  return GROUP_COLORS[c.group_key] || seriesColor(0);
}

// ---------------------------------------------------------------------------- list page

function contractRow(c) {
  const list = badges(c);
  const meta = [c.interval_label, scheduleText(c)].filter(Boolean).join(" · ");
  return html`<a class="item vt-row ${isInactive(c) ? "vt-inactive" : ""}" href="#/vertraege/${c.id}">
    ${avatar(c.group_key, c.icon)}
    <span class="body">
      <span class="title">${c.name}</span>
      <span class="meta">${meta}</span>
      ${list.length ? html`<span class="vt-badges">${list}</span>` : ""}
    </span>
    <span class="end">
      <span class="amount ${c.direction === "in" && !isInactive(c) ? "pos" : ""}">${amountText(c)}</span>
      ${c.interval !== "monthly" && c.monthly ? html`<span class="meta">${eur(c.monthly)} / Monat</span>` : ""}
    </span>
  </a>`;
}

function groupSection(title, sum, items, { positive = false } = {}) {
  return html`<section class="vt-group">
    <div class="vt-group-head"><h2>${title}</h2><span class="num ${positive ? "pos" : ""}">${positive ? "+" : ""}${eur(sum)} / Monat</span></div>
    <div class="card tight"><div class="list">${items.map(contractRow)}</div></div>
  </section>`;
}

function byMonthly(a, b) {
  return (b.monthly || 0) - (a.monthly || 0);
}

function tabContent(data, tab) {
  const items = data.items.filter((c) => tabOf(c) === tab);
  if (tab === "out") {
    if (!items.length) {
      return html`<div class="card">${emptyState("contract", "Noch keine Verträge", "Sobald ein Betrag zwei-, dreimal im gleichen Rhythmus abgebucht wird, erkenne ich ihn als Vertrag. Du kannst Verträge auch selbst anlegen.", html`<button class="btn primary" data-action="create">${icon("plus")} Vertrag anlegen</button>`)}</div>`;
    }
    const groups = new Map();
    for (const c of items) {
      const key = c.group_key || "ohne";
      if (!groups.has(key)) groups.set(key, { name: c.group || "Ohne Kategorie", items: [], sum: 0 });
      const group = groups.get(key);
      group.items.push(c);
      group.sum += c.monthly || 0;
    }
    return [...groups.values()].sort((a, b) => b.sum - a.sum).map((g) => groupSection(g.name, g.sum, g.items.sort(byMonthly)));
  }
  if (tab === "in") {
    if (!items.length) {
      return html`<div class="card">${emptyState("income", "Keine regelmäßigen Einnahmen", "Gehalt, Kindergeld oder der Beitrag deiner Partnerin tauchen hier auf, sobald sie zwei-, dreimal im gleichen Rhythmus eingegangen sind.")}</div>`;
    }
    return groupSection("Regelmäßige Einnahmen", items.reduce((s, c) => s + (c.monthly || 0), 0), items.sort(byMonthly), { positive: true });
  }
  if (!items.length) {
    return html`<div class="card">${emptyState("check", "Nichts beendet oder ignoriert", "Hier landen Verträge, die du gekündigt oder als „Kein Vertrag“ markiert hast, und Zahlungen, die nicht mehr kommen.")}</div>`;
  }
  const sorted = items.sort((a, b) => String(b.last_date || b.term_end || "").localeCompare(String(a.last_date || a.term_end || "")));
  return html`<p class="small muted vt-hint">Zählt nicht mehr zu deinen Fixkosten. Gekündigte Verträge rechnet die Prognose nur noch bis zum Vertragsende mit.</p>
    <div class="card tight"><div class="list">${sorted.map(contractRow)}</div></div>`;
}

function tabsMarkup(data, active) {
  const counts = { out: 0, in: 0, ended: 0 };
  data.items.forEach((c) => counts[tabOf(c)]++);
  return html`<div class="segmented vt-tabs" role="tablist" aria-label="Verträge filtern">${TABS.map(
    (t) => html`<button type="button" role="tab" data-tab="${t.key}" class="${t.key === active ? "active" : ""}" aria-selected="${t.key === active ? "true" : "false"}">
      ${t.label}<span class="vt-count">${counts[t.key]}</span></button>`,
  )}</div>`;
}

function summaryCard(data) {
  const active = data.items.filter((c) => !isInactive(c));
  const outCount = active.filter((c) => c.direction === "out" && c.category_kind !== "neutral").length;
  const inCount = active.filter((c) => c.direction === "in").length;
  const share = data.monthly_in > 0 ? Math.round((data.monthly_out / data.monthly_in) * 100) : null;
  const left = data.monthly_in - data.monthly_out;
  return html`<section class="card vt-summary">
    <div class="vt-kpis">
      <div class="kpi main"><div class="label">Fixkosten pro Monat</div><div class="value num">${eur(data.monthly_out)}</div>
        <div class="hint">${outCount === 0 ? "noch keine erkannt" : outCount === 1 ? "aus 1 Vertrag" : `aus ${outCount} Verträgen und Abos`}${data.monthly_savings ? ` · dazu ${eur(data.monthly_savings)} Sparraten` : ""}</div></div>
      <div class="kpi"><div class="label">Fixkosten pro Jahr</div><div class="value num">${eur(data.yearly_out)}</div>
        <div class="hint">${share !== null ? `${share} % deiner Einnahmen` : " "}</div></div>
      <div class="kpi"><div class="label">Regelmäßige Einnahmen pro Monat</div><div class="value num ${data.monthly_in > 0 ? "pos" : ""}">${eur(data.monthly_in)}</div>
        <div class="hint">${inCount ? `nach Fixkosten ${left >= 0 ? "bleiben" : "fehlen"} ${eur(Math.abs(left), { round: true })}` : "keine erkannt"}</div></div>
    </div>
    ${data.subscriptions_yearly > 0 ? html`<div class="callout info mt-2">${icon("ticket")}<div>
      <div class="title">Deine Abos kosten ${eur(data.subscriptions_yearly, { round: true })} im Jahr</div>
      <div class="text">Das sind ${eur(Math.round(data.subscriptions_yearly / 12))} im Monat für Streaming, Sport und Co. Nutzt du etwas nicht mehr? Öffne es und lass dir das Kündigungsschreiben erstellen.</div></div></div>` : ""}
  </section>`;
}

/** Contracts whose last day to cancel is within the next 30 days. */
function urgentDeadlines(data) {
  return data.items
    .filter((c) => c.direction === "out" && !isInactive(c) && c.term_end)
    .map((c) => ({ c, deadline: deadlineOf(c) }))
    .filter(({ deadline }) => daysFrom(deadline) >= 0 && daysFrom(deadline) <= 30)
    .sort((a, b) => a.deadline.localeCompare(b.deadline));
}

function deadlineCallouts(data) {
  return urgentDeadlines(data).map(({ c, deadline }) => html`<div class="callout warn mt-2">${icon("clock")}<div>
    <div class="title">Kündigungsfrist für ${c.name} läuft ab</div>
    <div class="text">Wer kündigen will, muss das bis <b>${dateDE(deadline)}</b> tun (${relativeDays(deadline)}). <a href="#/vertraege/${c.id}">Zum Vertrag</a></div></div></div>`);
}

function breakdownCard(data) {
  // Savings plans are no costs (see the summary): they stay out of this breakdown too.
  const active = data.items.filter((c) => c.direction === "out" && c.category_kind !== "neutral" && !isInactive(c));
  if (!active.length) return "";
  const sums = new Map();
  for (const c of active) {
    const key = c.group_key || "ohne";
    if (!sums.has(key)) sums.set(key, { key, name: c.group || "Ohne Kategorie", value: 0 });
    sums.get(key).value += c.monthly || 0;
  }
  const sorted = [...sums.values()].sort((a, b) => b.value - a.value);
  const colored = sorted.filter((g) => GROUP_COLORS[g.key]).map((g) => ({ name: g.name, value: g.value, color: GROUP_COLORS[g.key] }));
  const rest = sorted.filter((g) => !GROUP_COLORS[g.key]);
  const parts = rest.length ? [...colored, { name: rest.length === 1 ? rest[0].name : "Weitere", value: rest.reduce((s, g) => s + g.value, 0), color: OTHER_COLOR }] : colored;
  const total = sorted.reduce((s, g) => s + g.value, 0) || 1;
  return html`<section class="card">
    <div class="card-head"><h2>Fixkosten nach Bereich</h2></div>
    ${segmentedBar(parts)}
    ${tableView(["Bereich", "pro Monat", "Anteil"], sorted.map((g) => [g.name, eur(g.value), `${Math.round((g.value / total) * 100)} %`]), [1, 2])}
  </section>`;
}

function deadlinesCard(data) {
  const rows = data.items
    .filter((c) => c.direction === "out" && c.term_end && c.status !== "ended" && c.user_state !== "ignored")
    .map((c) => ({ c, deadline: deadlineOf(c) }))
    .sort((a, b) => a.deadline.localeCompare(b.deadline));
  return html`<section class="card tight">
    <div class="card-head"><h2>Kündigungsfristen</h2></div>
    ${rows.length ? html`<div class="list">${rows.map(({ c, deadline }) => {
      const cancelled = c.user_state === "cancelled";
      const diff = daysFrom(deadline);
      return html`<a class="item" href="#/vertraege/${c.id}">
        ${avatar(c.group_key, c.icon, true)}
        <span class="body"><span class="title">${c.name}</span>
          <span class="meta">${cancelled ? `gekündigt zum ${dateDE(c.term_end)}` : diff >= 0 ? `kündigen bis ${dateDE(deadline)}` : `Frist abgelaufen am ${dateDE(deadline)}`}</span></span>
        <span class="end">${cancelled ? html`<span class="badge good">${icon("check")} erledigt</span>`
          : diff >= 0 && diff <= 30 ? html`<span class="badge warn">${relativeDays(deadline)}</span>`
          : diff >= 0 ? html`<span class="meta">${relativeDays(deadline)}</span>` : html`<span class="badge">verpasst</span>`}</span>
      </a>`;
    })}</div>`
      : html`<p class="small muted vt-pad">Trag bei einem Vertrag Laufzeit und Kündigungsfrist ein. Dann siehst du hier, bis wann du spätestens kündigen musst.</p>`}
  </section>`;
}

function howCard() {
  return html`<section class="card vt-how">
    <h3>${icon("info")} So erkenne ich Verträge</h3>
    <p class="small muted mt-1">Kommt ein ähnlicher Betrag vom gleichen Empfänger mindestens zweimal im festen Rhythmus, zähle ich ihn als Vertrag. Liege ich falsch, öffne den Eintrag und tippe auf „Kein Vertrag“.</p>
  </section>`;
}

async function renderList(view, route, app, listeners) {
  mount(view, skeleton(5));
  let data = await api.get("/api/contracts");
  let tab = TABS.some((t) => t.key === route.query.tab) ? route.query.tab : "out";

  const draw = () => {
    mount(view, html`
      <div class="page-head vt-page-head">
        <div><h1>Verträge &amp; Abos</h1>
          <div class="sub">${data.items.some((c) => !c.manual) ? "Automatisch aus deinen Buchungen erkannt" : "Abos, Versicherungen und feste Einnahmen"}</div></div>
        <div class="actions"><button class="btn primary" data-action="create">${icon("plus")} Vertrag</button></div>
      </div>
      ${summaryCard(data)}
      ${deadlineCallouts(data)}
      <div class="vt-layout">
        <div class="vt-main">
          ${tabsMarkup(data, tab)}
          <div data-tab-content>${tabContent(data, tab)}</div>
        </div>
        <aside class="vt-aside stack">
          ${breakdownCard(data)}
          ${deadlinesCard(data)}
          ${howCard()}
        </aside>
      </div>`);
  };
  draw();

  listeners.push(
    on(view, "click", "[data-tab]", (_e, button) => {
      tab = button.dataset.tab;
      app.setQuery({ tab: tab === "out" ? "" : tab });
      $$("[data-tab]", view).forEach((b) => {
        b.classList.toggle("active", b === button);
        b.setAttribute("aria-selected", b === button ? "true" : "false");
      });
      mount($("[data-tab-content]", view), tabContent(data, tab));
    }),
    on(view, "click", "[data-action=create]", () =>
      createContract(async (direction) => {
        data = await api.get("/api/contracts");
        tab = direction === "in" ? "in" : "out";
        app.setQuery({ tab: tab === "out" ? "" : tab });
        draw();
      }),
    ),
  );
}

// ---------------------------------------------------------------------------- create sheet

async function categoryInfo(id) {
  if (!id) return null;
  const groups = await categories();
  for (const group of groups) {
    const child = group.children.find((c) => c.id === id);
    if (child) return { name: child.name, group: group.name, key: group.key, icon: group.icon, kind: group.kind };
  }
  return null;
}

async function createContract(onCreated) {
  let accountList = [];
  try {
    accountList = (await accounts()).filter((a) => !a.hidden);
  } catch {
    /* the account is optional */
  }
  let direction = "out";
  let categoryId = null;
  const s = sheet("Vertrag anlegen", html`<form data-create novalidate>
    <label class="field"><span>Name</span><input class="input" name="name" required maxlength="80" placeholder="z. B. Fitnessstudio, Zeitung, Kita"></label>
    <div class="field"><span>Art</span>
      <div class="segmented vt-dir" role="radiogroup" aria-label="Art">
        <button type="button" role="radio" aria-checked="true" class="active" data-dir="out">Ausgabe</button>
        <button type="button" role="radio" aria-checked="false" data-dir="in">Einnahme</button>
      </div></div>
    <div class="vt-two">
      <label class="field"><span>Betrag</span><input class="input" name="amount" inputmode="decimal" autocomplete="off" required placeholder="0,00"></label>
      <label class="field"><span>Rhythmus</span><select class="input" name="interval">${INTERVALS.map(([key, label]) => html`<option value="${key}" ${key === "monthly" ? "selected" : ""}>${label}</option>`)}</select></label>
    </div>
    <label class="field"><span>Nächste Zahlung</span><input class="input" type="date" name="next_date" required value="${isoDate(new Date())}"></label>
    <div class="field"><span>Kategorie</span>
      <button type="button" class="input vt-picker" data-action="pick-category"><span data-category-label class="faint">Kategorie wählen</span>${icon("right")}</button></div>
    ${accountList.length ? html`<label class="field"><span>Konto (optional)</span><select class="input" name="account_id">
      <option value="">Kein bestimmtes Konto</option>
      ${accountList.map((a) => html`<option value="${a.id}">${a.name}</option>`)}</select>
      <span class="help">Bei einem Gemeinschaftskonto wird der Vertrag als gemeinsam markiert.</span></label>` : ""}
    <p class="small neg hidden" data-error></p>
    <div class="sheet-actions">
      <button type="button" class="btn" data-close>Abbrechen</button>
      <button class="btn primary">Anlegen</button>
    </div>
  </form>`);
  const form = $("[data-create]", s.element);
  const error = $("[data-error]", form);
  const fail = (message) => {
    error.textContent = message;
    error.classList.remove("hidden");
  };
  form.addEventListener("input", () => error.classList.add("hidden"));
  const showCategory = async () => {
    const label = $("[data-category-label]", form);
    const info = await categoryInfo(categoryId);
    label.textContent = info ? `${info.name} · ${info.group}` : "Kategorie wählen";
    label.classList.toggle("faint", !info);
  };

  on(form, "click", "[data-dir]", async (_e, button) => {
    direction = button.dataset.dir;
    $$("[data-dir]", form).forEach((b) => {
      b.classList.toggle("active", b === button);
      b.setAttribute("aria-checked", b === button ? "true" : "false");
    });
    const info = await categoryInfo(categoryId);
    if (info && info.kind !== "neutral" && info.kind !== (direction === "in" ? "income" : "expense")) {
      categoryId = null;
      showCategory();
    }
  });
  on(form, "click", "[data-action=pick-category]", async () => {
    const picked = await pickCategory({ current: categoryId, kind: direction === "in" ? "income" : "expense" });
    if (!picked) return;
    categoryId = picked;
    showCategory();
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.classList.add("hidden");
    const data = formData(form);
    const cents = parseEuro(data.amount);
    if (!data.name.trim()) return fail("Bitte gib einen Namen ein.");
    if (!cents) return fail("Bitte gib einen Betrag ein, z. B. 12,99.");
    if (!data.next_date) return fail("Bitte wähle das Datum der nächsten Zahlung.");
    const body = {
      name: data.name.trim(),
      amount: centsToInput(Math.abs(cents)),
      direction,
      interval: data.interval,
      next_date: data.next_date,
      category_id: categoryId,
    };
    if (data.account_id) body.account_id = Number(data.account_id);
    await busy(event.submitter, async () => {
      try {
        await api.post("/api/contracts", body);
        invalidateCaches();
        s.close();
        toast(`${body.name} angelegt.`);
        await onCreated(direction);
      } catch (e) {
        showError(e);
      }
    });
  });
}

// ---------------------------------------------------------------------------- detail page

function statusText(c) {
  const isIn = c.direction === "in";
  if (c.user_state === "ignored") return "Als „Kein Vertrag“ markiert. Zählt nicht zu deinen Fixkosten und nicht in der Prognose.";
  if (c.user_state === "cancelled") {
    if (!c.term_end) return isIn ? "Als beendet markiert." : "Als gekündigt markiert. Zählt nicht mehr zu deinen Fixkosten.";
    return daysFrom(c.term_end) >= 0
      ? `${isIn ? "Endet" : "Gekündigt zum"} ${dateDE(c.term_end)}. Bis dahin rechnet die Prognose noch mit den Zahlungen.`
      : `${isIn ? "Beendet" : "Gekündigt, beendet"} am ${dateDE(c.term_end)}.`;
  }
  if (c.status === "ended") return `Seit ${dateDE(c.last_date)} kam keine Zahlung mehr. Ich gehe davon aus, dass ${isIn ? "nichts mehr kommt" : "der Vertrag beendet ist"}.`;
  if (c.status === "overdue") return `Die Zahlung um den ${dateDE(c.next_date)} ist noch nicht ${isIn ? "eingegangen" : "abgebucht"}. ${isIn ? "Nur verspätet?" : "Gekündigt oder nur verspätet?"}`;
  if (c.user_state === "confirmed") return "Von dir bestätigt.";
  if (c.manual) return "Von dir angelegt.";
  return "Automatisch aus deinen Buchungen erkannt. Stimmt das so?";
}

function statusCard(c) {
  const isIn = c.direction === "in";
  return html`<section class="card" style="order:2">
    <div class="card-head"><h2>Status</h2></div>
    <p class="muted small">${statusText(c)}</p>
    <div class="vt-actions">
      ${c.user_state !== "confirmed" ? html`<button class="btn small" data-state="confirmed">${icon("check")} Bestätigen</button>` : ""}
      ${c.user_state !== "ignored" ? html`<button class="btn small" data-state="ignored">${icon("eyeoff")} Kein Vertrag</button>` : ""}
      ${c.user_state !== "cancelled" ? html`<button class="btn small" data-state="cancelled">${icon("close")} ${isIn ? "Beendet" : "Gekündigt"}</button>` : ""}
      ${c.user_state ? html`<button class="btn small ghost" data-state="">${icon("refresh")} Zurücksetzen</button>` : ""}
    </div>
  </section>`;
}

function heroCard(c) {
  const isIn = c.direction === "in";
  const [whole, cents] = eurParts(Math.abs(c.amount_cents));
  const paid = c.bookings.reduce((s, b) => s + Math.abs(b.amount_cents), 0);
  const first = c.bookings.length ? c.bookings[c.bookings.length - 1].booking_date : null;
  // A cancelled contract still runs until its end date.
  const expectsMore = Boolean(c.next_date) && c.status !== "ended" && c.user_state !== "ignored"
    && (c.user_state !== "cancelled" || (c.term_end && c.next_date <= c.term_end));
  const nextDiff = expectsMore ? daysFrom(c.next_date) : null;
  return html`<section class="card vt-hero" style="order:1">
    <div class="hero-label">Betrag ${c.interval_label}${c.variable ? " · schwankt, zuletzt etwa" : ""}</div>
    <div class="hero-value num ${isIn ? "pos" : ""}">${c.variable ? "≈ " : ""}${isIn ? "+" : ""}${whole}<span class="cents">${cents}</span></div>
    <div class="muted">${eur(c.yearly)} im Jahr${c.interval !== "monthly" ? html` · ${eur(c.monthly)} im Monat` : ""}</div>
    <div class="kpis mt-2">
      <div class="kpi"><div class="label">${isIn ? "Nächster Eingang" : "Nächste Zahlung"}</div>
        <div class="value">${expectsMore ? dateDE(c.next_date) : "–"}</div>
        <div class="hint">${expectsMore ? (nextDiff < 0 ? `seit ${-nextDiff} Tagen erwartet` : relativeDays(c.next_date)) : "keine mehr erwartet"}</div></div>
      <div class="kpi"><div class="label">Bisher ${isIn ? "erhalten" : "bezahlt"}</div>
        <div class="value num">${c.bookings.length ? eur(paid) : "–"}</div>
        <div class="hint">${c.bookings.length ? `${c.bookings.length} ${c.bookings.length === 1 ? "Zahlung" : "Zahlungen"} seit ${monthLabel(first.slice(0, 7))}` : "noch keine Buchung"}</div></div>
    </div>
  </section>`;
}

function detailsCard(c) {
  return html`<section class="card tight" style="order:3">
    <div class="list">
      <button class="item" data-action="category">${avatar(c.group_key, c.icon, true)}
        <span class="body"><span class="meta">Kategorie</span><span class="title">${c.category}${c.group && c.group !== c.category ? html` <span class="faint small">· ${c.group}</span>` : ""}</span></span>
        <span class="vt-change">Ändern</span></button>
      <div class="item"><span class="avatar sm">${icon(c.account_shared ? "shared" : "bank")}</span>
        <span class="body"><span class="meta">Konto</span><span class="title">${c.account_name || "Kein bestimmtes Konto"}</span>
          ${c.account_shared ? html`<span class="vt-badges"><span class="badge">${icon("shared")} Gemeinschaftskonto</span></span>` : ""}</span></div>
      <div class="item vt-facts">
        <div><span class="meta">Rhythmus</span><b>${c.interval_label}</b></div>
        <div><span class="meta">Erste Buchung</span><b>${c.first_date ? dateDE(c.first_date) : "–"}</b></div>
        <div><span class="meta">Letzte Buchung</span><b>${c.last_date ? dateDE(c.last_date) : "–"}</b></div>
      </div>
    </div>
  </section>`;
}

function upcomingCard(c) {
  const amount = amountText(c);
  let empty = "Keine weiteren Zahlungen erwartet.";
  if (c.user_state === "ignored") empty = "Als „Kein Vertrag“ markiert, deshalb rechne ich mit keinen Terminen.";
  else if (c.user_state === "cancelled") empty = "Gekündigt, es kommen keine Zahlungen mehr.";
  else if (c.status === "ended") empty = "Beendet, es kommen keine Zahlungen mehr.";
  return html`<section class="card tight" style="order:5">
    <div class="card-head"><h2>Nächste Termine</h2></div>
    ${c.upcoming?.length ? html`<div class="list">${c.upcoming.map((iso) => {
      const d = parseISO(iso);
      return html`<div class="item">
        <span class="vt-date"><b>${d.getDate()}.</b><span>${dateShort(iso).split(" ")[1] || ""}</span></span>
        <span class="body"><span class="title">${daysFrom(iso) <= 1 ? dayLabel(iso) : `${WEEKDAYS[d.getDay()]}, ${dateDE(iso)}`}</span>
          <span class="meta">${daysFrom(iso) <= 1 ? dateDE(iso) : relativeDays(iso)}</span></span>
        <span class="end"><span class="amount ${c.direction === "in" ? "pos" : ""}">${amount}</span></span></div>`;
    })}</div>` : html`<p class="small muted vt-pad">${empty}</p>`}
  </section>`;
}

function priceCard(c) {
  const isIn = c.direction === "in";
  const per = c.yearly && c.amount_cents ? c.yearly / Math.abs(c.amount_cents) : 12;
  const rows = [...(c.price_history || [])].reverse();
  return html`<section class="card tight" style="order:6">
    <div class="card-head"><h2>Preisänderungen</h2></div>
    ${rows.length ? html`<div class="list">${rows.slice(0, 8).map((p) => {
      const change = percentChange(p.old, p.new);
      const up = Math.abs(p.new) > Math.abs(p.old);
      const tone = up === !isIn ? "warn" : "good";
      const yearly = Math.round((Math.abs(p.new) - Math.abs(p.old)) * per);
      return html`<div class="item">
        <span class="avatar sm vt-trend ${tone}">${icon(up ? "up" : "arrowdown")}</span>
        <span class="body"><span class="title num">${eur(Math.abs(p.old))} → ${eur(Math.abs(p.new))}</span>
          <span class="meta">seit ${dateDE(p.date)} · ${eur(yearly, { sign: true })} im Jahr</span></span>
        <span class="end"><span class="badge ${tone}">${signedPercent(change)}</span></span></div>`;
    })}</div>` : html`<p class="small muted vt-pad">${c.first_date ? `Der Betrag ist seit ${dateDE(c.first_date)} gleich geblieben.` : "Noch keine Änderung."}</p>`}
  </section>`;
}

function bookingsCard(c) {
  const shown = c.bookings.slice(0, 10);
  return html`<section class="card" style="order:7">
    <div class="card-head"><h2>Buchungen</h2>${c.bookings.length ? html`<a class="link" href="#/buchungen?contract=${c.id}">Alle ${c.bookings.length} ansehen</a>` : ""}</div>
    ${c.bookings.length >= 2 ? html`<div id="vt-bookings-chart"></div>
      ${tableView(["Datum", "Betrag"], c.bookings.slice(0, 24).map((b) => [dateDE(b.booking_date), eur(b.amount_cents, { sign: true })]), [1])}` : ""}
    ${shown.length ? html`<div class="list vt-bookings mt-2">${shown.map((b) => html`<button class="item" data-tx="${b.id}">
        <span class="body"><span class="title">${dateDE(b.booking_date)}</span><span class="meta">${b.purpose || "Ohne Verwendungszweck"}</span></span>
        <span class="end"><span class="amount ${b.amount_cents > 0 ? "pos" : ""}">${eur(b.amount_cents, { sign: true })}</span></span></button>`)}</div>`
      : html`<p class="small muted">Noch keine Buchung zugeordnet.${c.manual ? " Selbst angelegte Verträge zählen trotzdem in deinen Fixkosten und in der Prognose." : ""}</p>`}
  </section>`;
}

function deadlineInfo(c, values = c) {
  const termEnd = values.term_end || "";
  const notice = values.cancel_notice_days === "" || values.cancel_notice_days === null || values.cancel_notice_days === undefined ? null : Number(values.cancel_notice_days);
  if (c.user_state === "cancelled") {
    return html`<div class="callout good">${icon("check")}<div><div class="title">Gekündigt${c.term_end ? ` zum ${dateDE(c.term_end)}` : ""}</div>
      <div class="text">Bewahre die Bestätigung des Anbieters gut auf.</div></div></div>`;
  }
  if (!termEnd) {
    return html`<p class="small muted">Trag Vertragsende und Kündigungsfrist aus deinen Unterlagen ein. Dann rechne ich aus, bis wann du spätestens kündigen musst, und erinnere dich rechtzeitig. Monatlich kündbar? Dann lass beides leer.</p>`;
  }
  const deadline = addDays(termEnd, -(notice || 0));
  const diff = daysFrom(deadline);
  if (daysFrom(termEnd) < 0) {
    return html`<p class="small muted">Das Vertragsende ${dateDE(termEnd)} liegt in der Vergangenheit. Hat sich der Vertrag verlängert? Dann trag das neue Ende ein.</p>`;
  }
  if (diff < 0) {
    return html`<div class="callout alert">${icon("alert")}<div><div class="title">Frist verpasst</div>
      <div class="text">Kündigen ging bis ${dateDE(deadline)}. Der Vertrag verlängert sich dann meist. Prüf in deinen Unterlagen, wann du das nächste Mal kündigen kannst.</div></div></div>`;
  }
  const line = html`Kündigen bis <b>${dateDE(deadline)}</b> (${relativeDays(deadline)})`;
  if (diff <= 30) {
    return html`<div class="callout warn">${icon("clock")}<div><div class="title">Nur noch ${diff === 1 ? "1 Tag" : diff === 0 ? "heute" : `${diff} Tage`}</div>
      <div class="text">${line}. Sonst verlängert sich der Vertrag womöglich.</div></div></div>`;
  }
  return html`<div class="vt-deadline">${icon("calendar")}<span>${line}</span></div>`;
}

function termCard(c) {
  if (c.direction === "in") return "";
  return html`<section class="card" style="order:4">
    <div class="card-head"><h2>Kündigungsfrist &amp; Laufzeit</h2></div>
    <form data-form="term">
      <div class="vt-two">
        <label class="field"><span>Kündigungsfrist</span>
          <span class="vt-suffix"><input class="input" type="number" inputmode="numeric" min="0" max="999" name="cancel_notice_days" value="${c.cancel_notice_days ?? ""}" placeholder="z. B. 30"><span>Tage</span></span></label>
        <label class="field"><span>Vertragsende</span><input class="input" type="date" name="term_end" value="${c.term_end || ""}"></label>
      </div>
      <div data-deadline>${deadlineInfo(c)}</div>
      <div class="vt-term-actions"><button class="btn small primary" data-save-term disabled>Speichern</button></div>
    </form>
    <div class="vt-letter-row">
      <div class="small muted">Vorlage mit den Angaben aus deinen Buchungen, zum Kopieren oder Mailen.</div>
      <button type="button" class="btn block" data-action="letter">${icon("file")} Kündigungsschreiben erstellen</button>
    </div>
  </section>`;
}

function noteCard(c) {
  const note = (c.note || "").trim();
  return html`<section class="card" style="order:8">
    <div class="card-head"><h2>Notiz</h2></div>
    <form data-form="note">
      <textarea class="input vt-notearea" name="note" rows="3" maxlength="2000" placeholder="z. B. Kundennummer, Tarif, wer das Abo nutzt">${note}</textarea>
      <div class="vt-term-actions"><button class="btn small primary" data-save-note disabled>Notiz speichern</button></div>
    </form>
  </section>`;
}

function detailMarkup(c, backTab) {
  const list = badges(c, { detail: true });
  return html`
    <a class="vt-back" href="#/vertraege${backTab && backTab !== "out" ? `?tab=${backTab}` : ""}">${icon("left")} Verträge &amp; Abos</a>
    <div class="vt-head">
      ${avatar(c.group_key, c.icon)}
      <div class="vt-head-text">
        <div class="vt-title-row"><h1>${c.name}</h1>
          <button class="btn ghost icon small" data-action="rename" aria-label="Umbenennen" title="Umbenennen">${icon("edit")}</button></div>
        <div class="sub">${c.direction === "in" ? "Regelmäßige Einnahme" : "Vertrag"} · ${c.category}</div>
      </div>
    </div>
    ${list.length ? html`<div class="vt-badges vt-head-badges">${list}</div>` : ""}
    <div class="vt-detail">
      <div class="vt-col">
        ${heroCard(c)}
        ${priceCard(c)}
        ${bookingsCard(c)}
      </div>
      <div class="vt-col">
        ${statusCard(c)}
        ${detailsCard(c)}
        ${termCard(c)}
        ${upcomingCard(c)}
        ${noteCard(c)}
        ${c.manual ? html`<div style="order:9"><button class="btn danger block" data-action="delete">${icon("trash")} Vertrag löschen</button></div>` : ""}
      </div>
    </div>`;
}

function drawBookingChart(view, c) {
  const element = $("#vt-bookings-chart", view);
  if (!element) return;
  const rows = c.bookings.slice(0, 24).reverse();
  // columnChart always labels the last column as well; blank the stepped label right before it
  // when the two would overlap (same step logic as the chart).
  const innerWidth = Math.max(260, element.clientWidth || 320) - 58;
  const step = Math.ceil(rows.length / Math.max(1, Math.floor(innerWidth / 44)));
  const band = innerWidth / rows.length;
  const crowded = (i) => i % step === 0 && i !== rows.length - 1 && (rows.length - 1 - i) * band < 44;
  columnChart(element, {
    data: rows.map((b, i) => ({ label: crowded(i) ? "" : monthLabel(b.booking_date.slice(0, 7), true), title: dateDE(b.booking_date), values: { amount: Math.abs(b.amount_cents) } })),
    series: [{ key: "amount", name: c.direction === "in" ? "Eingang" : "Abbuchung", color: chartColor(c) }],
    height: 170,
  });
}

async function patchContract(id, body, message) {
  await api.patch(`/api/contracts/${id}`, body);
  invalidateCaches();
  if (message) toast(message);
}

function renameSheet(c, done) {
  const s = sheet("Umbenennen", html`<form data-rename>
    <label class="field"><span>Name</span><input class="input" name="user_name" required maxlength="80" value="${c.name}"></label>
    <p class="small muted">Der Name gilt nur hier in Kassensturz. Die Zuordnung der Buchungen bleibt gleich.</p>
    <div class="sheet-actions">
      ${c.user_name ? html`<button type="button" class="btn ghost" data-reset>Erkannten Namen nutzen</button><span class="spacer"></span>` : ""}
      <button type="button" class="btn" data-close>Abbrechen</button>
      <button class="btn primary">Speichern</button>
    </div></form>`);
  const form = $("[data-rename]", s.element);
  $("[data-reset]", form)?.addEventListener("click", async (event) => {
    await busy(event.currentTarget, async () => {
      try {
        await patchContract(c.id, { user_name: "" }, "Name zurückgesetzt.");
        s.close();
        await done();
      } catch (error) {
        showError(error);
      }
    });
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const name = form.user_name.value.trim();
    if (!name) return;
    if (name === c.name) return s.close();
    await busy(event.submitter, async () => {
      try {
        await patchContract(c.id, { user_name: name }, "Umbenannt.");
        s.close();
        await done();
      } catch (error) {
        showError(error);
      }
    });
  });
}

function cancelSheet(c, done) {
  const isIn = c.direction === "in";
  const suggestion = c.term_end || (c.next_date && daysFrom(c.next_date) >= 0 ? c.next_date : isoDate(new Date()));
  const s = sheet(isIn ? "Als beendet markieren" : "Als gekündigt markieren", html`<form data-cancel>
    <p class="muted">${isIn ? "Bis wann kommt das Geld noch?" : "Bis wann läuft der Vertrag noch?"} Bis dahin rechnet die Prognose mit den Zahlungen, danach nicht mehr. Aus deinen ${isIn ? "regelmäßigen Einnahmen" : "Fixkosten"} fällt ${c.name} sofort heraus.</p>
    <label class="field"><span>${isIn ? "Letzte Zahlung bis" : "Vertragsende"}</span><input class="input" type="date" name="term_end" required value="${suggestion}"></label>
    <div class="sheet-actions">
      <button type="button" class="btn" data-close>Abbrechen</button>
      <button class="btn primary">Speichern</button>
    </div></form>`);
  const form = $("[data-cancel]", s.element);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const termEnd = form.term_end.value;
    if (!termEnd) return;
    const body = { user_state: "cancelled" };
    if (termEnd !== (c.term_end || "")) body.term_end = termEnd;
    await busy(event.submitter, async () => {
      try {
        await patchContract(c.id, body, isIn ? "Als beendet markiert." : "Als gekündigt markiert.");
        s.close();
        await done();
      } catch (error) {
        showError(error);
      }
    });
  });
}

async function letterSheet(c, { onMarkCancelled }) {
  let letter;
  try {
    letter = await api.get(`/api/contracts/${c.id}/letter`);
  } catch (error) {
    return showError(error);
  }
  const missingName = letter.text.includes("[Dein Name]");
  const s = sheet("Kündigungsschreiben", html`
    <div class="callout info">${icon("edit")}<div class="text">Ersetze die Platzhalter in [eckigen Klammern] durch deine Angaben, bevor du das Schreiben abschickst.${missingName ? html` Deinen Namen trägst du einmal unter <a href="#/mehr/einstellungen" data-close>Einstellungen</a> ein.` : ""}</div></div>
    <label class="field mt-2"><span>Betreff</span><input class="input" name="subject" value="${letter.subject}"></label>
    <label class="field"><span>Text</span><textarea class="input vt-letter" name="text" rows="16" spellcheck="false">${letter.text}</textarea></label>
    <div class="sheet-actions">
      <button type="button" class="btn" data-action="copy">${icon("copy")} Kopieren</button>
      <a class="btn primary" data-action="mail" href="mailto:">${icon("mail")} Als E-Mail</a>
    </div>
    <p class="small muted mt-2">Online abgeschlossene Verträge kannst du auch über den Kündigungsbutton auf der Website des Anbieters kündigen.
      ${c.user_state !== "cancelled" ? html`Abgeschickt? <button type="button" class="linklike" data-action="mark-cancelled">Als gekündigt markieren</button>` : ""}</p>`);
  const subject = $("[name=subject]", s.element);
  const text = $("[name=text]", s.element);
  on(s.element, "click", "[data-action=copy]", () => copyText(`${subject.value}\n\n${text.value}`));
  on(s.element, "click", "[data-action=mail]", (_e, link) => {
    link.href = `mailto:?subject=${encodeURIComponent(subject.value)}&body=${encodeURIComponent(text.value)}`;
  });
  on(s.element, "click", "[data-action=mark-cancelled]", () => {
    s.close();
    onMarkCancelled();
  });
}

async function renderDetail(view, route, app, listeners) {
  const id = Number(route.parts[1]);
  const state = { c: null };
  mount(view, skeleton(6));

  const load = async () => {
    let c;
    try {
      c = await api.get(`/api/contracts/${id}`);
    } catch (error) {
      if (error.status === 404) {
        mount(view, html`<a class="vt-back" href="#/vertraege">${icon("left")} Verträge &amp; Abos</a>
          <div class="card">${emptyState("contract", "Vertrag nicht gefunden", "Vielleicht wurde er gelöscht oder neu erkannt.", html`<a class="btn" href="#/vertraege">Zur Übersicht</a>`)}</div>`);
        state.c = null;
        return;
      }
      throw error;
    }
    state.c = c;
    mount(view, detailMarkup(c, tabOf(c)));
    drawBookingChart(view, c);
  };
  const reload = async () => {
    try {
      await load();
    } catch (error) {
      showError(error);
    }
  };
  await load();

  const termValues = (form) => ({ cancel_notice_days: form.cancel_notice_days.value.trim(), term_end: form.term_end.value });
  const termChanges = (form) => {
    const c = state.c;
    const values = termValues(form);
    const body = {};
    if (values.cancel_notice_days !== String(c.cancel_notice_days ?? "")) body.cancel_notice_days = values.cancel_notice_days === "" ? null : Number(values.cancel_notice_days);
    if (values.term_end !== (c.term_end || "")) body.term_end = values.term_end || null;
    return body;
  };

  listeners.push(
    on(view, "click", "[data-state]", async (_e, button) => {
      const c = state.c;
      const next = button.dataset.state;
      if (next === "cancelled") return cancelSheet(c, reload);
      if (next === "ignored") {
        const ok = await confirmDialog(
          "Kein Vertrag?",
          `${c.name} zählt dann nicht mehr zu deinen ${c.direction === "in" ? "regelmäßigen Einnahmen" : "Fixkosten"}, und die Prognose rechnet nicht mehr mit diesen Zahlungen. Du kannst das jederzeit zurücksetzen.`,
          { confirm: "Kein Vertrag" },
        );
        if (!ok) return;
      }
      const messages = { confirmed: "Bestätigt.", ignored: "Als „Kein Vertrag“ markiert.", "": "Zurückgesetzt." };
      await busy(button, async () => {
        try {
          await patchContract(c.id, { user_state: next }, messages[next]);
          await reload();
        } catch (error) {
          showError(error);
        }
      });
    }),
    on(view, "click", "[data-action=rename]", () => renameSheet(state.c, reload)),
    on(view, "click", "[data-action=category]", async () => {
      const c = state.c;
      const picked = await pickCategory({ current: c.category_id, kind: c.direction === "in" ? "income" : "expense", title: "Kategorie für den Vertrag" });
      if (!picked || picked === c.category_id) return;
      try {
        await patchContract(c.id, { user_category_id: picked }, "Kategorie geändert.");
        await reload();
      } catch (error) {
        showError(error);
      }
    }),
    on(view, "input", "[data-form=term]", (_e, form) => {
      const values = termValues(form);
      mount($("[data-deadline]", form), deadlineInfo(state.c, values));
      $("[data-save-term]", form).disabled = !Object.keys(termChanges(form)).length;
    }),
    on(view, "submit", "[data-form=term]", async (event, form) => {
      event.preventDefault();
      const body = termChanges(form);
      if (!Object.keys(body).length) return;
      if (body.cancel_notice_days !== undefined && body.cancel_notice_days !== null && (!Number.isInteger(body.cancel_notice_days) || body.cancel_notice_days < 0)) {
        return toast("Bitte die Frist in ganzen Tagen angeben.", { error: true });
      }
      await busy(event.submitter, async () => {
        try {
          await patchContract(state.c.id, body, "Gespeichert.");
          await reload();
        } catch (error) {
          showError(error);
        }
      });
    }),
    on(view, "click", "[data-action=letter]", (_e, button) =>
      busy(button, () => letterSheet(state.c, { onMarkCancelled: () => cancelSheet(state.c, reload) })),
    ),
    on(view, "input", "[data-form=note]", (_e, form) => {
      $("[data-save-note]", form).disabled = form.note.value.trim() === (state.c.note || "").trim();
    }),
    on(view, "submit", "[data-form=note]", async (event, form) => {
      event.preventDefault();
      const note = form.note.value.trim();
      await busy(event.submitter, async () => {
        try {
          // An empty note is sent as a single space: the API turns "" into NULL, which the column refuses.
          await patchContract(state.c.id, { note }, note ? "Notiz gespeichert." : "Notiz gelöscht.");
          await reload();
        } catch (error) {
          showError(error);
        }
      });
    }),
    on(view, "click", "[data-tx]", (_e, row) => openTransaction(Number(row.dataset.tx), { onChange: reload })),
    on(view, "click", "[data-action=delete]", async (_e, button) => {
      const c = state.c;
      if (!(await confirmDialog("Vertrag löschen?", `${c.name} wird aus deinen Verträgen und der Prognose entfernt. Buchungen bleiben erhalten.`, { confirm: "Löschen", danger: true }))) return;
      await busy(button, async () => {
        try {
          await api.del(`/api/contracts/${c.id}`);
          invalidateCaches();
          toast("Vertrag gelöscht.");
          app.navigate(`#/vertraege${c.direction === "in" ? "?tab=in" : ""}`);
        } catch (error) {
          showError(error);
        }
      });
    }),
  );
}

// ---------------------------------------------------------------------------- entry

export async function render(view, route, app) {
  const listeners = [];
  const cleanup = () => listeners.forEach((off) => off());
  try {
    if (route.parts[1] && /^\d+$/.test(route.parts[1])) await renderDetail(view, route, app, listeners);
    else await renderList(view, route, app, listeners);
  } catch (error) {
    cleanup();
    throw error;
  }
  return cleanup;
}
