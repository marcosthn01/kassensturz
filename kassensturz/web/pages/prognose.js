// Prognose `#/start/prognose` (design-spec §5.3): how the everyday accounts develop until the
// salary and afterwards. Also home of the pieces the Übersicht shares with it: the period words,
// the hero status, the „So rechnet Kassensturz" group and its sheet.
//
// One source of truth for dates: `forecast.period` from GET /api/overview. The salary day is
// always `period.salary_date` (the day after the period ends), never `period.end` and never a
// date computed here, so the hero, the chart marker and every sentence name the same day.

import { api } from "../lib/api.js";
import { lineChart, sentence, tableView } from "../lib/charts.js";
import {
  dateTile, emptyState, group, hero, html, icon, iconTile, mount, on, pageHeader, row, section, segmented, sheet, skeleton,
} from "../lib/dom.js";
import { dateShortDE, eur, eurWhole, MONTHS, relDay, todayISO, weekdayShort } from "../lib/format.js";

export const css = "start";
export const shell = 2;

const BACK = { label: "Übersicht", href: "#/start" };
const RANGES = [30, 60, 120];
const ISO = /^\d{4}-\d{2}-\d{2}$/;
const isCents = (value) => typeof value === "number" && Number.isFinite(value);
const idOk = (value) => /^\d{1,9}$/.test(String(value ?? ""));

/** „heute", „morgen" or „23. Dez." – for captions and sentences that name one day. */
export function dayWord(iso) {
  if (iso === todayISO()) return "heute";
  const word = relDay(iso);
  return word === "morgen" ? word : dateShortDE(iso);
}

/**
 * The salary is late (api-contract §2.6 `forecast.salary_late`, {expected: "YYYY-MM-DD"} or null): the
 * expected date, else "". Then no sentence on the Übersicht or the Prognose names a salary date (W01).
 */
export function salaryLate(f) {
  const late = f && typeof f.salary_late === "object" && f.salary_late ? f.salary_late : null;
  return late && ISO.test(late.expected || "") ? late.expected : "";
}

/** The explain line of both heroes while the salary is late (W01). */
export function lateSentence(expected) {
  // „am 30. Nov." ends the sentence with the month's own dot (never „Nov..", W15).
  return `${sentence(`Erwartet war es am ${dateShortDE(expected)}`)} Kassensturz rechnet bis dahin mit der nächsten Woche.`;
}

/** „heute" … „in 7 Tagen" within a week (past or future), else "" (a date tile shows the date, W17). */
export function nearDay(iso) {
  const word = relDay(iso);
  return /^(heute|morgen|übermorgen|gestern|in \d Tagen|vor \d Tagen)$/.test(word) ? word : "";
}

/** What is likely left at the end of the period: free − usual spending until then (`forecast.usual_rest`), or null. */
export function likelyLeft(f) {
  return isCents(f?.free) && isCents(f?.usual_rest) ? f.free - f.usual_rest : null;
}

/**
 * Everything that depends on the period mode, built only from `forecast.period`:
 * until (sentence part), heroLabel, ok (status word), lowest (Prognose hero label), due (section),
 * explain (subtitle of the Übersicht), context (its later subtitle).
 */
export function periodText(period, { late = "" } = {}) {
  const p = period || {};
  const total = Number(p.days_total) || 0;
  const elapsed = Math.min(total, Math.max(0, Number(p.days_elapsed) || 0));
  const day = total ? ` · Tag ${elapsed} von ${total}` : "";
  const range = ISO.test(p.start || "") && ISO.test(p.end || "") ? `${dateShortDE(p.start)} – ${dateShortDE(p.end)}` : "";
  if (late && p.mode === "salary") {
    // The salary did not come on its day: no date for it anywhere, the calculation runs a week on (W01).
    return {
      mode: "salary", salaryDate: null, late, until: "bis zum Gehalt",
      heroLabel: "Noch frei – dein Gehalt ist noch nicht da", ok: "Gehalt noch nicht da",
      likely: "Voraussichtlich übrig – dein Gehalt ist noch nicht da",
      lowest: "Tiefster Stand bis zum Gehalt", due: "Bis zum Gehalt fällig",
      explain: "So viel Geld ist bis zum Gehalt noch frei.",
      context: "Dein Gehalt ist noch nicht da",
    };
  }
  if (p.mode === "salary" && ISO.test(p.salary_date || "")) {
    const salary = dateShortDE(p.salary_date);
    return {
      mode: "salary", salaryDate: p.salary_date, until: "bis zum Gehalt",
      heroLabel: `Noch frei bis zum Gehalt am ${salary}`, ok: "Reicht bis zum Gehalt",
      likely: "Voraussichtlich übrig bis zum Gehalt",
      lowest: "Tiefster Stand bis zum Gehalt", due: "Bis zum Gehalt fällig",
      explain: "So viel Geld ist bis zum nächsten Gehalt noch frei.",
      context: range ? `Gehaltsmonat ${range}${day}` : "",
    };
  }
  if ((p.mode === "day" || p.mode === "salary") && ISO.test(p.end || "")) {
    const end = dateShortDE(p.end);
    return {
      mode: "day", salaryDate: null, until: `bis zum ${end}`,
      heroLabel: `Noch frei bis zum ${end}`, ok: `Reicht bis zum ${end}`,
      likely: `Voraussichtlich übrig am ${end}`,
      lowest: `Tiefster Stand bis zum ${end}`, due: `Bis zum ${end} fällig`,
      explain: `So viel Geld ist bis zum ${end} noch frei.`,
      context: range ? `Zeitraum ${range}${day}` : "",
    };
  }
  const month = /^\d{4}-(\d{2})$/.exec(p.label_month || "");
  const name = month ? MONTHS[Number(month[1]) - 1] || "" : "";
  return {
    mode: "calendar", salaryDate: null, until: "bis Monatsende",
    heroLabel: "Noch frei bis Monatsende", ok: "Reicht bis Monatsende",
    likely: "Voraussichtlich übrig am Monatsende",
    lowest: "Tiefster Stand bis Monatsende", due: "Bis Monatsende fällig",
    explain: "So viel Geld ist bis zum Monatsende noch frei.",
    context: name ? `${name}${day}` : "",
  };
}

/**
 * Hero status line (§5.2): ok / tight / short, always glyph + word; a late salary is a warning (W01).
 * perDay: false leaves out „du kannst etwa … pro Tag ausgeben" – the Prognose hero shows what is likely left,
 * not „Noch frei", so the clause would contradict its own number there (SW-10).
 */
export function heroStatus(f, words, { perDay = true } = {}) {
  const days = Number(f.period?.days_left) || 0;
  let extra = "";
  if (perDay && isCents(f.per_day) && f.per_day > 0) extra = days === 1 ? `du kannst heute noch ${eurWhole(f.per_day)} ausgeben` : `du kannst etwa ${eurWhole(f.per_day)} pro Tag ausgeben`;
  if (f.status === "short") return { tone: "critical", text: `Es fehlen ${eurWhole(Math.max(0, Number(f.shortfall) || 0))}` };
  if (words.late) return { tone: "warning", text: words.ok, extra };
  if (f.status === "tight") return { tone: "warning", text: "Wenig Spielraum", extra };
  return { tone: "good", text: words.ok, extra };
}

/** The „So rechnet Kassensturz" group (§5.3): label left, amount right; it is also the hero's table view. */
export function calcGroup(f, words) {
  const rows = [
    { label: "Kontostand Alltagskonten", cents: f.balance },
    { label: "Vorgemerkte Zahlungen", cents: f.pending },
    { label: `Erwartete Einnahmen ${words.until}`, cents: f.income_in, income: true },
    // QA-09: no „−0,00 €" when nothing is due any more
    { label: "Noch fällige Verträge und Sparraten", cents: -(Number(f.fixed_out) || 0) || 0 },
  ];
  if (f.buffer > 0) rows.push({ label: "Puffer", cents: -f.buffer });
  // ST-05: the reserve builds up until a yearly payment is due (api-contract §2.6 `reserve`, `reserve_held`).
  if (f.reserve > 0) rows.push({ label: isCents(f.reserve_held) ? "Rücklage für Jahresverträge (angespart)" : "Rücklage für Jahresverträge", cents: -f.reserve });
  const amount = (r) => html`<span class="amount ${r.income && r.cents > 0 ? "pos" : ""}" role="cell">${eur(r.cents, { sign: Boolean(r.income) })}</span>`;
  // After „Noch frei": the usual spending until the end of the period and what is likely left then
  // (W16) – the Prognose hero shows that last number, so hero and table end in the same amount.
  const left = likelyLeft(f);
  const end = ISO.test(f.period?.end || "") ? dateShortDE(f.period.end) : "";
  const pace = isCents(f.pace) && f.pace > 0 ? ` (etwa ${eurWhole(f.pace)} pro Tag)` : "";
  // ST-10: what the pace leaves out (api-contract §2.6 `pace_excluded`), so a big one-off never hides.
  const excluded = paceExcluded(f);
  const usual = left !== null ? html`
    <div class="form-row" role="row"><span class="label" role="rowheader">Übliche Ausgaben ${words.until}${pace}${excluded ? html`<span class="calc-note">Ohne einmalige große Ausgaben (${eurWhole(excluded)})</span>` : ""}</span><span class="amount" role="cell">${eur(-f.usual_rest || 0)}</span></div>
    <div class="form-row total" role="row"><span class="label" role="rowheader">Voraussichtlich übrig${end ? ` am ${end}` : ""}</span><span class="amount ${left < 0 ? "alert" : ""}" role="cell">${eur(left)}</span></div>` : "";
  return html`<div class="group calc" role="table" aria-label="So rechnet Kassensturz">
    ${rows.map((r) => html`<div class="form-row" role="row"><span class="label" role="rowheader">${r.label}</span>${amount(r)}</div>`)}
    <div class="form-row total" role="row"><span class="label" role="rowheader">Noch frei</span><span class="amount ${f.free < 0 ? "alert" : ""}" role="cell">${eur(f.free)}</span></div>
    ${usual}
  </div>`;
}

const CALC_FOOT = "Puffer und Rücklage stellst du unter Einstellungen › Berechnung ein. Welche Konten mitzählen, unter Einstellungen › Konten.";

/** The sum of the one-off big spendings the pace leaves out (`forecast.pace_excluded.amount`, cents > 0), or 0. */
export function paceExcluded(f) {
  const amount = f?.pace_excluded && typeof f.pace_excluded === "object" ? f.pace_excluded.amount : null;
  return isCents(amount) && amount > 0 ? amount : 0;
}

function paceSentence(f, words) {
  if (!isCents(f.pace) || f.pace <= 0) return "";
  const left = likelyLeft(f);
  const end = ISO.test(f.period?.end || "") ? dateShortDE(f.period.end) : "";
  const then = left !== null && end ? ` Dann bleiben am ${end} etwa ${eurWhole(left)}.` : "";
  // „Bis zum Gehalt rechnet Kassensturz mit Ausgaben so wie bisher: etwa 43 € pro Tag. Dann bleiben am 23. Dez. etwa 5.706 €." (W16)
  const until = words.until.charAt(0).toUpperCase() + words.until.slice(1);
  // What the pace leaves out stands in the table right above (ST-10), not a second time here.
  return `${until} rechnet Kassensturz mit Ausgaben so wie bisher: etwa ${eurWhole(f.pace)} pro Tag.${then}`;
}

/** „So rechnet Kassensturz" sheet (§5.3): read-only, close circle; foot „Prognose ansehen" right under the content. */
export function openCalcSheet(f, app) {
  const words = periodText(f.period, { late: salaryLate(f) });
  const pace = paceSentence(f, words);
  const s = sheet("So rechnet Kassensturz", html`
    <p class="sheet-sub">„Noch frei“ ist, was du von deinen Alltagskonten noch ausgeben kannst, wenn ${words.until} alle erwarteten Zahlungen gebucht sind.</p>
    ${calcGroup(f, words)}
    ${pace ? html`<p class="section-foot">${pace}</p>` : ""}
    <p class="section-foot">${CALC_FOOT}</p>`, {
    detent: "auto",
    foot: html`<button type="button" class="btn plain" data-go-prognose>Prognose ansehen</button>`,
  });
  s.element.querySelector("[data-go-prognose]")?.addEventListener("click", () => {
    s.close();
    app.navigate("#/start/prognose");
  });
  return s;
}

// ---------------------------------------------------------------------------- the page

function longRun(f) {
  const runway = f.runway || {};
  if (ISO.test(runway.date || "")) {
    const days = Number(runway.days);
    const when = days === 1 ? "morgen" : days > 1 ? `in ${days} Tagen` : relDay(runway.date);
    return `Wenn du so weitermachst, reicht dein Geld bis zum ${dateShortDE(runway.date)} (${when}).`;
  }
  if (!isCents(f.monthly_net)) return "";
  // The section head says „Auf Dauer"; the sentence does not repeat it, and „übrig" is only for budgets.
  if (f.monthly_net >= 0) return `Im Schnitt kommt jeden Monat ${eurWhole(f.monthly_net)} mehr rein, als rausgeht.`;
  return `Dein Geld reicht über ein Jahr. Im Schnitt geht aber jeden Monat ${eurWhole(-f.monthly_net)} mehr raus, als reinkommt.`;
}

function dueRows(f, words) {
  const end = f.period?.end || "";
  const items = (Array.isArray(f.upcoming) ? f.upcoming : []).filter((e) => ISO.test(e?.date || "") && e.date <= end && isCents(e.amount));
  const rows = items.map((e) => row({
    lead: dateTile(e.date),
    title: e.name || "Vertrag",
    // The tile shows the date; the meta says „in 3 Tagen" only within a week (W17).
    meta: [nearDay(e.date), e.is_salary ? "Gehalt" : e.category || "Ohne Kategorie"].filter(Boolean).join(" · "),
    amount: e.amount,
    href: idOk(e.contract_id) ? `#/vertraege/${Number(e.contract_id)}` : undefined,
  }));
  return { count: items.length, body: rows.length ? group(rows) : group([row({ title: `${words.until.replace(/^bis/, "Bis")} ist nichts Festes mehr fällig.`, kind: "plain", cls: "st-quiet" })]) };
}

// Axis labels without the year: at 120 days and 390 px „30. Jan. 2027" and „31. März 2027" would collide.
const AXIS_DAY = new Intl.DateTimeFormat("de-DE", { day: "numeric", month: "short" });
function axisDay(point, index) {
  if (index === 0 && point.x === todayISO()) return "heute";
  const [y, m, d] = point.x.split("-").map(Number);
  return AXIS_DAY.format(new Date(y, m - 1, d));
}

/**
 * Index of the salary in a curve: the first point with an event `is_salary: true` (api-contract §2.6;
 * in salary mode it lies on period.salary_date, a server test pins that). -1 without a salary.
 */
export function salaryIndexOf(points) {
  return (Array.isArray(points) ? points : []).findIndex((p) => Array.isArray(p?.events) && p.events.some((e) => e && e.is_salary === true));
}

function chartPoints(f) {
  return (Array.isArray(f.curve) ? f.curve : [])
    .filter((p) => p && ISO.test(p.date || "") && isCents(p.balance))
    .map((p) => ({ x: p.date, y: p.balance, events: Array.isArray(p.events) ? p.events.filter((e) => e && isCents(e.amount)) : [] }));
}

/**
 * The „Tiefster Stand" of the drawn line (QA-07): within the period the server's `period_lowest` (the hero and
 * the table name the same day); once the range goes beyond the period, or that day is not drawn, the lowest
 * drawn point, so the marker never sits above a line that falls lower next to it. -1 without points.
 */
export function lowestIndex(points, f) {
  if (!points.length) return -1;
  const end = ISO.test(f?.period?.end || "") ? f.period.end : "";
  const lowDate = f?.period_lowest?.date;
  const serverIndex = ISO.test(lowDate || "") ? points.findIndex((p) => p.x === lowDate) : -1;
  const beyond = Boolean(end) && points[points.length - 1].x > end;
  if (serverIndex >= 0 && !beyond) return serverIndex;
  return points.reduce((best, p, i) => (p.y < points[best].y ? i : best), 0);
}

function drawChart(host, f, words, days) {
  const all = chartPoints(f);
  const points = all.slice(0, Math.min(all.length, days + 1));
  const wide = window.matchMedia?.("(min-width: 1000px)").matches;
  const markers = [];
  // A late salary has no day: no salary marker and no „Gehalt am …" (W01).
  const salaryIndex = words.late ? -1 : salaryIndexOf(points);
  const salaryDate = words.late ? "" : salaryIndex >= 0 ? points[salaryIndex].x : words.salaryDate;
  const lowIndex = lowestIndex(points, f);
  const low = lowIndex >= 0 ? points[lowIndex] : null;
  // QA-07: the first day the drawn line falls below 0 €, when it lies in the range.
  const belowIndex = points.findIndex((p) => p.y < 0);
  if (salaryIndex > 0) markers.push({ index: salaryIndex, label: "Gehalt" });
  if (lowIndex >= 0 && lowIndex !== salaryIndex) markers.push({ index: lowIndex, label: "Tiefster Stand" });
  if (belowIndex > 0 && belowIndex !== lowIndex && belowIndex !== salaryIndex) markers.push({ index: belowIndex, label: "Unter 0 €" });
  const last = points.length - 1;
  // The end of the line with its date, so the amount never reads like a total („31. Jan.: 9.854 €").
  if (last > 0 && last !== salaryIndex && last !== lowIndex && last !== belowIndex) markers.push({ index: last, label: `${axisDay(points[last], last)}: ${eurWhole(points[last].y)}` });
  const buffer = Number(f.buffer) || 0;
  const threshold = buffer > 0 ? { value: buffer, label: `Puffer ${eurWhole(buffer)}` } : { value: 0, label: "0 €" };
  const below = belowIndex > 0 && belowIndex !== lowIndex ? `, unter 0 € ab ${dateShortDE(points[belowIndex].x)}` : "";
  const answer = low
    ? sentence(`Tiefster Stand ${eurWhole(low.y)} am ${dateShortDE(low.x)}${below}${salaryDate ? `, Gehalt am ${dateShortDE(salaryDate)}` : ""}`)
    : "Verlauf deiner Alltagskonten.";
  const chart = document.createElement("div");
  chart.className = "chart";
  host.replaceChildren(chart);
  lineChart(chart, { points, height: wide ? 260 : 200, axis: "right", markers, threshold, format: (v) => eur(v), ariaLabel: answer, xLabel: axisDay });
  const table = host.parentElement?.querySelector("[data-table]");
  if (!table) return;
  // „Als Tabelle": tableView() fills the rows (up to 121) in only when it is opened.
  const rows = points.map((p) => [
    `${weekdayShort(p.x)} ${dateShortDE(p.x)}`,
    eur(p.y),
    p.events.length ? p.events.map((e) => `${e.name || "Vertrag"} ${eur(e.amount, { sign: true })}`).join(", ") : "–",
  ]);
  mount(table, tableView(["Datum", "Stand", "Buchungen an dem Tag"], rows, [1]));
}

/** Notice card for a failed load: fixed title, the German reason from lib/api.js, „Erneut versuchen" (data-retry). */
export function errorNotice(text, error) {
  const reason = typeof error?.message === "string" && error.status !== undefined ? error.message : "";
  return html`<div class="callout alert st-error" role="alert">${icon("exclamation-circle")}<div>
    <div class="title">${text}</div>${reason ? html`<div class="text">${reason}</div>` : ""}<div class="st-error-actions"><button type="button" class="btn small" data-retry>Erneut versuchen</button></div></div></div>`;
}

export async function render(view, route, app) {
  mount(view, skeleton("hero"));
  view.classList.add("st-prognose");
  const back = route.parent || BACK;
  let data;
  try {
    data = await api.get("/api/overview");
  } catch (error) {
    if (error?.cancelled) return null;
    mount(view, html`${pageHeader({ title: "Prognose", back })}${errorNotice("Die Prognose konnte nicht geladen werden.", error)}`);
    on(view, "click", "[data-retry]", () => app.refresh());
    return null;
  }
  const f = data?.forecast;
  const liquid = Array.isArray(f?.accounts) ? f.accounts : [];
  if (!f || !liquid.length || !chartPoints(f).length) {
    mount(view, html`${pageHeader({ title: "Prognose", subtitle: "So entwickeln sich deine Alltagskonten, wenn du so weitermachst wie bisher.", back })}
      ${emptyState({
        icon: "trend", title: "Noch keine Prognose",
        text: "Sobald ein Alltagskonto verbunden ist, rechnet Kassensturz hier Tag für Tag voraus.",
        action: data?.test_instance ? "" : { label: "Konto verbinden", href: "#/konten/verbinden", primary: true },
      })}`);
    return null;
  }

  const late = salaryLate(f);
  const words = periodText(f.period, { late });
  const n = liquid.length;
  const lowDate = f.period_lowest?.date;
  // The hero shows what is likely left at the end of the period (the table's last line, W16); without
  // `usual_rest` from the server it shows the lowest point as before.
  const left = likelyLeft(f);
  let heroSpec;
  if (left !== null) {
    const lines = [`Noch frei ${eurWhole(f.free)}, abzüglich deiner üblichen Ausgaben bis dahin.`];
    if (late) lines.unshift(lateSentence(late));
    heroSpec = { label: words.likely, cents: left, explain: lines.join(" ") };
  } else {
    const explain = ISO.test(lowDate || "")
      ? `${lowDate === todayISO() ? "Heute" : `Am ${dateShortDE(lowDate)}`}${words.mode === "salary" && !late ? " – danach kommt dein Gehalt." : "."}`
      : "";
    heroSpec = { label: late ? words.heroLabel : words.lowest, cents: late ? f.free : f.period_lowest?.balance, explain: late ? lateSentence(late) : explain };
  }
  const due = dueRows(f, words);
  const run = longRun(f);
  const initial = Math.min(60, Math.max(1, chartPoints(f).length - 1));
  const rangeValue = RANGES.includes(initial) ? initial : 60;

  mount(view, html`
    ${pageHeader({
      title: "Prognose", back,
      subtitle: { key: "prognose", explain: "So entwickeln sich deine Alltagskonten, wenn du so weitermachst wie bisher.", context: `Alltagskonten · ${n} ${n === 1 ? "Konto" : "Konten"}` },
    })}
    ${hero({ id: "pg-hero", size: "md", ...heroSpec, status: heroStatus(f, words, { perDay: false }) })}
    <div class="pg-range">${segmented({ fit: true, name: "pg-range", label: "Zeitraum der Prognose", value: rangeValue, options: RANGES.map((d) => ({ value: d, label: `${d} Tage` })) })}</div>
    <div class="card pg-chart-card">
      <figure class="chart-card">
        <figcaption><span class="chart-title">Kontostand Alltagskonten</span><span class="chart-sub">ab heute, Tag für Tag</span></figcaption>
        <div data-chart></div>
        <div data-table></div>
      </figure>
    </div>
    <div class="pg-pair">
      ${section({ title: "So rechnet Kassensturz", body: calcGroup(f, words), foot: CALC_FOOT })}
      ${section({ title: words.due, count: due.count ? `${due.count} ${due.count === 1 ? "Zahlung" : "Zahlungen"}` : undefined, body: due.body })}
    </div>
    ${run ? section({ title: "Auf Dauer", body: html`<div class="card"><p class="pg-sentence">${run}</p></div>` }) : ""}
    <div class="section">${group([row({ lead: iconTile("wallet"), title: "Welche Konten zählen?", href: "#/einstellungen/konten", kind: "setting" })])}</div>
  `);

  const host = view.querySelector("[data-chart]");
  drawChart(host, f, words, rangeValue);
  view.querySelector("[data-seg=pg-range]")?.addEventListener("change", (event) => {
    const days = Number(event.detail?.value);
    if (RANGES.includes(days)) drawChart(host, f, words, days);
  });
  return null;
}
