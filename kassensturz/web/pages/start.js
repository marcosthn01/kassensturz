// Übersicht: how much is free until the next salary, will it last, what is coming up.

import { api } from "../lib/api.js";
import { meter, lineChart } from "../lib/charts.js";
import { $, avatar, busy, confirmDialog, html, icon, mount, on, sheet, showError, skeleton, toast } from "../lib/dom.js";
import { dateDE, dateShort, eur, eurParts, parseISO, relativeDays, timeAgo } from "../lib/format.js";
import { followJob } from "../lib/jobs.js";
import { disablePush, enablePush, PUSH_HELP, pushStatus } from "../lib/push.js";
import { openTransaction } from "../lib/shared.js";

export const css = true;

const SEVERITY = { alert: ["alert", "alert"], warn: ["warn", "alert"], good: ["good", "check"], info: ["info", "info"] };

function insightItem(item) {
  const [tone, iconName] = SEVERITY[item.severity] || SEVERITY.info;
  const target = item.data?.contract_id ? `#/vertraege/${item.data.contract_id}` : item.data?.category_id ? "#/budgets" : item.data?.month ? `#/analyse?month=${item.data.month}` : "";
  return html`<div class="insight ${tone}" data-insight="${item.id}">
    <span class="insight-icon">${icon(iconName)}</span>
    <div class="body">
      <div class="title">${item.title}</div>
      <div class="text">${item.body}</div>
      ${target ? html`<a class="small" href="${target}">Ansehen</a>` : item.data?.transaction_ids?.length ? html`<button class="linklike small" data-open-tx="${item.data.transaction_ids[0]}">Buchung ansehen</button>` : ""}
    </div>
    <button class="btn ghost icon small" data-dismiss="${item.id}" aria-label="Hinweis ausblenden">${icon("close")}</button>
  </div>`;
}

function statusLine(f) {
  const end = dateDE(f.period.end);
  if (f.status === "short") {
    return html`<div class="callout alert mt-2">${icon("alert")}<div><div class="title">Es wird knapp</div>
      <div class="text">Wenn du so weitermachst wie bisher, fehlen bis ${end} etwa <b>${eur(f.shortfall)}</b>. Tiefster Stand voraussichtlich ${eur(f.period_lowest.balance)} am ${dateDE(f.period_lowest.date)}.</div></div></div>`;
  }
  if (f.status === "tight") {
    return html`<div class="callout warn mt-2">${icon("alert")}<div><div class="title">Wenig Spielraum</div>
      <div class="text">Bei deinem üblichen Tempo bleiben bis ${end} nur etwa <b>${eur(f.projected_end)}</b> übrig.</div></div></div>`;
  }
  return html`<div class="callout good mt-2">${icon("check")}<div><div class="title">Das reicht ${f.period.mode === "salary" ? "bis zum nächsten Gehalt" : `bis ${end}`}</div>
    <div class="text">Wenn du so weitermachst wie bisher, bleiben voraussichtlich <b>${eur(f.projected_end)}</b> übrig.</div></div></div>`;
}

function runwayLine(f) {
  if (f.runway.date) {
    return html`<span>Wenn du so weitermachst, reicht dein Geld bis <b>${dateDE(f.runway.date)}</b> (${relativeDays(f.runway.date)}).</span>`;
  }
  if (f.monthly_net >= 0) {
    return html`<span>Auf Dauer reicht es: Im Schnitt bleiben dir <b>${eur(f.monthly_net)}</b> pro Monat übrig.</span>`;
  }
  return html`<span>Dein Geld reicht über ein Jahr. Im Schnitt gibst du aber <b>${eur(-f.monthly_net)}</b> pro Monat mehr aus, als reinkommt.</span>`;
}

function heroCard(f) {
  const [whole, cents] = eurParts(f.free);
  const periodLabel = f.period.mode === "salary"
    ? html`bis zum nächsten Gehalt <span class="nowrap">(${dateShort(f.period.end)})</span>`
    : html`bis <span class="nowrap">${dateShort(f.period.end)}</span>`;
  return html`<section class="card hero">
    <div class="row between wrap"><span class="hero-label">Frei verfügbar ${periodLabel}</span>
      <button class="btn ghost small" data-action="explain">${icon("info")} So rechne ich</button></div>
    <div class="hero-value num ${f.free < 0 ? "neg" : ""}">${whole}<span class="cents">${cents}</span></div>
    <div class="muted">${f.days_left === 1 ? "für heute" : html`<b class="num">${eur(f.per_day)}</b> pro Tag für noch ${f.period.days_left} Tage`}
      · Bisher in dieser Periode ausgegeben: <span class="num">${eur(f.spent_variable)}</span></div>
    ${statusLine(f)}
    <div class="chart-wrap mt-3">
      <div class="st-chart-head"><h3>Kontostand-Prognose</h3><span class="small faint">Alltagskonten · nächste ${Math.min(60, f.curve.length - 1)} Tage</span></div>
      <div id="forecast-chart" class="mt-1"></div>
      <p class="small muted mt-1">${runwayLine(f)}</p>
    </div>
  </section>`;
}

function explain(f) {
  sheet("So rechne ich", html`
    <p class="muted">Frei verfügbar ist, was von deinen Alltagskonten übrig bleibt, wenn alle erwarteten Verträge und Einnahmen bis ${dateDE(f.period.end)} gebucht sind.</p>
    <table class="data">
      <tr><td>Kontostand Alltagskonten</td><td class="r">${eur(f.balance)}</td></tr>
      <tr><td>Vorgemerkte Zahlungen (z. B. Apple Pay)</td><td class="r">${eur(f.pending)}</td></tr>
      <tr><td>Erwartete Einnahmen</td><td class="r">${eur(f.income_in, { sign: true })}</td></tr>
      <tr><td>Noch fällige Verträge und Sparraten</td><td class="r">${eur(-f.fixed_out)}</td></tr>
      ${f.buffer ? html`<tr><td>Puffer (Einstellungen)</td><td class="r">${eur(-f.buffer)}</td></tr>` : ""}
      <tr class="total-row"><td>Frei verfügbar</td><td class="r num">${eur(f.free)}</td></tr>
    </table>
    <p class="small muted mt-2">Dein übliches Tempo außerhalb von Verträgen liegt bei <b>${eur(f.pace)}</b> pro Tag (Durchschnitt der letzten 90 Tage). Damit ergibt sich der voraussichtliche Rest von ${eur(f.projected_end)}.</p>
    <p class="small muted">Konten, die mitzählen: ${f.accounts.map((a) => a.name).join(", ") || "–"}. Welche Konten zählen, stellst du unter Mehr → Konten ein.</p>`);
}

function accountsCard(accounts) {
  const visible = accounts.filter((a) => !a.hidden);
  const liquid = visible.filter((a) => a.include_liquid).reduce((s, a) => s + (a.balance_cents || 0), 0);
  return html`<section class="card tight">
    <div class="card-head"><h2>Konten</h2><a class="link" href="#/mehr/konten">Verwalten</a></div>
    <div class="list">${visible.map((a) => html`<a class="item" href="#/buchungen?account=${a.id}">
      <span class="avatar sm">${icon(a.type === "depot" ? "wealth" : a.type === "credit" ? "card" : a.type === "savings" ? "landmark" : a.type === "cash" ? "banknote" : a.shared ? "shared" : "bank")}</span>
      <span class="body"><span class="title">${a.name}</span>
        <span class="meta">${a.shared ? "Gemeinschaftskonto · " : ""}${a.connection_status === "needs_login" ? "Anmeldung nötig" : a.balance_date ? `Stand ${dateShort(a.balance_date)}` : "manuell"}</span></span>
      <span class="end"><span class="amount ${(a.balance_cents || 0) < 0 ? "neg" : ""}">${eur(a.balance_cents)}</span>
        ${a.pending ? html`<span class="meta">${eur(a.pending)} vorgemerkt</span>` : ""}</span></a>`)}</div>
    <div class="row between total"><span class="muted">Alltagskonten zusammen</span><b class="num">${eur(liquid)}</b></div>
  </section>`;
}

function upcomingCard(f) {
  const items = f.upcoming.filter((e) => e.date <= f.period.end).slice(0, 8);
  return html`<section class="card tight">
    <div class="card-head"><h2>Demnächst</h2><a class="link" href="#/vertraege">Alle Verträge</a></div>
    ${items.length ? html`<div class="list">${items.map((e) => html`<a class="item" href="#/vertraege/${e.contract_id}">
        <span class="date-chip"><b>${new Date(e.date).getDate()}.</b><span>${dateShort(e.date).split(" ")[1] || ""}</span></span>
        <span class="body"><span class="title">${e.name}</span><span class="meta">${relativeDays(e.date)} · ${e.category}${e.overdue ? " · überfällig" : ""}${e.variable ? " · Betrag schwankt" : ""}</span></span>
        <span class="end amount ${e.amount > 0 ? "pos" : ""}">${eur(e.amount, { sign: true })}</span></a>`)}</div>`
      : html`<p class="muted small" style="padding:0 16px 14px">Bis ${dateDE(f.period.end)} ist nichts mehr fällig.</p>`}
  </section>`;
}

function periodCard(summary, f) {
  if (!summary) return "";
  return html`<section class="card">
    <div class="card-head"><h2>Diese Periode</h2><a class="link" href="#/analyse">Analyse</a></div>
    <div class="kpis st-kpis3">
      <div class="kpi"><div class="label">Eingenommen</div><div class="value num pos">${eur(summary.income)}</div></div>
      <div class="kpi"><div class="label">Ausgegeben</div><div class="value num">${eur(summary.expenses)}</div></div>
      <div class="kpi"><div class="label">Gespart</div><div class="value num">${eur(summary.saved)}</div></div>
    </div>
    ${summary.groups.length ? html`<div class="list mt-2">${summary.groups.slice(0, 4).map((g) => html`<a class="item p-0" style="padding:8px 0;border-top:0" href="#/analyse/kategorie/${g.id}">
      ${avatar(g.key, g.icon, true)}<span class="body"><span class="title">${g.name}</span></span><span class="amount">${eur(g.total)}</span></a>`)}</div>` : ""}
    <p class="small faint mt-1">${dateShort(f.period.start)} bis heute</p>
  </section>`;
}

/** Share of the budget period that is over, for the "today" tick in the meters. */
function elapsed(period) {
  if (!period) return null;
  const start = parseISO(period.start), end = parseISO(period.end);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const total = Math.max(1, Math.round((end - start) / 86400000) + 1);
  return Math.min(1, Math.max(0, (Math.round((today - start) / 86400000) + 1) / total));
}

function budgetsCard(budgets, period) {
  if (!budgets.length) {
    return html`<section class="card"><div class="card-head"><h2>Budgets</h2></div>
      <p class="muted small">Setze dir Grenzen für Lebensmittel, Essen gehen oder Shopping und sieh sofort, wie viel noch übrig ist.</p>
      <a class="btn small" href="#/budgets">${icon("plus")} Budget anlegen</a></section>`;
  }
  return html`<section class="card">
    <div class="card-head"><h2>Budgets</h2><a class="link" href="#/budgets">Alle</a></div>
    <div class="stack" style="gap:12px">${budgets.slice(0, 4).map((b) => html`<div>
      <div class="row between small"><b>${b.name}</b><span class="num ${b.state === "over" ? "neg" : ""}">${b.left >= 0 ? `${eur(b.left)} übrig` : `${eur(-b.left)} drüber`}</span></div>
      ${meter(b.available > 0 ? b.spent / b.available : 1, b.state, elapsed(period))}
      ${b.state === "warn" ? html`<div class="tiny st-warn mt-1">${icon("alert")} wird knapp: bei deinem Tempo ${eur(b.projected, { round: true })} von ${eur(b.available, { round: true })}</div>` : ""}
    </div>`)}</div></section>`;
}

function onboarding() {
  return html`<section class="card onboarding">
    <h2>Los geht's</h2>
    <p class="muted">Verbinde deine Konten, damit Kassensturz Ausgaben, Verträge und deinen Spielraum bis zum nächsten Gehalt berechnet.</p>
    <div class="grid cols-3 mt-2">
      <a class="choice" href="#/mehr/verbindungen">${icon("bank")}<b>Konten verbinden</b><span>DKB, Gemeinschaftskonto, Trade Republic, E-Mail-Belege</span></a>
      <a class="choice" href="#/mehr/import">${icon("upload")}<b>CSV importieren</b><span>Umsätze aus dem Online-Banking hochladen</span></a>
      <button class="choice" data-action="demo">${icon("sparkle")}<b>Beispieldaten ansehen</b><span>Alles ausprobieren, bevor echte Daten drin sind</span></button>
    </div>
  </section>`;
}

async function pushSheet() {
  const status = await pushStatus().catch(() => "unsupported");
  const texts = {
    on: "Mitteilungen sind auf diesem Gerät eingeschaltet.",
    off: "Bekomme wichtige Hinweise als Mitteilung: Gehalt ist da, es wird knapp, ein Vertrag wird teurer, doppelte Abbuchung. Freitags dazu, was fürs Wochenende noch frei ist.",
  };
  const s = sheet("Mitteilungen", html`
    <p class="muted">${texts[status] || PUSH_HELP[status]}</p>
    ${status === "needs-install" ? html`<ol class="steps small"><li>Kassensturz über https öffnen, z. B. über Tailscale (siehe Anleitung).</li>
      <li>In Safari: Teilen → „Zum Home-Bildschirm“.</li><li>Kassensturz vom Home-Bildschirm öffnen und hier „Einschalten“ tippen.</li></ol>` : ""}
    <div class="sheet-actions">
      ${status === "off" ? html`<button class="btn primary" data-push="on">${icon("bell")} Einschalten</button>` : ""}
      ${status === "on" ? html`<button class="btn" data-push="test">Testmitteilung</button><button class="btn danger" data-push="off">Ausschalten</button>` : ""}
      <button class="btn ghost" data-close>Schließen</button>
    </div>`);
  on(s.element, "click", "[data-push]", (_e, button) =>
    busy(button, async () => {
      try {
        if (button.dataset.push === "on") {
          await enablePush();
          toast("Mitteilungen sind an.");
        } else if (button.dataset.push === "off") {
          await disablePush();
          toast("Mitteilungen sind aus.");
        } else {
          await api.post("/api/push/test");
          toast("Testmitteilung gesendet.");
          return;
        }
        s.close();
      } catch (error) {
        showError(error);
      }
    }),
  );
}

export async function render(view, _route, app) {
  mount(view, skeleton(4));
  const data = await api.get("/api/overview");
  const f = data.forecast;
  const syncing = data.jobs?.length > 0;
  mount(view, html`
    <div class="page-head">
      <div><h1>Übersicht</h1><div class="sub">${f ? (f.period.mode === "salary" ? `Gehaltsmonat ${dateShort(f.period.start)} – ${dateShort(f.period.end)}` : `${dateShort(f.period.start)} – ${dateShort(f.period.end)}`) : "Noch keine Daten"}</div></div>
      <div class="actions">${data.has_data && !data.demo ? html`<button class="btn" data-action="sync" ${syncing ? "disabled" : ""}>${icon("refresh")} Aktualisieren</button>` : ""}</div>
    </div>
    ${data.test_instance ? html`<div class="callout warn mb-2">${icon("alert")}<div><div class="title">Testversion im Internet</div>
      <div class="text">Zum Ausprobieren: Nach etwa 15 Minuten ohne Nutzung wird alles zurückgesetzt, und Bank-Verbindungen sind aus. Für deine echten Konten startest du Kassensturz auf deinem Rechner.</div></div></div>` : ""}
    ${data.demo ? html`<div class="callout info mb-2">${icon("sparkle")}<div><div class="title">Du siehst Beispieldaten</div>
      <div class="text">Ein ausgedachter Haushalt mit DKB-Konto, Gemeinschaftskonto, Kreditkarte, Tagesgeld und Trade Republic. <a href="#/mehr/verbindungen">Eigene Konten verbinden</a> · <button class="linklike" data-action="remove-demo">Beispieldaten entfernen</button></div></div></div>` : ""}
    ${data.attention.map((c) => html`<div class="callout ${c.status === "error" ? "alert" : "warn"} mb-2">${icon("alert")}<div><div class="title">${c.name}: ${c.status === "needs_login" ? "Anmeldung nötig" : "Fehler beim Abruf"}</div>
      <div class="text">${c.error || ""} <a href="#/mehr/verbindungen">Zu den Verbindungen</a></div></div></div>`)}
    ${!data.has_data ? onboarding() : html`
      <div class="overview-grid">
        <div class="stack">
          ${heroCard(f)}
          ${data.insights.length ? html`<section class="card">
            <div class="card-head"><h2>${icon("bell")} Hinweise</h2>
              <div class="row" style="gap:12px"><button class="linklike link" data-action="push">Mitteilungen</button>
              ${data.insights.length > 3 ? html`<button class="linklike link" data-action="all-insights">Alle ${data.insights.length}</button>` : ""}</div></div>
            <div class="stack" style="gap:10px" data-insights>${data.insights.slice(0, 3).map(insightItem)}</div></section>` : ""}
          ${upcomingCard(f)}
        </div>
        <div class="stack">
          ${accountsCard(data.accounts)}
          ${periodCard(data.summary, f)}
          ${budgetsCard(data.budgets, f.period)}
          ${data.emergency?.months !== null && data.emergency ? html`<a class="card link-card" href="#/vermoegen">
            <div class="row between"><h3>Notgroschen</h3>${icon("right")}</div>
            <div class="muted small mt-1">Deine Rücklagen decken <b>${String(data.emergency.months).replace(".", ",")} Monate</b> deiner üblichen Ausgaben (Ziel: ${data.emergency.target_months}).</div>
            ${meter(Math.min(1, data.emergency.months / data.emergency.target_months), data.emergency.months >= data.emergency.target_months ? "ok" : "warn")}</a>` : ""}
        </div>
      </div>`}
  `);

  if (f) {
    const end = f.period.end;
    const limit = Math.min(f.curve.length, 61);
    const points = f.curve.slice(0, limit).map((p) => ({ x: p.date, y: p.balance, title: dateDE(p.date), label: "Voraussichtlicher Stand" }));
    const markers = [];
    const periodEndIndex = points.findIndex((p) => p.x >= end);
    if (periodEndIndex > 0) markers.push({ index: periodEndIndex, label: f.period.mode === "salary" ? "Gehalt" : "Ende" });
    lineChart($("#forecast-chart", view), {
      points,
      markers,
      height: 170,
      threshold: 0,
      xLabel: (p) => dateShort(p.x),
    });
  }

  const reload = () => app.refresh();
  on(view, "click", "[data-action=explain]", () => explain(f));
  on(view, "click", "[data-open-tx]", (_e, target) => openTransaction(Number(target.dataset.openTx), { onChange: reload }));
  on(view, "click", "[data-dismiss]", async (_e, target) => {
    try {
      await api.post(`/api/insights/${target.dataset.dismiss}/dismiss`);
      target.closest("[data-insight]")?.remove();
    } catch (error) {
      showError(error);
    }
  });
  on(view, "click", "[data-action=all-insights]", () => {
    const s = sheet("Alle Hinweise", html`<div class="stack" style="gap:10px">${data.insights.map(insightItem)}</div>`);
    on(s.element, "click", "[data-dismiss]", async (_e, target) => {
      await api.post(`/api/insights/${target.dataset.dismiss}/dismiss`).catch(showError);
      target.closest("[data-insight]")?.remove();
    });
    on(s.element, "click", "a", () => s.close());
  });
  on(view, "click", "[data-action=push]", () => pushSheet());
  on(view, "click", "[data-action=demo]", (_e, target) =>
    busy(target, async () => {
      try {
        await api.post("/api/demo/load");
        toast("Beispieldaten geladen.");
        reload();
      } catch (error) {
        showError(error);
      }
    }),
  );
  on(view, "click", "[data-action=remove-demo]", async () => {
    if (!(await confirmDialog("Beispieldaten entfernen?", "Alle Beispielkonten und -buchungen werden gelöscht. Echte Daten bleiben unberührt.", { confirm: "Entfernen", danger: true }))) return;
    try {
      await api.post("/api/demo/remove");
      reload();
    } catch (error) {
      showError(error);
    }
  });
  on(view, "click", "[data-action=sync]", async (_e, target) => {
    try {
      const result = await api.post("/api/sync-all");
      target.disabled = true;
      await Promise.all(result.jobs.map((job) => followJob(job)));
      reload();
    } catch (error) {
      showError(error);
    }
  });
  return null;
}

export { timeAgo };
