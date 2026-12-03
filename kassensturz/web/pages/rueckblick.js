// Rückblick `#/ausgaben/rueckblick/:month` (design-spec §5.8, §7.8): „Wie lief mein letzter Monat?"
//
// One call, GET /api/review?month=YYYY-MM (api-contract §3.5). Stat tiles and lists only, no
// charts (dataviz form heuristic). Reached from the Hinweis, the push and the Ausgaben page.
// Contract and merchant names are third-party text: they are only ever row titles (escaped by
// html``), never part of a sentence. Read-only: every row only opens another page of the app.

import { api, ApiError, qs } from "../lib/api.js";
import { avatar, busy, emptyState, errorCard, group, hero, html, mount, on, pageHeader, row, section, skeleton, tag } from "../lib/dom.js";
import { dateShortDE, eur, eurWhole, pct, periodLabel, todayISO } from "../lib/format.js";
import { amountVsTypical, compareDelta, idOk, isCents, list, MONTH_RE, monthName, periodWords, tile, wholeNumber } from "./analyse.js";
import { accounts } from "../lib/shared.js";

export const css = "analyse";
export const shell = 2;

const BACK = { label: "Ausgaben", href: "#/ausgaben" };

/**
 * Hero delta (§5.8) in whole euros: „316 € mehr als üblich" (good, up), „120 € weniger als üblich"
 * (amber: less than usual is not a minus) or „wie üblich". Omitted with fewer than 2 earlier periods.
 */
function reviewDelta(left, typical) {
  if (!typical || !isCents(typical.left) || !isCents(left) || (Number(typical.periods) || 0) < 2) return null;
  const diff = left - typical.left;
  if (Math.abs(diff) <= Math.max(1000, Math.abs(typical.left) * 0.05)) return { dir: "flat", good: null, text: "wie üblich" };
  if (diff < 0) return { dir: "down", good: false, text: `${eurWhole(-diff)} weniger als üblich` };
  return { dir: "up", good: true, text: `${eurWhole(diff)} mehr als üblich` };
}

/**
 * The one plain sentence under the hero (SW-19): when more was put aside than the Bilanz (saved > left ≥ 0),
 * where the rest came from; otherwise „Rein minus raus."
 */
export function reviewExplain(left, saved) {
  if (isCents(left) && isCents(saved) && saved > left && left >= 0) {
    return `Du hast ${eurWhole(left)} mehr eingenommen als ausgegeben und ${eurWhole(saved)} zurückgelegt – ${eurWhole(saved - left)} davon kamen aus deinem Kontostand.`;
  }
  return "Rein minus raus.";
}

function heroBlock(d, name) {
  const income = isCents(d.income) ? d.income : 0;
  const expenses = isCents(d.expenses) ? d.expenses : 0;
  const left = isCents(d.left) ? d.left : income - expenses;
  const saved = isCents(d.saved) ? d.saved : 0;
  const explain = reviewExplain(left, saved);
  return hero({
    label: `Bilanz im ${name}`,
    cents: left,
    size: "md",
    delta: reviewDelta(left, d.typical),
    explain,
  });
}

function tilesBlock(d, { shared = false } = {}) {
  const t = d.typical && (Number(d.typical.periods) || 0) >= 2 ? d.typical : null;
  const rate = isCents(d.savings_rate) ? d.savings_rate : null;
  // ST-22: the household's figures include the joint account; say so next to the savings rate.
  const note = rate !== null && shared ? "inkl. Gemeinschaftskonto" : "";
  return html`<div class="tiles three an-review-tiles">
    ${tile("Rein", eurWhole(isCents(d.income) ? d.income : 0), t ? compareDelta(d.income, t.income, { higherIsGood: true }) : null)}
    ${tile("Raus", eurWhole(isCents(d.expenses) ? d.expenses : 0), t ? compareDelta(d.expenses, t.expenses) : null)}
    ${tile("Gespart", eurWhole(isCents(d.saved) ? d.saved : 0), rate !== null ? { text: `${pct(Math.round(rate))} gespart` } : null, note)}
  </div>`;
}

const COUNT_WORDS = ["keine", "eine", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun", "zehn"];
const andList = (items) => (items.length < 2 ? items.join("") : `${items.slice(0, -1).join(", ")} und ${items[items.length - 1]}`);

/**
 * A regular income that moved between Gehaltsmonate (ST-08, api-contract §3.5 `income_moved`): one footnote
 * each under the tiles – „Lena: diesmal zwei Zahlungen (25. Sep. und 23. Okt.) – darum mehr als üblich." or
 * „Lena: diesmal keine Zahlung in diesem Gehaltsmonat." The name is the owner's data (escaped by html``).
 */
export function incomeMovedLines(review) {
  const one = periodWords(review?.period?.mode).one;
  return list(review?.income_moved)
    .filter((m) => m && typeof m.name === "string" && m.name.trim() && Number.isInteger(m.count) && m.count >= 0 && m.count !== 1)
    .map((m) => {
      if (m.count === 0) return `${m.name.trim()}: diesmal keine Zahlung in diesem ${one}.`;
      const dates = list(m.dates).filter((x) => /^\d{4}-\d{2}-\d{2}$/.test(String(x))).map((x) => dateShortDE(x));
      const word = COUNT_WORDS[m.count] || String(m.count);
      return `${m.name.trim()}: diesmal ${word} Zahlungen${dates.length ? ` (${andList(dates)})` : ""} – darum mehr als üblich.`;
    });
}

function movedBlock(d) {
  const lines = incomeMovedLines(d);
  if (!lines.length) return "";
  return html`<div class="an-review-foot">${lines.map((line) => html`<p class="section-foot">${line}</p>`)}</div>`;
}

function groupsSection(d) {
  const items = list(d.groups_top).filter((g) => g && isCents(g.total)).slice(0, 3);
  if (!items.length) return "";
  const history = d.typical && (Number(d.typical.periods) || 0) >= 2;
  return section({
    title: "Größte Kategorien",
    body: group(items.map((g) => row({
      lead: avatar(g.key, g.icon),
      title: g.name || "Ohne Kategorie",
      meta: history && isCents(g.typical) ? amountVsTypical(g.total, g.typical) : undefined,
      amount: eur(g.total),
      href: idOk(g.id) ? `#/ausgaben/kategorie/${Number(g.id)}${qs({ p: d.offset || "" })}` : undefined,
      cls: "an-wrap",
    }))),
  });
}

function changesSection(d) {
  const added = list(d.contracts_new).filter((c) => c && idOk(c.id) && isCents(c.amount));
  const raised = list(d.price_increases).filter((c) => c && idOk(c.id) && isCents(c.per_month_diff));
  if (!added.length && !raised.length) return "";
  const rows = [
    ...added.map((c) => row({
      title: c.name || "Vertrag",
      meta: `${c.direction === "in" ? "+" : ""}${eur(Math.abs(c.amount))}${c.interval_label ? ` ${c.interval_label}` : ""}`,
      end: tag("neutral", "neu", "repeat"),
      href: `#/vertraege/${Number(c.id)}`,
      cls: "an-wrap",
    })),
    ...raised.map((c) => row({
      title: c.name || "Vertrag",
      // D10: words, not a „+": „2,00 € teurer im Monat · seit 10. Nov."
      meta: `${eur(Math.abs(c.per_month_diff))} teurer im Monat${c.date ? ` · seit ${dateShortDE(c.date)}` : ""}`,
      end: tag("warning", "teurer", "arrow-up-right"),
      href: `#/vertraege/${Number(c.id)}`,
      cls: "an-wrap",
    })),
  ];
  return section({ title: "Neu und teurer", body: group(rows) });
}

function budgetsSection(d) {
  const items = list(d.budgets).filter((b) => b && isCents(b.available) && isCents(b.spent));
  if (!items.length) return "";
  return section({
    title: "Budgets",
    body: group(items.map((b) => {
      const left = isCents(b.left) ? b.left : b.available - b.spent;
      const over = b.state === "over" || left < 0;
      const ofText = `${wholeNumber(b.spent)} von ${eurWhole(b.available)}`;
      const state = over ? tag("critical", "überschritten") : tag("good", "eingehalten");
      return row({
        lead: avatar(b.group_key, b.icon),
        title: b.name || "Budget",
        meta: over ? `${eurWhole(-left)} drüber` : ofText,
        end: state,
        cls: "an-wrap",
        href: idOk(b.category_id) ? `#/ausgaben/kategorie/${Number(b.category_id)}${qs({ p: d.offset || "" })}` : undefined,
      });
    })),
  });
}

function emptyBlock(text, title = "Noch kein Rückblick") {
  return html`<div class="an-empty">${emptyState({ icon: "calendar", title, text, action: { label: "Zu den Ausgaben", href: "#/ausgaben" } })}</div>`;
}

/** FR4-12: a month without data – a past one has none („Kein Rückblick"), the running or a future one not yet. */
export function noDataBlock(month, name) {
  if (String(month) < todayISO().slice(0, 7)) return emptyBlock(`Für ${name} hat Kassensturz keine Buchungen.`, "Kein Rückblick");
  return emptyBlock(`Für ${name} gibt es noch keine Daten.`);
}

export async function render(view, route, app) {
  view.classList.add("an-page", "an-review-page");
  mount(view, skeleton("hero"));
  const month = String(route.params?.month || "");
  if (!MONTH_RE.test(month)) {
    mount(view, html`${pageHeader({ title: "Rückblick", back: BACK })}${emptyBlock("Diesen Monat gibt es nicht.")}`);
    return null;
  }
  const fallbackName = monthName(month);
  let d;
  let visible = [];
  try {
    // Without any account there is nothing to look back on (and no need to ask the server).
    visible = list(await accounts()).filter((a) => a && !a.hidden);
    if (!visible.length) {
      mount(view, html`${pageHeader({ title: `Dein ${fallbackName}`, back: BACK })}${noDataBlock(month, fallbackName)}`);
      return null;
    }
    d = await api.get(`/api/review${qs({ month })}`);
  } catch (error) {
    if (error?.cancelled) return null;
    if (error instanceof ApiError && (error.status === 404 || error.status === 400)) {
      mount(view, html`${pageHeader({ title: `Dein ${fallbackName}`, back: BACK })}${noDataBlock(month, fallbackName)}`);
      return null;
    }
    mount(view, html`${pageHeader({ title: `Dein ${fallbackName}`, back: BACK })}${errorCard("Der Rückblick konnte nicht geladen werden.", error)}`);
    on(view, "click", "[data-retry]", (_e, button) => busy(button, () => app.refresh()));
    return null;
  }
  d = d && typeof d === "object" ? d : {};
  const period = d.period && /^\d{4}-\d{2}-\d{2}$/.test(d.period.start || "") && /^\d{4}-\d{2}-\d{2}$/.test(d.period.end || "") ? d.period : null;
  if (!period) {
    mount(view, html`${pageHeader({ title: `Dein ${fallbackName}`, back: BACK })}${noDataBlock(month, fallbackName)}`);
    return null;
  }
  d.period = period;
  const labelMonth = MONTH_RE.test(period.label_month || "") ? period.label_month : month;
  const name = monthName(labelMonth);
  const subtitle = periodLabel(period.start, period.end);
  if (period.running) {
    // A look back needs a finished period: halfway through, every comparison with whole earlier
    // periods would be wrong. The running period lives on the Ausgaben page.
    mount(view, html`${pageHeader({ title: `Dein ${name}`, subtitle, back: BACK })}
      <div class="an-empty">${emptyState({
        icon: "calendar",
        title: `Dein ${name} läuft noch`,
        text: "Den Rückblick gibt es, sobald er vorbei ist. Was bisher rein- und rausging, siehst du unter Ausgaben.",
        action: { label: "Zu den Ausgaben", href: "#/ausgaben" },
      })}</div>`);
    return null;
  }
  mount(view, html`
    ${pageHeader({ title: `Dein ${name}`, subtitle, back: BACK })}
    ${heroBlock(d, name)}
    ${tilesBlock(d, { shared: visible.some((a) => a.shared) })}
    ${movedBlock(d)}
    ${groupsSection(d)}
    ${changesSection(d)}
    ${budgetsSection(d)}
    <div class="an-review-all"><a class="btn block" href="#/ausgaben${qs({ month: labelMonth })}">Alle Ausgaben im ${name}</a></div>
  `);
  return null;
}

