// Budgets: monthly limits per category, how much is left in the current period, suggestions.

import { api } from "../lib/api.js";
import { meter } from "../lib/charts.js";
import { $, avatar, busy, confirmDialog, emptyState, formData, html, icon, mount, on, sheet, showError, skeleton, toast } from "../lib/dom.js";
import { centsToInput, currentMonth, dateShort, eur, parseEuro, parseISO, pct, shiftMonth } from "../lib/format.js";
import { categories, pickCategory } from "../lib/shared.js";

export const css = true;

const DAY = 86400000;

/** Whole euros without ",00" (300 €), otherwise with cents (132,95 €). */
function money(cents, { sign = false } = {}) {
  return eur(cents, { sign, round: Math.abs(cents) % 100 === 0 });
}

/** Where today is inside the budget period. */
function periodInfo(period) {
  const start = parseISO(period.start);
  const end = parseISO(period.end);
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const total = Math.max(1, Math.round((end - start) / DAY) + 1);
  const day = Math.min(total, Math.max(0, Math.round((today - start) / DAY) + 1));
  return { total, day, elapsed: day / total, daysLeft: Math.max(0, total - day + 1) };
}

function periodLabel(period) {
  const range = `${dateShort(period.start)} – ${dateShort(period.end)}`;
  return period.mode === "salary" ? `Gehaltsmonat ${range}` : range;
}

/** category id -> {group, category, isGroup} */
function categoryIndex(groups) {
  const index = new Map();
  for (const group of groups) {
    index.set(group.id, { group, category: group, isGroup: true });
    for (const child of group.children) index.set(child.id, { group, category: child, isGroup: false });
  }
  return index;
}

function spentRatio(b) {
  if (b.available > 0) return b.spent / b.available;
  return b.spent > 0 ? 1 : 0;
}

// ---------------------------------------------------------------------------- cards

function summaryCard(items, p) {
  const available = items.reduce((s, b) => s + b.available, 0);
  const spent = items.reduce((s, b) => s + b.spent, 0);
  const left = available - spent;
  const ratio = available > 0 ? spent / available : spent > 0 ? 1 : 0;
  const over = items.filter((b) => b.state === "over").length;
  const tight = items.filter((b) => b.state === "warn").length;
  let state = "ok";
  let verdict = html`<span class="badge good">${icon("check")} Du liegst im Plan</span>`;
  if (spent > available) {
    state = "over";
    verdict = html`<span class="badge alert">${icon("alert")} Insgesamt über Budget</span>`;
  } else if (ratio > p.elapsed + 0.05) {
    state = "warn";
    verdict = html`<span class="badge warn">${icon("alert")} Schneller als geplant</span>`;
  }
  const details = [over ? `${over} überzogen` : "", tight ? `${tight} ${tight === 1 ? "wird" : "werden"} knapp` : ""].filter(Boolean).join(" · ");
  return html`<section class="card bg-summary">
    <div class="row between wrap" style="gap:8px">
      <span class="hero-label">Noch übrig in allen Budgets</span>
      ${verdict}
    </div>
    <div class="bg-left num ${left < 0 ? "neg" : ""}">${eur(left)}</div>
    <div class="muted small">von ${money(available)} · ${eur(spent)} ausgegeben${details ? ` · ${details}` : ""}</div>
    <div class="mt-2">${meter(ratio, state, p.elapsed)}</div>
    <div class="row between small muted mt-1">
      <span><b class="num">${pct(ratio * 100)}</b> ausgegeben</span>
      <span>Tag ${p.day} von ${p.total} · <b class="num">${pct(p.elapsed * 100)}</b> vorbei</span>
    </div>
    <p class="tiny faint mt-1 bg-flush">Der Strich im Balken markiert heute. Liegt der Balken links davon, bist du im Plan.</p>
  </section>`;
}

function budgetRow(b, index, p, period) {
  const meta = index.get(b.category_id);
  const groupKey = meta?.group.key || "";
  const iconName = b.icon || meta?.group.icon || "budget";
  const over = b.left < 0;
  const perDay = !over && b.left > 0 && p.daysLeft > 0 ? Math.floor(b.left / p.daysLeft) : null;
  const projectedOver = !over && b.projected > b.available && b.available > 0;
  const where = meta && !meta.isGroup ? ` · ${meta.group.name}` : "";
  return html`<button class="budget" data-edit="${b.category_id}" aria-label="${b.name}: ${eur(b.spent)} von ${eur(b.available)} ausgegeben. Bearbeiten">
    <span class="budget-top">
      ${avatar(groupKey, iconName)}
      <span class="body">
        <span class="title">${b.name}</span>
        <span class="meta">${money(b.amount)} pro Monat${where}</span>
      </span>
      <span class="end">
        <span class="amount">${eur(b.spent)}</span>
        <span class="meta">von ${money(b.available)}</span>
      </span>
    </span>
    ${meter(spentRatio(b), b.state, p.elapsed)}
    <span class="budget-foot">
      ${over ? html`<span class="neg"><b class="num">${eur(-b.left)}</b> drüber</span>` : html`<span>noch <b class="num">${eur(b.left)}</b> übrig</span>`}
      ${perDay !== null ? html`<span class="faint num">${money(perDay)} pro Tag</span>` : ""}
    </span>
    ${projectedOver ? html`<span class="warn-text">${icon("alert")}<span>Bei deinem Tempo: <b class="num">${money(Math.round(b.projected / 100) * 100)}</b> bis ${dateShort(period.end)}</span></span>` : ""}
    ${b.rollover ? html`<span class="budget-carry"><span class="badge accent">${icon("repeat")} mit Übertrag</span>
      <span class="small muted">${b.carry ? html`<span class="num ${b.carry < 0 ? "neg" : ""}">${money(b.carry, { sign: true })}</span> aus Vormonaten` : "noch nichts aus Vormonaten"}</span></span>` : ""}
    ${b.available <= 0 ? html`<span class="budget-note small">${icon("info")}<span>In den Vormonaten wurde mehr ausgegeben als geplant. Die ${eur(-b.carry)} Überziehung werden von deinen ${money(b.amount)} abgezogen, darum ist in diesem Zeitraum nichts übrig (${eur(b.available)}).</span></span>` : ""}
  </button>`;
}

function listCard(items, index, p, period) {
  return html`<section class="card tight">
    <div class="card-head"><h2>Deine Budgets</h2><span class="small muted">${items.length} ${items.length === 1 ? "Budget" : "Budgets"}</span></div>
    <div class="budget-list">${items.map((b) => budgetRow(b, index, p, period))}</div>
  </section>`;
}

function emptyCard() {
  return html`<section class="card bg-empty">
    ${emptyState(
      "budget",
      "Noch keine Budgets",
      "Mit einem Budget legst du fest, wie viel du pro Monat z. B. für Lebensmittel oder Essen gehen ausgeben willst. Du siehst dann jederzeit, was noch übrig ist, und bekommst einen Hinweis, wenn es knapp wird.",
      html`<button class="btn primary" data-action="add">${icon("plus")} Erstes Budget anlegen</button>`,
    )}
  </section>`;
}

function suggestionsCard(suggestions, index) {
  if (!suggestions.length) return "";
  return html`<section class="card tight">
    <div class="card-head"><h2>${icon("sparkle")} Vorschläge</h2></div>
    <p class="small muted bg-pad">Deine größten Ausgaben ohne Budget. Der Vorschlag pro Monat ist der aufgerundete Durchschnitt.</p>
    <div class="list">${suggestions.map((s) => {
      const meta = index.get(s.category_id);
      return html`<div class="item bg-suggestion">
        ${avatar(meta?.group.key || "", s.icon || meta?.group.icon)}
        <span class="body">
          <span class="title">${s.name}</span>
          <span class="meta">Ø ${money(Math.round(s.average / 100) * 100)} in den letzten 3 Monaten</span>
        </span>
        <span class="bg-sg-action">
          <span class="small">Vorschlag: <b class="num">${money(s.suggested)}</b></span>
          <button class="btn small" data-adopt="${s.category_id}" data-amount="${s.suggested}" data-name="${s.name}">${icon("plus")} Übernehmen</button>
        </span>
      </div>`;
    })}</div>
  </section>`;
}

function infoCard(period) {
  return html`<section class="card bg-info">
    <h3>So funktionieren Budgets</h3>
    <ul class="small muted">
      <li>Jedes Budget gilt für deinen ${period.mode === "salary" ? "Gehaltsmonat" : "Zeitraum"} und beginnt danach von vorn.</li>
      <li>Ein Budget für eine ganze Kategorie zählt alle Unterkategorien mit.</li>
      <li><b>Mit Übertrag</b> wandert, was übrig bleibt, in den nächsten Monat. Überziehungen werden abgezogen.</li>
      <li><b>Bei deinem Tempo</b> rechnet hoch, was du bis zum Ende ausgibst, wenn es so weitergeht wie in den letzten 3 Monaten.</li>
    </ul>
    <a class="small" href="#/mehr/einstellungen">Zeitraum in den Einstellungen ändern</a>
  </section>`;
}

// ---------------------------------------------------------------------------- add / edit sheet

function budgetSheet({ data, groups, index, app, categoryId = null }) {
  const s = sheet(categoryId ? "Budget bearbeiten" : "Budget anlegen", html``);
  const setTitle = (title) => {
    $(".sheet-head h2", s.element).textContent = title;
    s.element.setAttribute("aria-label", title);
  };
  const existing = (id) => data.items.find((b) => b.category_id === id);
  const expenseGroups = groups.filter((g) => g.kind === "expense");
  let current = null;

  const showChoices = () => {
    current = null;
    setTitle("Budget anlegen");
    mount(s.body, html`
      <p class="muted mb-2">Wofür möchtest du ein Budget festlegen?</p>
      <div class="bg-choices">${expenseGroups.map((g) => html`<button type="button" class="bg-choice" data-choose="${g.id}">
        ${avatar(g.key, g.icon, true)}<span class="bg-choice-text"><span class="bg-choice-name">${g.name}</span>${existing(g.id) ? html`<span class="badge">hat Budget</span>` : ""}</span></button>`)}</div>
      <button type="button" class="btn block mt-2" data-action="pick-sub">${icon("list")} Unterkategorie wählen</button>
      <p class="small faint mt-1 bg-flush">Zum Beispiel nur „Lieferdienst“ statt ganz „Essen &amp; Trinken“.</p>`);
  };

  const showForm = (id, { fixed = false } = {}) => {
    const meta = index.get(id);
    if (!meta) return;
    current = id;
    const budget = existing(id);
    setTitle(budget ? "Budget bearbeiten" : "Budget anlegen");
    mount(s.body, html`
      <div class="bg-picked">
        ${avatar(meta.group.key, meta.category.icon || meta.group.icon)}
        <div class="body">
          <div class="title">${meta.category.name}</div>
          <div class="small muted">${meta.isGroup ? "ganze Kategorie mit allen Unterkategorien" : `Unterkategorie von ${meta.group.name}`}</div>
        </div>
        ${fixed ? "" : html`<button type="button" class="btn ghost small" data-action="back">Ändern</button>`}
      </div>
      ${budget && !fixed ? html`<p class="small muted mt-1 bg-flush">Für diese Kategorie gibt es schon ein Budget. Du änderst es.</p>` : ""}
      <form data-form class="mt-2" novalidate>
        <label class="field"><span>Betrag pro Monat</span>
          <span class="bg-amount"><input class="input num" name="amount" inputmode="decimal" autocomplete="off" placeholder="z. B. 300" value="${budget ? centsToInput(budget.amount) : ""}"><span class="bg-unit">€</span></span>
          <span class="help" data-average><span class="spinner" style="width:12px;height:12px;border-width:2px;vertical-align:-1px"></span> Durchschnitt wird berechnet …</span>
        </label>
        <label class="check"><input type="checkbox" name="rollover" ${budget?.rollover ? "checked" : ""}>
          <span><b>Mit Übertrag</b><br><span class="small muted">Was übrig bleibt, kommt im nächsten Monat dazu. Gibst du mehr aus, wird es abgezogen.</span></span></label>
        <p class="small neg hidden bg-flush" data-error></p>
        <div class="sheet-actions">
          ${budget
            ? html`<button type="button" class="btn danger" data-action="delete">${icon("trash")} Löschen</button><span class="spacer"></span>`
            : html`<button type="button" class="btn" data-close>Abbrechen</button>`}
          <button class="btn primary">${budget ? "Speichern" : "Budget anlegen"}</button>
        </div>
      </form>
      ${budget ? html`<div class="bg-links small">
        <a href="#/buchungen?category=${id}&start=${data.period.start}&end=${data.period.end}">${icon("list")} Buchungen in diesem Zeitraum</a>
        <a href="#/analyse/kategorie/${id}">${icon("chart")} Verlauf ansehen</a></div>` : ""}`);
    const input = $("input[name=amount]", s.body);
    setTimeout(() => input?.focus({ preventScroll: true }), 60);
    loadAverage(id, Boolean(budget));
  };

  const loadAverage = async (id, hasBudget) => {
    const hint = $("[data-average]", s.body);
    try {
      const report = await api.get(`/api/analysis/category/${id}?months=3&end=${shiftMonth(currentMonth(), -1)}`);
      if (current !== id || !hint.isConnected) return;
      const average = report.average || 0;
      if (average <= 0) {
        hint.textContent = "In den letzten 3 Monaten gab es hier keine Ausgaben.";
        return;
      }
      const rounded = Math.ceil(average / 1000) * 1000;
      mount(hint, html`Zuletzt im Schnitt <b class="num">${money(Math.round(average / 100) * 100)}</b> pro Monat (letzte 3 Monate).
        <button type="button" class="linklike" data-fill="${rounded}">${money(rounded)} eintragen</button>`);
      const input = $("input[name=amount]", s.body);
      if (!hasBudget && input && !input.value) input.value = centsToInput(rounded);
    } catch {
      if (hint.isConnected) hint.textContent = "";
    }
  };

  on(s.element, "click", "[data-choose]", (_e, target) => showForm(Number(target.dataset.choose)));
  on(s.element, "click", "[data-action=back]", () => showChoices());
  on(s.element, "click", "[data-fill]", (_e, target) => {
    const input = $("input[name=amount]", s.body);
    input.value = centsToInput(Number(target.dataset.fill));
    input.focus();
  });
  on(s.element, "click", "[data-action=pick-sub]", async () => {
    const id = await pickCategory({ kind: "expense", title: "Unterkategorie wählen" });
    if (!id || !s.element.isConnected) return;
    if (index.get(id)?.group.kind !== "expense") {
      toast("Budgets gibt es nur für Ausgaben-Kategorien.", { error: true });
      return;
    }
    showForm(id);
  });
  on(s.element, "click", "a[href^='#']", () => s.close());
  on(s.element, "click", "[data-action=delete]", async () => {
    const budget = existing(current);
    if (!budget) return;
    if (!(await confirmDialog("Budget löschen?", `Das Budget für „${budget.name}“ wird entfernt. Deine Buchungen bleiben unverändert.`, { confirm: "Löschen", danger: true }))) return;
    try {
      await api.del(`/api/budgets/${budget.category_id}`);
      toast("Budget gelöscht.");
      s.close();
      app.refresh();
    } catch (error) {
      showError(error);
    }
  });
  s.element.addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.target.closest("[data-form]");
    if (!form || current === null) return;
    const values = formData(form);
    const cents = parseEuro(values.amount);
    const error = $("[data-error]", form);
    if (!cents || cents <= 0) {
      error.textContent = "Bitte einen Betrag über 0 € eingeben, z. B. 300 oder 49,90.";
      error.classList.remove("hidden");
      $("input[name=amount]", form).focus();
      return;
    }
    error.classList.add("hidden");
    const budget = existing(current);
    const name = index.get(current)?.category.name || "";
    await busy(event.submitter, async () => {
      try {
        await api.put(`/api/budgets/${current}`, { amount: centsToInput(cents), rollover: values.rollover });
        toast(budget ? "Budget gespeichert." : `Budget für ${name} angelegt.`);
        s.close();
        app.refresh();
      } catch (e) {
        showError(e);
      }
    });
  });

  if (categoryId) showForm(categoryId, { fixed: true });
  else showChoices();
  return s;
}

// ---------------------------------------------------------------------------- page

export async function render(view, _route, app) {
  mount(view, skeleton(4));
  const [data, groups] = await Promise.all([api.get("/api/budgets"), categories()]);
  const index = categoryIndex(groups);
  const p = periodInfo(data.period);
  const items = data.items;

  mount(view, html`
    <div class="page-head">
      <div><h1>Budgets</h1><div class="sub">${periodLabel(data.period)}</div></div>
      <div class="actions"><button class="btn primary" data-action="add">${icon("plus")} Budget</button></div>
    </div>
    <div class="budgets-grid">
      <div class="stack">
        ${items.length ? html`${summaryCard(items, p)}${listCard(items, index, p, data.period)}` : emptyCard()}
      </div>
      <div class="stack">
        ${suggestionsCard(data.suggestions, index)}
        ${infoCard(data.period)}
      </div>
    </div>`);

  const offs = [
    on(view, "click", "[data-action=add]", () => budgetSheet({ data, groups, index, app })),
    on(view, "click", "[data-edit]", (_e, target) => budgetSheet({ data, groups, index, app, categoryId: Number(target.dataset.edit) })),
    on(view, "click", "[data-adopt]", (_e, target) =>
      busy(target, async () => {
        try {
          await api.put(`/api/budgets/${target.dataset.adopt}`, { amount: centsToInput(Number(target.dataset.amount)), rollover: false });
          toast(`Budget für ${target.dataset.name} angelegt.`);
          app.refresh();
        } catch (error) {
          showError(error);
        }
      }),
    ),
  ];
  return () => offs.forEach((off) => off());
}
