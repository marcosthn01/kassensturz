// Übersicht `#/start` (design-spec §1.2, §5.2): „Wie viel kann ich bis zum Gehalt noch ausgeben?"
//
// One call, GET /api/overview; the caps of §1.2 come from the server. Fixed section order:
// security banner (overview.security.red), attention rows, hero, Prognose card, „Diese Woche",
// „Hinweise", „Einrichten", „Budgets", „Konten", trust line.
//
// One source of truth for dates: `forecast.period` (salary day = `period.salary_date`), see
// prognose.js. Third-party text (contract, counterparty and merchant names, Hinweis subjects) is only
// ever shown as data in its own row or as „Betrifft: …", never inside a sentence.
// Read-only: nothing here moves money. The only writes are settings, „Ist das dein Gehalt?",
// hiding a Hinweis and loading the sample data.

import { api } from "../lib/api.js";
import { lineChart, meter, sentence } from "../lib/charts.js";
import {
  avatar, busy, CHEVRON, dateTile, demoAllowed, disclosure, emptyState, focusTitle, group, groupHead, hero, html, icon, iconTile, mount, on, pageHeader, row,
  section, setHeroExplain, sheet, showError, skeleton, tag, toast,
} from "../lib/dom.js";
import { ACCOUNT_TYPES, agoShort, dateShortDE, eur, eurWhole, isoDate, monthLabel, timeHM, todayISO, weekdayShort } from "../lib/format.js";
import { showHomeScreenHelp } from "../lib/onboarding.js";
import { enablePush, IOS_ALLOW_STEPS, isIOS, PUSH_HELP, PUSH_REENABLE_TEXT, pushNeedsReenable, pushStatus } from "../lib/push.js";
import { attentionRows, budgetSummaryRow, budgetWords, needsAttention } from "../lib/shared.js";
import { collapse, hintRow, validHint, wireHints } from "./hinweise.js";
import { dayWord, errorNotice, heroStatus, lateSentence, nearDay, openCalcSheet, periodText, salaryIndexOf, salaryLate } from "./prognose.js";

export const css = "start";
export const shell = 2;

const ISO = /^\d{4}-\d{2}-\d{2}$/;
const isCents = (value) => typeof value === "number" && Number.isFinite(value);
const idOk = (value) => /^\d{1,9}$/.test(String(value ?? ""));
const list = (value) => (Array.isArray(value) ? value : []);
const wholeNumber = (cents) => eurWhole(cents).replace(/\s?€$/, "");

// ---------------------------------------------------------------------------- top: banner, attention

/** Red self-check results (api-contract §3.2 `security.red`, §3.19): not dismissible in the app. */
function securityBanners(red) {
  const items = list(red).filter((c) => c && typeof c.title === "string");
  if (!items.length) return "";
  return html`<div class="st-banners" role="region" aria-label="Sicherheit">${items.map((c) => html`
    <div class="callout alert st-banner">${icon("exclamation-circle")}<div>
      <div class="title">${c.title}</div>
      ${c.detail ? html`<div class="text">${c.detail}</div>` : ""}
      ${c.fix ? html`<div class="text st-fix">Lösung: ${c.fix}</div>` : ""}
      <a class="btn small st-banner-link" href="#/einstellungen/sicherheit">Ansehen</a>
    </div></div>`)}</div>`;
}


// ---------------------------------------------------------------------------- hero and Prognose card

/** Shared everyday accounts that count into „Noch frei" (overview `liquid.accounts`, shared = 1). */
function sharedLiquid(data) {
  return list(data?.liquid?.accounts).filter((a) => a && Number(a.shared) === 1 && isCents(a.balance));
}

function heroBlock(f, words, data) {
  // A shared Alltagskonto counts in: the hero says so in a sentence of its own (W16, D17: „Das
  // Gemeinschaftskonto (3.128 €) zählt mit."). Excluding it stays the „Zählt zu Alltagskonten" switch on the account's page.
  const shared = sharedLiquid(data);
  const sum = shared.reduce((total, a) => total + a.balance, 0);
  const sharedLine = shared.length
    ? html`<span class="st-shared-line">${shared.length === 1 ? "Das Gemeinschaftskonto" : `Die ${shared.length} Gemeinschaftskonten`} (${eurWhole(sum)}) ${shared.length === 1 ? "zählt" : "zählen"} mit.</span>`
    : "";
  const text = words.late ? lateSentence(words.late) : "Miete, Abos und Sparraten sind abgezogen.";
  return hero({
    label: words.heroLabel,
    cents: f.free,
    size: "lg",
    status: heroStatus(f, words),
    explain: html`${text}${sharedLine}`,
    link: { label: "Wie rechnet Kassensturz das?", action: "explain" },
  });
}

function curvePoints(f, days) {
  return list(f.curve)
    .filter((p) => p && ISO.test(p.date || "") && isCents(p.balance))
    .slice(0, days + 1)
    .map((p) => ({ x: p.date, y: p.balance, events: list(p.events).filter((e) => e && typeof e === "object") }));
}

function forecastCard(f) {
  if (!list(f.accounts).length) return "";
  const days = Math.max(1, Math.min(60, curvePoints(f, 60).length - 1));
  return html`<div class="card st-forecast">
    <a class="card-link" href="#/start/prognose"><span><span class="t">Prognose</span><span class="s"> · Alltagskonten, ${days} Tage</span></span>${CHEVRON}</a>
    <div class="st-chart" data-forecast></div>
  </div>`;
}

function drawForecast(view, f, words, app) {
  const host = view.querySelector("[data-forecast]");
  if (!host) return;
  const points = curvePoints(f, 60);
  if (points.length < 2) return;
  const markers = [];
  // The salary marker sits on the curve's salary event (is_salary), not on a date guessed here; a late
  // salary has no day, so it gets no marker and no „Gehalt am …" (W01).
  const salaryIndex = words.late ? -1 : salaryIndexOf(points);
  const salaryDate = words.late ? "" : salaryIndex >= 0 ? points[salaryIndex].x : words.salaryDate;
  // One caption in time order with the one amount it needs („Tiefster Stand 5.706 € am 23. Dez. · Gehalt
  // am 24. Dez.", W15): the compact line has no axis, so the lowest point says its amount.
  const onDay = (iso) => {
    const word = dayWord(iso);
    return /^\d/.test(word) ? `am ${word}` : word;
  };
  if (salaryIndex >= 0) markers.push({ index: salaryIndex, label: `Gehalt ${onDay(salaryDate)}` });
  const low = f.period_lowest;
  const lowIndex = low && ISO.test(low.date || "") ? points.findIndex((p) => p.x === low.date) : -1;
  if (lowIndex >= 0 && lowIndex !== salaryIndex) markers.push({ index: lowIndex, label: `Tiefster Stand ${eurWhole(low.balance)} ${onDay(low.date)}` });
  const parts = [];
  if (lowIndex >= 0) parts.push(`tiefster Stand ${eurWhole(low.balance)} am ${dateShortDE(low.date)}`);
  if (salaryDate) parts.push(`Gehalt am ${dateShortDE(salaryDate)}`);
  const wide = window.matchMedia?.("(min-width: 1000px)").matches;
  lineChart(host, {
    points,
    height: wide ? 120 : 84,
    axis: "none",
    markers,
    format: (v) => eurWhole(v),
    // The card's link opens the Prognose; the chart's name is only its answer.
    ariaLabel: sentence(`Prognose${parts.length ? `: ${parts.join(", ")}` : ""}`),
    onScrub: (point) => setHeroExplain(view, point ? `${weekdayShort(point.x)}, ${dateShortDE(point.x)}: ${eurWhole(point.y)} auf den Alltagskonten` : null),
    onTap: () => app.navigate("#/start/prognose"),
  });
}

// ---------------------------------------------------------------------------- Diese Woche, Hinweise

function weekSection(data) {
  const items = list(data.upcoming_week).filter((e) => e && ISO.test(e.date || "") && isCents(e.amount));
  const rows = items.map((e) => row({
    lead: dateTile(e.date),
    title: e.name || "Vertrag",
    // The tile shows the date; the meta names the day only as „heute", „morgen", „in 3 Tagen" (W17).
    meta: [nearDay(e.date), e.is_salary ? "Gehalt" : e.category || "Ohne Kategorie"].filter(Boolean).join(" · "),
    amount: e.amount,
    href: idOk(e.contract_id) ? `#/vertraege/${Number(e.contract_id)}` : undefined,
  }));
  // `upcoming_week` holds the next 7 days (today included), not the calendar week (W47).
  return section({
    title: "Nächste 7 Tage",
    link: { label: "Alle", href: "#/start/prognose", aria: "Alle Zahlungen der nächsten 7 Tage" },
    body: group(rows.length ? rows : [row({ title: "In den nächsten 7 Tagen wird nichts Festes abgebucht.", kind: "plain", cls: "st-quiet" })]),
  });
}

function hintsSection(data) {
  const count = Number(data.hints_count) || 0;
  const hints = list(data.hints).filter(validHint).slice(0, 2);
  if (count <= 0 || !hints.length) return "";
  return section({
    title: "Hinweise",
    link: count > 2 ? { label: `Alle ${count}`, href: "#/start/hinweise", aria: `Alle ${count} Hinweise` } : undefined,
    body: group(hints.map((item) => hintRow(item)), { cls: "hints" }),
    id: "st-hints",
  });
}

// ---------------------------------------------------------------------------- Einrichten (§4.24)

function pushStep(status) {
  const base = { key: "push", title: "Mitteilungen einschalten" };
  if (status === "on") return { ...base, done: true, meta: "Erledigt" };
  // Not possible here: counted as done (nothing left to do on this device), but drawn with a grey dash, not a check.
  if (status === "unsupported") return { ...base, done: true, na: true, meta: "Auf diesem Gerät nicht möglich" };
  // Switched off in the settings: still open, with the way to allow it (W06).
  if (status === "denied") {
    return { ...base, done: false, meta: isIOS() ? "In den iPhone-Einstellungen erlauben" : "Im Browser erlauben", button: "So geht’s", action: "push-denied" };
  }
  // One line each next to the step's button (design-spec §1.2: the Übersicht stays short).
  if (status === "needs-install") return { ...base, done: false, meta: "Erst auf den Home-Bildschirm", button: "So geht’s", action: "homescreen" };
  return { ...base, done: false, meta: "Direkt aufs Handy", button: "Einschalten", action: "push" };
}

async function readPushStatus() {
  try {
    return await pushStatus();
  } catch {
    return "unsupported";
  }
}

async function setupSteps(data, status) {
  const s = data.setup || {};
  if (data.test_instance || s.dismissed) return null;
  const candidate = s.salary_candidate && isCents(s.salary_candidate.amount) ? s.salary_candidate : null;
  const day = candidate && Number.isInteger(candidate.day) && candidate.day >= 1 && candidate.day <= 31 ? candidate.day : null;
  const steps = [
    {
      key: "connect", title: "Konto verbinden", done: Boolean(s.has_real_account),
      meta: "Einmal am Mac einrichten", button: "Verbinden", href: "#/konten/verbinden",
    },
    {
      key: "salary", title: "Gehalt bestätigen", done: Boolean(s.salary_confirmed),
      // The payer's name is third-party text: it is shown in the sheet as a row, not in this sentence.
      // A question, not a fact: „um den 27." leaves room for a weekend or holiday shift (design-spec §4.24).
      meta: candidate ? `${eurWhole(candidate.amount)}${day ? ` um den ${day}.` : ""} – ist das dein Gehalt?` : "Noch kein Gehalt erkannt.",
      button: candidate ? "Ansehen" : "Festlegen", action: "salary",
    },
    pushStep(status),
  ];
  for (const step of steps) if (step.done && step.key !== "push") step.meta = "Erledigt";
  return steps.some((step) => !step.done) ? steps : null;
}

function stepRow(step, current) {
  const state = step.na ? "na" : step.done ? "done" : "";
  const lead = html`<span class="check-circle ${state}" aria-hidden="true">${icon("check", { stroke: 3 })}</span>`;
  const body = html`<span class="body"><span class="title">${step.title}</span><span class="meta wrap">${step.meta}</span></span>`;
  if (step.done) return html`<div class="item done">${lead}${body}</div>`;
  if (current) {
    const button = step.href
      ? html`<a class="btn small" href="${step.href}">${step.button}</a>`
      : html`<button type="button" class="btn small" data-step="${step.action}">${step.button}</button>`;
    return html`<div class="item is-next">${lead}${body}${button}</div>`;
  }
  // Every other open step gets a chevron, whether it opens a page or a sheet (design-spec §4.24).
  if (step.href) return html`<a class="item" href="${step.href}">${lead}${body}${CHEVRON}</a>`;
  return html`<button type="button" class="item" data-step="${step.action}">${lead}${body}${CHEVRON}</button>`;
}

function setupSection(steps) {
  if (!steps) return "";
  const done = steps.filter((s) => s.done).length;
  const currentKey = steps.find((s) => !s.done)?.key;
  // „Ausblenden" sits where every other section has its link, so the block stays one row shorter.
  return html`<section class="section st-setup" data-setup aria-labelledby="st-setup-title">
    <div class="section-head"><h2 id="st-setup-title">Einrichten <span class="section-count">${done} von ${steps.length}</span></h2>
      <button type="button" class="section-link" data-setup-hide>Ausblenden</button></div>
    <div class="group checklist">${steps.map((s) => stepRow(s, s.key === currentKey))}</div>
  </section>`;
}

/** „So geht’s" for Mitteilungen that are switched off in the settings (W06). */
function openPushDeniedSheet() {
  const body = isIOS()
    ? html`<ol class="st-steps">${IOS_ALLOW_STEPS.map((step) => html`<li>${step}</li>`)}</ol>
      <p class="section-foot">Danach zeigt die Übersicht hier „Einschalten“.</p>`
    : html`<p class="sheet-sub">${PUSH_HELP.denied}</p>`;
  return sheet("Mitteilungen erlauben", body, { detent: "auto" });
}

/** The subscription did not survive the new login: one calm row at the top with „Wieder einschalten" (W06). */
function pushNotice() {
  if (!pushNeedsReenable()) return "";
  return html`<div class="callout st-push-notice" role="status">${icon("bell")}<div><div class="title">${PUSH_REENABLE_TEXT}</div>
    <button type="button" class="btn small st-push-again" data-push-again>Wieder einschalten</button></div></div>`;
}

// ---------------------------------------------------------------------------- Gehalt sheet (§5.2)

function incomeRow(contract) {
  const amount = isCents(contract.amount_cents) ? contract.amount_cents : contract.amount;
  return html`<button type="button" class="item" data-salary-pick="${contract.id}">
    ${avatar("einnahmen", "income")}
    <span class="body"><span class="title">${contract.name || "Einnahme"}</span>
      <span class="meta">${contract.meta || ""}</span></span>
    <span class="end"><span class="amount pos">${eur(amount, { sign: true })}</span></span>
  </button>`;
}

function openSalarySheet(found, { onDone }) {
  const FOOTER = "Kassensturz rechnet „Noch frei“ bis zum nächsten Gehalt. Ohne festes Gehalt rechnet es bis zum Monatsende.";
  const candidate = found && idOk(found.contract_id) && isCents(found.amount) ? found : null;
  const day = candidate && Number.isInteger(candidate.day) && candidate.day >= 1 && candidate.day <= 31 ? candidate.day : null;
  const top = candidate
    ? html`<div class="group"><div class="item">${avatar("einnahmen", "income")}<span class="body"><span class="title">${candidate.name || "Einnahme"}</span>
        <span class="meta">${eur(candidate.amount)}${day ? ` · jeden Monat am ${day}.` : ""}</span></span></div></div>
      <p class="st-question">Ist das dein Gehalt?</p>`
    : html`<p class="sheet-sub">Kassensturz hat noch kein Gehalt erkannt. Wähle deine regelmäßige Einnahme aus der Liste.</p>`;
  const s = sheet("Dein Gehalt", html`
    ${top}
    <div class="st-salary-list" data-salary-list ${candidate ? "hidden" : ""}></div>
    <p class="section-foot">${FOOTER}</p>`, {
    detent: "auto",
    foot: html`
      ${candidate ? html`<button type="button" class="btn primary block" data-salary-yes>Ja, das ist mein Gehalt</button>
        <button type="button" class="btn plain" data-salary-other>Anderes wählen</button>` : ""}
      <button type="button" class="btn plain" data-salary-none>Ich bekomme kein festes Gehalt</button>`,
  });
  const box = s.element.querySelector("[data-salary-list]");
  let saving = false;

  const save = async (button, request, message) => {
    if (saving) return;
    saving = true;
    try {
      await busy(button, request);
      s.close();
      toast(message);
      onDone?.();
    } catch (error) {
      if (!error?.cancelled) showError(error);
    } finally {
      saving = false;
    }
  };
  const confirmSalary = (button, id) => idOk(id) && save(button, () => api.patch(`/api/contracts/${Number(id)}`, { is_salary: true }), "Gehalt bestätigt.");

  const showList = async () => {
    box.hidden = false;
    mount(box, skeleton(2));
    let items = [];
    try {
      const data = await api.get("/api/contracts");
      items = list(data?.items).filter((c) => c && idOk(c.id) && c.direction === "in" && c.status !== "ended" && c.user_state !== "ignored");
    } catch (error) {
      if (!error?.cancelled) showError(error);
      box.hidden = true;
      return;
    }
    mount(box, items.length
      ? html`${groupHead("Regelmäßige Einnahmen")}
        <div class="group">${items.map((c) => incomeRow({ ...c, meta: c.interval_label || "" }))}</div>`
      : html`<p class="sheet-sub">Kassensturz hat noch keine regelmäßige Einnahme erkannt.</p>`);
    s.setDetent("large");
  };

  on(s.element, "click", "[data-salary-yes]", (_e, button) => confirmSalary(button, candidate?.contract_id));
  on(s.element, "click", "[data-salary-other]", (_e, button) => {
    button.hidden = true;
    showList();
  });
  on(s.element, "click", "[data-salary-pick]", (_e, button) => confirmSalary(button, button.dataset.salaryPick));
  on(s.element, "click", "[data-salary-none]", (_e, button) => save(button,
    () => api.patch("/api/settings", { period_mode: "calendar", salary_confirmed: true }),
    "Ab jetzt rechnet Kassensturz bis zum Monatsende."));
  if (!candidate) showList();
  return s;
}

// ---------------------------------------------------------------------------- Budgets, Konten

function budgetsSection(data, f) {
  const count = Number(data.budgets_count) || 0;
  if (count <= 0) return "";
  const period = f?.period || {};
  const tick = period.days_total > 0 ? Math.min(1, Math.max(0, (Number(period.days_elapsed) || 0) / period.days_total)) : null;
  const risk = list(data.budgets_at_risk).filter((b) => b && (b.state === "over" || b.state === "warn") && isCents(b.available)).slice(0, 2);
  const rows = risk.map((b) => {
    const spent = Number(b.spent) || 0;
    const ratio = b.available > 0 ? spent / b.available : 1;
    // Whole euros in sentences (§1.5), the same words as Ausgaben and Budgets; the meter is only a picture of them.
    const { meta } = budgetWords(b);
    const over = b.state === "over";
    // The state tag sits on the title line, so the meter and its text get the full width.
    return html`<a class="item st-budget" href="#/ausgaben/budgets">
      ${avatar(b.group_key, b.icon)}
      <span class="body"><span class="st-budget-head"><span class="title">${b.name || "Budget"}</span>${over ? tag("critical", "überschritten") : tag("warning", "wird knapp")}</span>
        ${meter(ratio, over ? "over" : "warn", tick, { dense: true, hidden: true })}
        <span class="meta">${meta}</span></span>
      ${CHEVRON}</a>`;
  });
  const rest = count - risk.length;
  // D08: the same summary row and words as on Ausgaben („Alle 4 Budgets · zusammen noch 1.317 € übrig · im Plan").
  if (!risk.length) rows.push(budgetSummaryRow({ count, left: isCents(data.budgets_left) ? data.budgets_left : null, cls: "st-budget-sum" }));
  // The other budgets are reached through „Alle 4" in the head, not an extra row: the Übersicht stays
  // within 1,950 px (design-spec §1.2) and shows only the budgets that need a look.
  return section({
    title: "Budgets",
    link: { label: rest > 0 && risk.length ? `Alle ${count}` : "Alle", href: "#/ausgaben/budgets" },
    body: group(rows),
    foot: risk.length && tick !== null ? "Der Strich zeigt, wo du heute stehen dürftest." : "",
  });
}

function accountRow(a) {
  const balance = isCents(a.balance) ? a.balance : null;
  const minus = balance !== null && balance < 0 && a.type !== "credit";
  const meta = [ACCOUNT_TYPES[a.type] || "Konto"];
  if (a.connection_last_sync_at) meta.push(agoShort(a.connection_last_sync_at));
  return row({
    title: a.name || "Konto",
    titleGlyph: a.shared ? html`<span class="shared-glyph" role="img" aria-label="Gemeinschaftskonto">${icon("shared", { size: 14 })}</span>` : null,
    meta: meta.join(" · "),
    amount: balance === null ? "–" : eur(balance),
    amountTone: minus ? "alert" : "",
    href: idOk(a.id) ? `#/konten/${Number(a.id)}` : undefined,
  });
}

function goalRow(goal) {
  if (goal && idOk(goal.id) && isCents(goal.target) && goal.target > 0) {
    const saved = isCents(goal.saved) ? goal.saved : 0;
    const progress = Math.max(0, Math.min(1, saved / goal.target));
    const tick = goal.deadline && isCents(goal.expected_now) ? Math.max(0, Math.min(1, goal.expected_now / goal.target)) : null;
    const meta = [`${wholeNumber(saved)} von ${eurWhole(goal.target)}`];
    // „109 € pro Monat bis Juni 2027" – not „noch 109 € im Monat", which reads as „still this month" (W21).
    const month = /^\d{4}-\d{2}/.test(String(goal.deadline_month || goal.deadline || "")) ? String(goal.deadline_month || goal.deadline).slice(0, 7) : "";
    const until = month ? monthLabel(month) : "";
    // A deadline that is over (QA-10: `status: "overdue"`, no rate) says so instead of a monthly rate.
    const overdue = goal.status !== "done" && (goal.status === "overdue" || (month && month < todayISO().slice(0, 7)));
    if (overdue) meta.push(`Zieldatum vorbei – noch ${eurWhole(Math.max(0, goal.target - saved))}`);
    else if (isCents(goal.per_month_needed) && goal.per_month_needed > 0) meta.push(`${eurWhole(goal.per_month_needed)} pro Monat${until ? ` bis ${until}` : ""}`);
    // D08: the same lead style as „Alltagskonten" above it (an icon tile).
    return html`<a class="item st-goal" href="#/konten/ziel/${Number(goal.id)}">
      ${iconTile(goal.icon || "target")}
      <span class="body"><span class="title">${goal.name || "Sparziel"}</span>
        ${meter(progress, "ok", tick, { dense: true, hidden: true })}
        <span class="meta">${meta.join(" · ")}</span></span>
      ${CHEVRON}</a>`;
  }
  return row({
    lead: iconTile("target"),
    title: "Sparziel anlegen",
    meta: "Urlaub, Umzug, neues Rad – Kassensturz rechnet, wie viel du pro Monat brauchst.",
    href: "#/konten/ziel/neu",
    cls: "st-goal-new",
  });
}

function accountsSection(data) {
  const liquid = data.liquid || {};
  const accounts = list(liquid.accounts).filter((a) => a && idOk(a.id));
  const total = isCents(liquid.total) ? liquid.total : 0;
  const rows = [];
  if (accounts.length) {
    rows.push(disclosure({
      lead: iconTile("bank"),
      title: "Alltagskonten",
      meta: `${accounts.length} ${accounts.length === 1 ? "Konto" : "Konten"}`,
      amount: eur(total),
      body: html`${accounts.map(accountRow)}${row({ title: "Alle Konten", href: "#/konten", cls: "st-all" })}`,
      id: "st-liquid",
    }));
  }
  rows.push(goalRow(data.goal_top));
  return section({ title: "Konten", link: { label: "Alle", href: "#/konten" }, body: group(rows, { cls: "st-accounts" }) });
}

// ---------------------------------------------------------------------------- trust line (§4.25)

function localDay(isoUtc) {
  const text = String(isoUtc || "");
  const date = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(text) ? text : `${text}Z`);
  return Number.isNaN(date.getTime()) ? null : { date, day: isoDate(date) };
}

function trustLine(data) {
  if (list(data.attention).length) return "";
  // „Beispieldaten" stands in the demo pill at the top already: say it once (W48, design-spec §1.2 length).
  if (data.demo) return "";
  if (list(data.jobs).length) return html`<p class="trust-line" role="status"><span class="spinner" aria-hidden="true"></span><span>Wird aktualisiert …</span></p>`;
  if (!(Number(data.connections_count) > 0)) return "";
  const button = html`<button type="button" class="btn plain" data-sync>Aktualisieren</button>`;
  const last = data.last_sync_at ? localDay(data.last_sync_at) : null;
  if (!last) return html`<p class="trust-line"><span>Noch nicht abgerufen</span>${button}</p>`;
  const hours = (Date.now() - last.date.getTime()) / 3600000;
  if (hours > 48) return html`<p class="trust-line"><span>Stand: ${agoShort(data.last_sync_at)}</span>${button}</p>`;
  const yesterday = new Date();
  yesterday.setDate(yesterday.getDate() - 1);
  const word = last.day === todayISO() ? "heute" : last.day === isoDate(yesterday) ? "gestern" : dateShortDE(last.day);
  return html`<p class="trust-line"><span>Stand: ${word}, ${timeHM(data.last_sync_at)} · alle Konten aktuell</span>${button}</p>`;
}

// ---------------------------------------------------------------------------- states

function noData(data, { demo = true } = {}) {
  // OWN-01 (lead decision 2): on the owner's Mac no sample data, so no button for it.
  let actions = html`<a class="btn primary block" href="#/konten/verbinden">Konto verbinden</a>`;
  if (data.test_instance) actions = demo ? html`<button type="button" class="btn primary block" data-demo>Erst mit Beispieldaten ansehen</button>` : "";
  else if (demo) actions = html`${actions}<button type="button" class="btn plain" data-demo>Erst mit Beispieldaten ansehen</button>`;
  return html`<div class="st-empty">${emptyState({
    icon: "wallet",
    title: "Noch keine Konten",
    text: data.test_instance
      ? "In der Testversion probierst du Kassensturz mit Beispieldaten aus. Bankverbindungen sind hier aus."
      : "Deine Bank verbindest du einmal am Mac – Kassensturz kann dort nur lesen. Danach siehst du hier, wie viel bis zum Gehalt noch frei ist.",
    action: actions ? html`<div class="st-empty-actions">${actions}</div>` : "",
  })}</div>`;
}

// ---------------------------------------------------------------------------- render

export async function render(view, _route, app) {
  mount(view, skeleton("start"));
  view.classList.add("wide", "st-page");
  let data;
  try {
    data = await api.get("/api/overview");
  } catch (error) {
    if (error?.cancelled) return null;
    mount(view, html`${pageHeader({ title: "Übersicht" })}${errorNotice("Die Übersicht konnte nicht geladen werden.", error)}`);
    on(view, "click", "[data-retry]", () => app.refresh());
    return null;
  }
  data = data && typeof data === "object" ? data : {};
  // Attention rows (§4.22, lib/shared.js): status_kind auth_needed, error or setup; „Ansehen" only opens the list.
  const attention = list(data.attention).filter(needsAttention);
  const f = data.has_data ? data.forecast : null;
  const words = periodText(f?.period, { late: salaryLate(f) });
  const header = pageHeader({
    title: "Übersicht",
    // The hero label already says what the number is; the subtitle gives the period from the first visit (W47).
    subtitle: f ? (words.context || words.explain) : "So viel Geld ist bis zum nächsten Gehalt noch frei.",
    // The gear dot: a connection needs the owner (auth_needed, error or setup), the same connections the
    // attention rows and the Einstellungen row „Bankverbindungen" show; gearLabel() words it for all three.
    attention: attention.length,
  });
  const top = html`${securityBanners(data.security?.red)}${attentionRows(attention)}${data.has_data && f ? pushNotice() : ""}`;

  if (!data.has_data || !f) {
    mount(view, html`${header}${top}${data.has_data ? errorNotice("Die Übersicht konnte nicht geladen werden.") : noData(data, { demo: demoAllowed(app.state) })}`);
    on(view, "click", "[data-retry]", () => app.refresh());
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

  const push = await readPushStatus();
  const steps = await setupSteps(data, push);
  mount(view, html`
    ${header}
    ${top}
    <div class="st-grid">
      <div class="st-main">
        ${heroBlock(f, words, data)}
        ${forecastCard(f)}
        ${weekSection(data)}
      </div>
      <div class="st-side">
        ${hintsSection(data)}
        ${setupSection(steps)}
        ${budgetsSection(data, f)}
        <div class="st-accounts-slot" data-accounts-slot>${accountsSection(data)}</div>
        ${trustLine({ ...data, attention })}
      </div>
    </div>
  `);

  // Desktop (≥ 1000 px): the Konten section goes into whichever column lets both columns end at about the
  // same height (W16) – the left one when the right one is the longer, as with open Einrichten steps and
  // Hinweise. On the phone it stays in the order of design-spec §1.2.
  const desktop = window.matchMedia?.("(min-width: 1000px)");
  const placeAccounts = () => {
    const slot = view.querySelector("[data-accounts-slot]");
    const main = view.querySelector(".st-main");
    const side = view.querySelector(".st-side");
    if (!slot || !main || !side) return;
    const toSide = () => {
      if (slot.parentElement !== side) side.insertBefore(slot, side.querySelector(".trust-line") || null);
    };
    toSide();
    if (!desktop?.matches) return;
    const left = main.getBoundingClientRect().height;
    const right = side.getBoundingClientRect().height;
    const own = slot.getBoundingClientRect().height;
    if (Math.abs(left + own - (right - own)) < Math.abs(left - right)) main.append(slot);
  };
  desktop?.addEventListener?.("change", placeAccounts);

  // A „denied" switch can change in the iPhone settings while Kassensturz is in the background (W06).
  const recheckPush = async () => {
    if (document.visibilityState !== "visible" || !view.isConnected) return;
    if ((await readPushStatus()) !== push) app.refresh();
  };
  document.addEventListener("visibilitychange", recheckPush);

  drawForecast(view, f, words, app);
  placeAccounts(); // after the chart has its height
  wireHints(view, { items: list(data.hints), onChange: () => app.refresh() });
  on(view, "click", "[data-action=explain]", () => openCalcSheet(f, app));

  // Einrichten: finishing the last open step collapses the section and says so.
  const finish = async (key) => {
    const open = (steps || []).filter((s) => !s.done);
    if (open.length === 1 && open[0].key === key) {
      await collapse(view.querySelector("[data-setup]"));
      toast("Alles eingerichtet");
    }
    await app.refresh();
  };
  on(view, "click", "[data-step=salary]", () => openSalarySheet(data.setup?.salary_candidate || null, { onDone: () => finish("salary") }));
  on(view, "click", "[data-step=homescreen]", () => showHomeScreenHelp());
  on(view, "click", "[data-step=push-denied]", () => openPushDeniedSheet());
  on(view, "click", "[data-push-again]", (_e, button) => {
    // enablePush() handles the step-up itself (security-model §3.11); it must start inside this tap.
    const work = enablePush();
    busy(button, () => work)
      .then(() => {
        toast("Mitteilungen sind wieder an.");
        return app.refresh();
      })
      .catch((error) => {
        if (!error?.cancelled) showError(error);
      });
  });
  on(view, "click", "[data-step=push]", (_e, button) => {
    // enablePush() asks the browser for permission: it has to run right inside this tap.
    const work = enablePush();
    busy(button.classList.contains("btn") ? button : null, () => work)
      .then(() => {
        toast("Mitteilungen sind an.");
        return finish("push");
      })
      .catch((error) => {
        if (!error?.cancelled) showError(error);
      });
  });
  on(view, "click", "[data-setup-hide]", (_e, button) => busy(button, async () => {
    try {
      await api.patch("/api/settings", { setup_dismissed: true });
    } catch (error) {
      if (!error?.cancelled) showError(error);
      return;
    }
    // The focused „Ausblenden" goes with the section: the focus moves to the next section's heading (W10).
    const setupEl = view.querySelector("[data-setup]");
    const next = setupEl?.nextElementSibling?.querySelector?.("h2") || null;
    await collapse(setupEl);
    if (next) focusTitle(next.parentElement);
    else focusTitle(view);
    toast("Einrichten ausgeblendet", {
      action: {
        label: "Rückgängig",
        onClick: async () => {
          try {
            await api.patch("/api/settings", { setup_dismissed: false });
            await app.refresh();
          } catch (error) {
            if (!error?.cancelled) showError(error);
          }
        },
      },
    });
  }));
  return () => {
    desktop?.removeEventListener?.("change", placeAccounts);
    document.removeEventListener("visibilitychange", recheckPush);
  };
}
