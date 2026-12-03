// Rein und raus `#/ausgaben/jahr` (design-spec §5.6.1, SW-05): „Wie lief das letzte Jahr?"
//
// The last 12 Gehaltsmonate (or months) side by side: Rein and Raus as a pair of columns per period, the totals
// Rein / Raus / Bilanz of the 12 periods, and „Als Tabelle" inside the card. One call for the numbers,
// GET /api/analysis/trend?by=period&months=12 (api-contract §3.5) in the account scope of the Ausgaben page
// (`accounts`), and GET /api/analysis/period for the period words. No new endpoint.
//
// On the phone the 12 column pairs need more room than the screen: the chart scrolls inside its card, the
// newest period at the right edge; the page itself never scrolls sideways. A tap on a period opens it on the
// Ausgaben page. Read-only: nothing here moves money.

import { api, qs } from "../lib/api.js";
import { columnChart, legend, tableView } from "../lib/charts.js";
import { busy, emptyState, errorCard, fitAmounts, html, mount, on, pageHeader, skeleton } from "../lib/dom.js";
import { eurWhole, periodLabel, sentence } from "../lib/format.js";
import { accounts } from "../lib/shared.js";
import { bilanzOf, isCents, list, MONTH_RE, monthName, periodWords, scopeSentence, shownBilanz, tile, validScope, wholeCents } from "./analyse.js";

export const css = "analyse";
export const shell = 2;

const PERIODS = 12;
// Rein in the colour of income, Raus in the graphite of the ranked expense bars (design-spec §3, data marks).
const SERIES = [
  { key: "income", name: "Rein", color: "var(--money-in)" },
  { key: "expenses", name: "Raus", color: "var(--data-ink)" },
];

/** The 12 periods with Rein, Raus and the Bilanz (scoped: with the owner's own money in and out, ST-04). */
export function yearRows(trend, scoped) {
  return list(trend)
    .filter((t) => t && Number.isInteger(t.offset) && isCents(t.expenses) && MONTH_RE.test(t.label_month || ""))
    .map((t) => ({ ...t, income: isCents(t.income) ? t.income : 0, left: bilanzOf(t, scoped) }));
}

/** Totals of the periods shown: {income, expenses, left}. */
export function yearTotals(rows) {
  return rows.reduce((sum, t) => ({ income: sum.income + t.income, expenses: sum.expenses + t.expenses, left: sum.left + t.left }), { income: 0, expenses: 0, left: 0 });
}

export async function render(view, route, app) {
  view.classList.add("an-page", "an-year");
  mount(view, skeleton("hero"));
  const wanted = String(route.query?.accounts || "");
  const back = (scope) => ({ label: "Ausgaben", href: `#/ausgaben${qs({ accounts: scope })}` });
  const title = "Rein und raus";

  let accountList = [];
  let trend;
  let report;
  let scope = "";
  try {
    accountList = list(await accounts()).filter((a) => a && !a.hidden);
    if (!accountList.length) {
      mount(view, html`${pageHeader({ title, back: back("") })}<div class="an-empty">${emptyState({
        icon: "chart", title: "Noch keine Buchungen", text: "Sobald Buchungen da sind, siehst du hier, was in den letzten 12 Monaten rein- und rausging.",
        action: { label: "Zu den Ausgaben", href: "#/ausgaben" },
      })}</div>`);
      return null;
    }
    scope = validScope(wanted, accountList);
    [trend, report] = await Promise.all([
      api.get(`/api/analysis/trend${qs({ by: "period", months: PERIODS, accounts: scope })}`),
      api.get(`/api/analysis/period${qs({ accounts: scope })}`).catch((error) => {
        if (error?.cancelled) throw error;
        return null;
      }),
    ]);
  } catch (error) {
    if (error?.cancelled) return null;
    mount(view, html`${pageHeader({ title, back: back(wanted) })}${errorCard("„Rein und raus“ konnte nicht geladen werden.", error)}`);
    on(view, "click", "[data-retry]", (_e, button) => busy(button, () => app.refresh()));
    return null;
  }

  const words = periodWords(report?.mode);
  const scoped = Boolean(scope);
  const rows = yearRows(trend, scoped);
  const scopeText = scopeSentence(scope, accountList);
  const subtitle = [`Die letzten ${PERIODS} ${words.many}`, scopeText].filter(Boolean).join(" · ");
  if (rows.length < 2) {
    mount(view, html`${pageHeader({ title, subtitle, back: back(scope) })}<div class="an-empty">${emptyState({
      icon: "chart", title: "Noch zu wenig Verlauf", text: `Sobald zwei ${words.many} vorbei sind, siehst du hier, was rein- und rausging.`,
      action: { label: "Zu den Ausgaben", href: `#/ausgaben${qs({ accounts: scope })}` },
    })}</div>`);
    return null;
  }

  const totals = yearTotals(rows);
  const first = rows[0];
  const last = rows[rows.length - 1];
  const running = rows.some((t) => t.running);
  const range = periodLabel(first.start, last.end);
  // V4-web-03: a scoped year names the money to and from the owner's other accounts, so every row and the
  // tiles read Rein − Raus + Eigene Konten = Bilanz (unscoped the part is 0 and stays hidden).
  const own = (t) => eurWhole(wholeCents(t.left - t.income + t.expenses));
  const table = tableView(
    scoped ? [words.one, "Rein", "Raus", "Eigene Konten", "Bilanz"] : [words.one, "Rein", "Raus", "Bilanz"],
    rows.map((t) => [`${monthName(t.label_month)}${t.running ? " (läuft noch)" : ""}`, eurWhole(t.income), eurWhole(t.expenses), ...(scoped ? [own(t)] : []), eurWhole(shownBilanz(t))]),
    scoped ? [1, 2, 3, 4] : [1, 2, 3],
  );
  const totalLeft = shownBilanz(totals);
  const leftDelta = totalLeft < 0
    ? { dir: "up", good: false, alert: true, text: "mehr ausgegeben als eingenommen" }
    : { text: scoped ? "Rein minus raus, mit eigenen Konten" : "Rein minus raus" };
  const most = rows.filter((t) => !t.running).reduce((a, b) => (!a || b.expenses > a.expenses ? b : a), null);
  const answer = `${sentence(`Rein und raus pro ${words.one}, ${range}`)} Zusammen rein ${eurWhole(totals.income)}, raus ${eurWhole(totals.expenses)}.${most ? ` Am meisten raus im ${monthName(most.label_month)}: ${eurWhole(most.expenses)}.` : ""}`;

  mount(view, html`
    ${pageHeader({ title, subtitle, back: back(scope) })}
    <div class="tiles ${scoped ? "an-year-scoped" : "three"} an-review-tiles an-year-tiles">
      ${tile(`Rein`, eurWhole(totals.income), null)}
      ${tile(`Raus`, eurWhole(totals.expenses), null)}
      ${scoped ? tile("Eigene Konten", own(totals), { text: "an und von deinen anderen Konten" }) : ""}
      ${tile("Bilanz", eurWhole(totalLeft), leftDelta)}
    </div>
    <p class="section-foot an-year-note">${sentence(range)}${running ? ` Der laufende ${words.one} zählt mit dem, was bisher gebucht ist.` : ""}</p>
    <div class="card an-year-card"><figure class="chart-card">
      <figcaption><span class="chart-title">Rein und raus pro ${words.one}</span><span class="chart-sub" data-an-year-sub>${PERIODS} ${words.many} · tippe einen\u00a0an</span></figcaption>
      ${legend(SERIES.map((s) => ({ name: s.name, color: s.color })))}
      <div class="an-year-plot"><div class="chart-scroll wide" data-chart-scroll><div class="chart an-chart" data-an-year role="group" aria-label="${answer}"></div></div><div class="an-year-axis" data-an-year-axis aria-hidden="true"></div></div>
      ${table}
    </figure></div>`);

  const el = view.querySelector("[data-an-year]");
  columnChart(el, {
    series: SERIES,
    data: rows.map((t) => ({
      label: t.label_short || monthName(t.label_month, { year: false }).slice(0, 3),
      title: `${words.one} ${monthName(t.label_month)} · ${periodLabel(t.start, t.end)}`,
      values: { income: t.income, expenses: t.expenses },
      extra: `Bilanz ${eurWhole(shownBilanz(t))}${scoped ? ` · eigene Konten ${own(t)}` : ""}`,
      running: Boolean(t.running),
    })),
    height: 200,
    // The € axis stays put beside the scroller (PH-03): swiping to January keeps the amounts in sight.
    axis: view.querySelector("[data-an-year-axis]"),
    format: (v) => eurWhole(v),
    onSelect: (i) => {
      const t = rows[i];
      if (t) app.navigate(`#/ausgaben${qs({ p: t.offset || "", accounts: scope })}`);
    },
  });
  el.setAttribute("aria-label", answer);
  // The newest period at the right edge, as on the phone's own charts. When earlier periods lie to the left,
  // the left edge fades out and the subtitle says „wische für frühere" (PH-03); both follow the width.
  const scroller = view.querySelector("[data-chart-scroll]");
  const sub = view.querySelector("[data-an-year-sub]");
  const edge = () => {
    if (!scroller) return;
    scroller.classList.toggle("has-more", scroller.scrollLeft > 1);
  };
  const hint = () => {
    if (!scroller || !sub) return;
    const overflows = scroller.scrollWidth > scroller.clientWidth + 1;
    // „an" never stands alone on the second line
    sub.textContent = `${PERIODS} ${words.many} · ${overflows ? "wische für frühere, tippe einen\u00a0an" : "tippe einen\u00a0an"}`;
  };
  scroller?.addEventListener("scroll", edge, { passive: true });
  let width = scroller?.clientWidth || 0;
  const resized = "ResizeObserver" in window ? new ResizeObserver(() => {
    if (!scroller?.isConnected || Math.abs(scroller.clientWidth - width) < 1) return;
    width = scroller.clientWidth;
    hint();
    edge();
  }) : null;
  if (scroller) resized?.observe(scroller);
  requestAnimationFrame(() => {
    if (scroller) scroller.scrollLeft = scroller.scrollWidth;
    edge();
    hint();
    fitAmounts(view);
  });
  return () => resized?.disconnect();
}
