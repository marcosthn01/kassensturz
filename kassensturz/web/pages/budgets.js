// Budgets `#/ausgaben/budgets` (design-spec §5.9, §7.9): „Halte ich meine Grenzen ein?"
//
// One call, GET /api/budgets (api-contract §3.6): the running period (the same Gehaltsmonat as the
// Übersicht and Ausgaben, §1.1 rule 6), every budget with its status, and the suggestions.
// Layout: hero „Noch übrig in allen Budgets" with the Geld/Zeit meter pair, „Deine Budgets" (tap →
// edit sheet), „Vorschläge" (one tap makes a budget, with „Rückgängig"). Changes update the page in
// place: a suggestion row folds away and the new budget row unfolds in „Deine Budgets" (§7.9 AC).
//
// Read-only with respect to money: a budget is only a limit Kassensturz compares the bookings with.
// The only writes are PUT/DELETE /api/budgets/{category_id}. No third-party text is shown here
// (category names belong to the app or to the owner).
//
// Query: `edit=<category_id>` opens the sheet for that category (it creates the budget when none
// exists), `new=1` starts the new flow. Both are removed from the address once the sheet is open.

import { api, ApiError } from "../lib/api.js";
import { meter, meterPair } from "../lib/charts.js";
import {
  $, actionSheet, amountInput, avatar, busy, demoAllowed, emptyState, fitAmounts, group, hero, html, icon, iconTile, mount, on, pageHeader, row, section,
  sheet, showError, skeleton, submitState, switchRow, tag, toast,
} from "../lib/dom.js";
import { eur, eurWhole, parseEuro, pct, periodLabel } from "../lib/format.js";
import { budgetTotal, budgetWords, categories, pickCategory } from "../lib/shared.js";

export const css = "budgets";
export const shell = 2;

const AUSGABEN = { label: "Ausgaben", href: "#/ausgaben" };
const ISO = /^\d{4}-\d{2}-\d{2}$/;
const MAX_CENTS = 10_000_000_000; // 100 Mio. €, the server's limit for an amount
const STATES = new Set(["ok", "warn", "over"]);

const isCents = (value) => typeof value === "number" && Number.isFinite(value);
const idOk = (value) => /^\d{1,9}$/.test(String(value ?? ""));
const list = (value) => (Array.isArray(value) ? value : []);
const clamp01 = (value) => Math.max(0, Math.min(1, isCents(value) ? value : 0));
const count = (n) => Number(n).toLocaleString("de-DE");
const reducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
/** No-break spaces inside one phrase, so a narrow row breaks only between phrases. */
const keep = (text) => String(text).replace(/ /g, "\u00a0");

// ---------------------------------------------------------------------------- data

/** „Gehaltsmonat" in salary mode, „Monat" otherwise (vocabulary §1.4). */
function words(period) {
  const salary = period?.mode === "salary";
  return {
    one: salary ? "Gehaltsmonat" : "Monat",
    many: salary ? "Gehaltsmonate" : "Monate",
    per: salary ? "pro Gehaltsmonat" : "pro Monat",
    Per: salary ? "Pro Gehaltsmonat" : "Pro Monat",
    the: salary ? "diesen Gehaltsmonat" : "diesen Monat",
  };
}

function cleanPeriod(p) {
  const period = p && typeof p === "object" ? p : {};
  const ok = ISO.test(period.start || "") && ISO.test(period.end || "");
  const total = Number.isInteger(period.days_total) && period.days_total > 0 ? period.days_total : null;
  const elapsed = Number.isInteger(period.days_elapsed) ? Math.max(0, period.days_elapsed) : null;
  return { ...period, ok, total, elapsed: total !== null && elapsed !== null ? Math.min(elapsed, total) : null };
}

/** Only well-formed budgets reach the screen; missing numbers count as 0. */
function cleanItems(items) {
  return list(items)
    .filter((b) => b && idOk(b.category_id) && isCents(b.available))
    .map((b) => {
      const spent = isCents(b.spent) ? b.spent : 0;
      return {
        id: Number(b.category_id),
        name: typeof b.name === "string" && b.name ? b.name : "Budget",
        icon: b.icon || "target",
        group_key: b.group_key || "",
        amount: isCents(b.amount) ? b.amount : b.available,
        rollover: Boolean(b.rollover),
        carry: isCents(b.carry) ? b.carry : 0,
        available: b.available,
        spent,
        left: isCents(b.left) ? b.left : b.available - spent,
        per_day: isCents(b.per_day) ? b.per_day : 0,
        state: STATES.has(b.state) ? b.state : "ok",
        nested_in: idOk(b.nested_in) ? Number(b.nested_in) : null,
      };
    });
}

function cleanSuggestions(items, budgets) {
  const taken = new Set(budgets.map((b) => b.id));
  return list(items)
    .filter((s) => s && idOk(s.category_id) && isCents(s.suggested) && s.suggested > 0 && !taken.has(Number(s.category_id)))
    .map((s) => ({
      id: Number(s.category_id),
      name: typeof s.name === "string" && s.name ? s.name : "Kategorie",
      icon: s.icon || "dots",
      group_key: s.group_key || s.key || "",
      average: isCents(s.average) ? s.average : null,
      suggested: s.suggested,
    }));
}

/** id → {category, group} for every main and sub category. */
function categoryIndex(groups) {
  const index = new Map();
  for (const g of list(groups)) {
    if (!g || !idOk(g.id)) continue;
    index.set(Number(g.id), { category: g, group: g, main: true });
    for (const c of list(g.children)) if (c && idOk(c.id)) index.set(Number(c.id), { category: c, group: g, main: false });
  }
  return index;
}

/** Budgets exist only for spending: the main category (or its group) must be an expense one. */
const isExpense = (entry) => Boolean(entry && entry.group && entry.group.kind === "expense");

// ---------------------------------------------------------------------------- hero (§5.9.2, §4.14)

function heroBlock(items, total, period) {
  // The sums exactly as the server gives them (GET /api/budgets → total): every booking once, so a
  // sub-category budget inside a main-category budget (nested_in) is not counted twice.
  const { available, spent, left } = total;
  const over = items.filter((b) => b.state === "over").length;
  const warn = items.filter((b) => b.state === "warn").length;
  let status;
  if (over) status = { tone: "critical", text: `${count(over)} überschritten`, extra: warn ? `${count(warn)} ${warn === 1 ? "wird" : "werden"} knapp` : "" };
  else if (warn) status = { tone: "warning", text: warn === 1 ? "1 Budget wird knapp" : `${count(warn)} Budgets werden knapp` };
  else status = { tone: "good", text: "Du liegst im Plan" };
  const money = available > 0 ? Math.max(0, spent) / available : spent > 0 ? 1 : 0;
  const time = period.total ? (period.elapsed ?? period.total) / period.total : 1;
  // The „Geld" bar follows the overall pace (W18): graphite while Geld ≤ Zeit, amber when the money goes
  // faster than the time, red past the whole budget – not the colour of the worst single budget.
  const paceState = money > 1 ? "over" : money > clamp01(time) + 0.005 ? "warn" : "neutral";
  const day = period.total ? Math.max(1, period.elapsed ?? period.total) : null;
  return html`<div class="bu-hero">
    ${hero({ label: "Noch übrig in allen Budgets", cents: left, size: "md", status, id: "bu-hero" })}
    <div class="bu-pair">${meterPair({
      money,
      // Inside the pair an „over" bar keeps its own width (styles.css §4.14).
      moneyState: paceState,
      time: clamp01(time),
      moneyText: pct(Math.round(money * 100)),
      timeText: day ? `Tag ${count(day)} von ${count(period.total)}` : "",
    })}</div>
    <p class="hero-explain bu-explain">Ist „Geld“ kürzer als „Zeit“, gibst du langsamer aus, als die Zeit vergeht.</p>
  </div>`;
}

// ---------------------------------------------------------------------------- Deine Budgets (§5.9.3)

function budgetRow(b, tick, items = [], w = words(null)) {
  const ratio = b.available > 0 ? Math.max(0, b.spent) / b.available : b.spent > 0 ? 1 : 0;
  // One row layout on every page (W18): the state tag at the end (nothing while it is in the plan), the
  // meta starts with the shared budget words „noch 122 € übrig · 168 von 290 €".
  const end = b.state === "over" ? tag("critical", "überschritten") : b.state === "warn" ? tag("warning", "wird knapp") : "";
  const words0 = budgetWords(b);
  // Each part stays on one line („31,11 € pro Tag"); the lines may only break at the dots.
  const meta = words0.meta.split(" · ");
  if (b.per_day > 0) meta.push(`${eur(b.per_day)} pro Tag`);
  // The carried rest in plain words (ST-21): the carry adds up over all earlier periods, so it says „aus den
  // Vormonaten". (only the amount is kept together: the sentence may break, a line must never end in „…")
  if (b.rollover && b.carry > 0) meta.push(`${keep(`inkl. ${eurWhole(b.carry)}`)} aus den Vormonaten`);
  else if (b.rollover && b.carry < 0) meta.push(`${keep(`abzgl. ${eurWhole(-b.carry)}`)} Überziehung aus den Vormonaten`);
  // A sub-category budget inside a main-category budget: its spending already counts there (the hero
  // adds it once). Say so, so the sum above never looks wrong.
  const main = b.nested_in !== null ? items.find((x) => x.id === b.nested_in) : null;
  if (main) meta.push(`zählt bei ${main.name} mit`);
  const metaText = meta.map((part) => (part.length > 24 ? part : keep(part))).join(" · ");
  // The row's own words are its name (title first, WCAG 2.5.3); „bearbeiten" is said, not shown.
  return html`<button type="button" class="item bu-row" data-action="bu-edit" data-cat="${b.id}">
    ${avatar(b.group_key, b.icon)}
    <span class="body">
      <span class="bu-line"><span class="title">${b.name}</span>${end}</span>
      ${meter(ratio, b.state, tick, { dense: true, hidden: true })}
      <span class="meta">${metaText}</span><span class="sr-only">, bearbeiten</span>
    </span>
  </button>`;
}

function budgetsSection(items, period, w) {
  const tick = period.total && period.elapsed !== null ? clamp01(period.elapsed / period.total) : null;
  return section({
    title: "Deine Budgets",
    body: group(items.map((b) => budgetRow(b, tick, items, w)), { cls: "bu-list" }),
    foot: tick !== null ? "Der Strich zeigt, wo du heute stehen dürftest." : "",
    id: "bu-budgets",
  });
}

function emptyBlock() {
  return html`<div class="bu-empty">${emptyState({
    icon: "target",
    title: "Noch keine Budgets",
    text: "Lege eine Grenze pro Kategorie fest, z. B. 250 € für Freizeit. Kassensturz warnt dich, bevor es knapp wird.",
    action: { label: "Budget festlegen", action: "bu-add", primary: true },
  })}</div>`;
}

// ---------------------------------------------------------------------------- Vorschläge (§5.9.4)

// Calm words (lead decision 5): the amount stands in the row, the button only says what it does.
function suggestionRow(s, w) {
  const meta = [s.average !== null ? keep(`üblich ${eurWhole(s.average)}`) : "", `${keep(`Vorschlag ${eurWhole(s.suggested)}`)} ${w.per}`].filter(Boolean).join(" · ");
  return html`<div class="item bu-sg" data-sg="${s.id}">
    <button type="button" class="bu-sg-main" data-action="bu-custom" data-cat="${s.id}">
      ${avatar(s.group_key, s.icon)}
      <span class="body"><span class="title">${s.name}</span><span class="meta">${meta}</span><span class="sr-only">, eigenen Betrag festlegen</span></span>
    </button>
    <button type="button" class="btn small bu-adopt" data-action="bu-adopt" data-cat="${s.id}" aria-label="Als Budget: ${s.name}, ${eurWhole(s.suggested)}">Als Budget</button>
  </div>`;
}

function suggestionsSection(suggestions, w) {
  if (!suggestions.length) return "";
  return section({
    title: "Vorschläge",
    body: group(suggestions.map((s) => suggestionRow(s, w)), { cls: "bu-sgs" }),
    foot: `Üblich heißt: so viel wie im Schnitt deiner letzten 6 ${w.many}. „Als Budget“ legt das Budget mit dem Vorschlag an.`,
    id: "bu-suggestions",
  });
}

// ---------------------------------------------------------------------------- states

function noDataBlock(test) {
  return html`<div class="bu-empty">${emptyState({
    icon: "target",
    title: "Noch keine Ausgaben",
    text: "Sobald Buchungen da sind, legst du hier Grenzen pro Kategorie fest – und Kassensturz warnt dich, bevor es knapp wird.",
    action: test ? { label: "Beispieldaten laden", action: "bu-demo", primary: true } : { label: "Konto verbinden", href: "#/konten/verbinden", primary: true },
  })}</div>`;
}

function errorCard(error) {
  const text = error instanceof ApiError && error.message ? error.message : "Bitte versuch es gleich noch einmal.";
  return html`<div class="card bu-error" role="alert">
    <p class="bu-error-title">Die Budgets konnten nicht geladen werden.</p>
    <p class="bu-error-text">${text}</p>
    <button type="button" class="btn small" data-action="bu-retry">${icon("refresh", { size: 16 })}Erneut versuchen</button>
  </div>`;
}

// ---------------------------------------------------------------------------- motion (§7.9: the row moves, height over --dur-base)

/** Fold a row away (instant under reduced motion). Resolves when it is gone from view. */
function foldAway(element) {
  return new Promise((resolve) => {
    if (!element || !element.isConnected || reducedMotion()) return resolve();
    let finished = false;
    const done = () => {
      if (finished) return;
      finished = true;
      resolve();
    };
    element.style.height = `${element.offsetHeight}px`;
    element.style.minHeight = "0px";
    element.classList.add("bu-moving");
    element.addEventListener("transitionend", (event) => event.propertyName === "height" && done());
    requestAnimationFrame(() => requestAnimationFrame(() => {
      Object.assign(element.style, { height: "0px", paddingTop: "0px", paddingBottom: "0px", opacity: "0" });
    }));
    setTimeout(done, 520);
  });
}

/** Unfold a freshly drawn row from 0 to its height. */
function unfold(element) {
  if (!element || reducedMotion()) return;
  const height = element.offsetHeight;
  Object.assign(element.style, { height: "0px", minHeight: "0px", paddingTop: "0px", paddingBottom: "0px", opacity: "0" });
  element.classList.add("bu-moving");
  let cleared = false;
  const clear = () => {
    if (cleared) return;
    cleared = true;
    element.classList.remove("bu-moving");
    Object.assign(element.style, { height: "", minHeight: "", paddingTop: "", paddingBottom: "", opacity: "" });
  };
  element.addEventListener("transitionend", (event) => event.propertyName === "height" && clear());
  requestAnimationFrame(() => requestAnimationFrame(() => {
    Object.assign(element.style, { height: `${height}px`, paddingTop: "", paddingBottom: "", opacity: "1" });
  }));
  setTimeout(clear, 520);
}

// ---------------------------------------------------------------------------- page

export async function render(view, route, app) {
  view.classList.add("bu-page");
  mount(view, skeleton("hero"));
  const back = route.parent || AUSGABEN;
  const query = route.query || {};
  let token = 0;
  let queue = Promise.resolve();
  let state = { items: [], total: budgetTotal(null), suggestions: [], period: cleanPeriod(null), index: new Map(), w: words(null) };

  // The page lives exactly as long as its view is in the document: the shell removes the view on
  // every navigation, refresh, idle lock and logout. Listeners sit on the view and go with it, so the
  // page needs no cleanup function.
  const live = () => view.isConnected;
  /** Changes run one after the other, so two quick taps never draw over each other. */
  const serial = (task) => {
    queue = queue.then(() => task()).catch((error) => {
      if (!error?.cancelled && live()) showError(error);
    });
    return queue;
  };

  async function fetchState() {
    const [data, groups] = await Promise.all([api.get("/api/budgets"), categories()]);
    const d = data && typeof data === "object" ? data : {};
    const items = cleanItems(d.items);
    const period = cleanPeriod(d.period);
    return { items, total: budgetTotal(d), suggestions: cleanSuggestions(d.suggestions, items), period, index: categoryIndex(groups), w: words(period) };
  }

  /** No bookings at all (§6.5): one empty state with one action, nothing to add yet. */
  const noData = () => !state.items.length && !state.suggestions.length && app.state?.has_data === false;

  function content() {
    const { items, total, suggestions, period, w } = state;
    if (noData()) return noDataBlock(Boolean(app.state?.test_instance) && demoAllowed(app.state));
    return html`${items.length ? html`${heroBlock(items, total, period)}${budgetsSection(items, period, w)}` : emptyBlock()}
      ${suggestionsSection(suggestions, w)}`;
  }

  function frame() {
    const { period, w } = state;
    mount(view, html`${pageHeader({
      title: "Budgets",
      back,
      actions: noData() ? [] : [{ icon: "plus", label: "Budget hinzufügen", action: "bu-add" }],
      subtitle: { key: "budgets", explain: `Grenzen pro Kategorie für ${w.the}.`, context: period.ok ? periodLabel(period.start, period.end) : "" },
    })}
      <div class="bu-content" data-bu-content>${content()}</div>`);
  }

  function paint() {
    const box = $("[data-bu-content]", view);
    if (!box) return frame();
    mount(box, content());
    box.classList.remove("is-stale");
    fitAmounts(box);
    return undefined;
  }

  /** Re-read the budgets and redraw the content in place (header, scroll and focus stay). */
  async function reload({ leaving = null, arriving = null } = {}) {
    const my = ++token;
    const box = $("[data-bu-content]", view);
    const request = fetchState();
    request.catch(() => {}); // handled below, after the row has folded away
    await foldAway(leaving);
    // Like app.refresh(): the old content fades to 50 % only when reading takes longer than 150 ms.
    const stale = setTimeout(() => box?.classList.add("is-stale"), 150);
    let next;
    try {
      next = await request;
    } catch (error) {
      box?.classList.remove("is-stale");
      if (!error?.cancelled && live()) showError(error);
      return false;
    } finally {
      clearTimeout(stale);
    }
    if (my !== token || !live()) return false;
    state = next;
    paint();
    const target = arriving ? view.querySelector(arriving) : null;
    if (target) {
      const rowEl = target.closest(".item") || target;
      unfold(rowEl);
      target.focus({ preventScroll: true });
    }
    return true;
  }

  // ------------------------------------------------------------------ writes

  async function putBudget(id, cents, rollover) {
    await api.put(`/api/budgets/${Number(id)}`, { amount_cents: cents, rollover: Boolean(rollover) });
  }

  const rowOf = (id) => `[data-action="bu-edit"][data-cat="${Number(id)}"]`;
  const suggestionOf = (id) => `[data-sg="${Number(id)}"]`;

  /**
   * Toast with „Rückgängig": restore what was there before (`before` null: delete the new budget,
   * else put the old amount and switch back). The undo itself runs even when the page was left in
   * between; the page only redraws while it is still on screen.
   */
  function undoToast(message, before, id) {
    toast(message, {
      action: {
        label: "Rückgängig",
        onClick: () => serial(async () => {
          try {
            if (before) await putBudget(id, before.amount, before.rollover);
            else await api.del(`/api/budgets/${Number(id)}`);
          } catch (error) {
            if (!error?.cancelled) showError(error);
            return;
          }
          if (!live()) return;
          await reload({
            leaving: before ? null : view.querySelector(rowOf(id)),
            arriving: before ? rowOf(id) : `${suggestionOf(id)} [data-action="bu-adopt"]`,
          });
        }),
      },
    });
  }

  /** „Als Budget" on a suggestion: one tap makes the budget; the row moves into „Deine Budgets" (§7.9 AC). */
  function adopt(button) {
    const id = Number(button.dataset.cat);
    const s = state.suggestions.find((x) => x.id === id);
    if (!s || button.getAttribute("aria-busy") === "true") return;
    const per = state.w.per;
    serial(() => busy(button, async () => {
      if (!live()) return;
      try {
        await putBudget(id, s.suggested, false);
      } catch (error) {
        if (!error?.cancelled) showError(error);
        return;
      }
      undoToast(`Budget ${s.name}: ${eurWhole(s.suggested)} ${per}`, null, id);
      await reload({ leaving: button.closest(".item"), arriving: rowOf(id) });
    }));
  }

  // ------------------------------------------------------------------ sheets

  /** „Budget für …": the main expense categories, then „Unterkategorie wählen" (lib/shared.js pickCategory). */
  function openChooser() {
    const mains = [...state.index.values()].filter((e) => e.main && isExpense(e));
    const have = new Map(state.items.map((b) => [b.id, b]));
    const rows = mains.map((e) => {
      const b = have.get(Number(e.category.id));
      return row({
        lead: avatar(e.group.key, e.group.icon),
        title: e.category.name,
        meta: b ? `Budget: ${eurWhole(b.amount)} ${state.w.per}` : undefined,
        action: "bu-choose",
        data: { cat: Number(e.category.id) },
      });
    });
    const s = sheet("Budget für …", html`
      <p class="sheet-sub">Wähle eine Kategorie. Ihre Unterkategorien zählen mit.</p>
      ${group(rows)}
      <div class="bu-sub">${group([row({
        lead: iconTile("list"),
        title: "Unterkategorie wählen",
        meta: "Zum Beispiel nur Lieferdienst statt ganz Essen & Trinken.",
        action: "bu-sub",
        kind: "setting",
        cls: "bu-sub-row",
      })])}</div>`, { detent: "large", className: "bu-sheet" });
    on(s.element, "click", "[data-action=bu-choose]", (_e, target) => {
      s.close();
      openEditor(Number(target.dataset.cat));
    });
    on(s.element, "click", "[data-action=bu-sub]", async () => {
      s.close();
      const id = await pickCategory({ kind: "expense", title: "Budget für …" });
      if (!id || !live()) return;
      if (!isExpense(state.index.get(Number(id)))) {
        toast("Budgets gibt es nur für Ausgaben.", { error: true });
        return;
      }
      openEditor(Number(id));
    });
  }

  /** Edit / new sheet (§5.9): amount per period, „Üblich", rollover switch, „Budget löschen". */
  function openEditor(id, { amount = null } = {}) {
    const entry = state.index.get(Number(id));
    if (!isExpense(entry)) {
      toast(entry ? "Budgets gibt es nur für Ausgaben." : "Diese Kategorie gibt es nicht.", { error: true });
      return;
    }
    const w = state.w;
    const name = entry.category.name || "Budget";
    const existing = state.items.find((b) => b.id === Number(id)) || null;
    const suggestion = state.suggestions.find((x) => x.id === Number(id)) || null;
    const start = isCents(amount) ? amount : existing ? existing.amount : null;
    const errorId = `bu-error-${Number(id)}`;
    const period = state.period;
    const s = sheet(name, html`<form class="bu-form" data-bu-form novalidate>
        <p class="bu-amount-label" aria-hidden="true">${w.Per}</p>
        <div class="bu-amount">${amountInput("amount", start, { label: w.Per, placeholder: "0" })}<span class="bu-unit" aria-hidden="true">€</span></div>
        <p class="field-error bu-amount-error" id="${errorId}" data-bu-error hidden>${icon("exclamation-circle", { size: 13 })}<span>Bitte einen Betrag über 0 € eingeben, z. B. 250.</span></p>
        <p class="bu-usual" data-bu-usual aria-live="polite">Üblich: wird berechnet …</p>
        ${group([switchRow({
          name: "rollover",
          label: "Rest ins nächste Budget mitnehmen",
          help: `Was du nicht ausgibst, kommt im nächsten ${w.one} dazu – Überzogenes wird abgezogen.`,
          checked: existing ? existing.rollover : false,
        })])}
        ${existing && period.ok ? html`<div class="bu-links">${group([row({
          title: "Buchungen ansehen",
          meta: periodLabel(period.start, period.end),
          href: `#/buchungen?category=${Number(id)}&start=${period.start}&end=${period.end}`,
          cls: "bu-link-row",
        })])}</div>` : ""}
        ${existing ? html`<div class="bu-delete"><button type="button" class="btn danger" data-bu-delete>Budget löschen</button></div>` : ""}
      </form>`, {
      detent: "auto",
      className: "bu-sheet",
      lead: { label: "Abbrechen" },
      trail: { label: "Sichern", strong: true, disabled: start === null, action: () => save() },
    });
    const root = $("[data-bu-form]", s.element);
    const input = $("input[name=amount]", root);
    const errorLine = $("[data-bu-error]", root);
    const saveButton = $("[data-sheet-trail]", s.element);
    const usual = $("[data-bu-usual]", root);
    input.setAttribute("aria-describedby", errorId);
    let saving = false;
    let touched = start !== null;
    // D07: the field is as wide as its value (Safari has no field-sizing), so value and „€" sit in the middle.
    const sizeInput = () => {
      input.style.width = `${Math.max(2, input.value.length) + 0.3}ch`;
    };
    sizeInput();
    input.addEventListener("input", sizeInput);

    const cents = () => {
      const value = parseEuro(input.value);
      return value && value > 0 && value <= MAX_CENTS ? value : null;
    };
    const refreshButton = () => {
      submitState(saveButton, { busy: saving, ready: Boolean(cents()) });
    };
    const showAmountError = (show) => {
      errorLine.hidden = !show;
      if (show) input.setAttribute("aria-invalid", "true");
      else input.removeAttribute("aria-invalid");
    };

    root.addEventListener("submit", (event) => event.preventDefault());
    root.addEventListener("input", (event) => {
      if (event.target === input) touched = true;
      if (!errorLine.hidden && cents()) showAmountError(false);
      refreshButton();
    });
    input.addEventListener("blur", () => showAmountError(Boolean(input.value.trim()) && !cents()));
    input.addEventListener("keydown", (event) => {
      if (event.key !== "Enter") return;
      event.preventDefault();
      if (cents()) save();
      else showAmountError(true);
    });

    // „Üblich": the suggestion's own average (same number as its row), else the category report.
    const showUsual = (average) => {
      if (!usual.isConnected) return;
      if (!isCents(average)) {
        usual.textContent = "Für einen Vergleich fehlt noch Verlauf.";
        return;
      }
      usual.textContent = `Üblich: ${eurWhole(average)} ${w.per}`;
      // A new budget starts with the usual amount, rounded up to 10 € (like the suggestions).
      if (!existing && !touched && !input.value && average > 0) {
        // Same look as amountInput() („1.830,00").
        input.value = (Math.ceil(average / 1000) * 10).toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
        sizeInput();
        refreshButton();
      }
    };
    if (suggestion && suggestion.average !== null) showUsual(suggestion.average);
    else {
      // 7 periods: the running one plus the last 6 whole ones, the same window as the suggestions (B13).
      api.get(`/api/analysis/category/${Number(id)}?by=period&months=7`)
        .then((report) => showUsual(report && isCents(report.average) ? report.average : null))
        .catch((error) => {
          if (usual.isConnected && !error?.cancelled) usual.textContent = "";
        });
    }

    async function save() {
      if (saving) return;
      const value = cents();
      if (!value) {
        showAmountError(true);
        input.focus();
        return;
      }
      const rollover = Boolean($("input[name=rollover]", root)?.checked);
      saving = true;
      refreshButton();
      try {
        await busy(saveButton, () => putBudget(id, value, rollover));
      } catch (error) {
        saving = false;
        refreshButton();
        if (!error?.cancelled) showError(error);
        return;
      }
      s.markClean();
      s.close();
      undoToast(`Budget ${name}: ${eurWhole(value)} ${w.per}`, existing ? { amount: existing.amount, rollover: existing.rollover } : null, id);
      serial(() => (live() ? reload({ leaving: existing ? null : view.querySelector(suggestionOf(id)), arriving: rowOf(id) }) : null));
    }

    on(root, "click", "[data-bu-delete]", async (_e, button) => {
      const yes = await actionSheet({
        title: `Budget für ${name} löschen?`,
        message: "Deine Buchungen bleiben, wie sie sind.",
        actions: [{ label: "Budget löschen", value: true, danger: true }],
      });
      if (yes !== true || !existing) return;
      try {
        await busy(button, () => api.del(`/api/budgets/${Number(id)}`));
      } catch (error) {
        if (!error?.cancelled) showError(error);
        return;
      }
      s.markClean();
      s.close();
      toast("Budget gelöscht", {
        action: {
          label: "Rückgängig",
          onClick: () => serial(async () => {
            try {
              await putBudget(id, existing.amount, existing.rollover);
            } catch (error) {
              if (!error?.cancelled) showError(error);
              return;
            }
            if (live()) await reload({ leaving: view.querySelector(suggestionOf(id)), arriving: rowOf(id) });
          }),
        },
      });
      serial(() => (live() ? reload({ leaving: view.querySelector(rowOf(id)) }) : null));
    });
    return s;
  }

  // ------------------------------------------------------------------ first load

  try {
    state = await fetchState();
  } catch (error) {
    if (error?.cancelled) return null;
    mount(view, html`${pageHeader({ title: "Budgets", back })}${errorCard(error)}`);
    on(view, "click", "[data-action=bu-retry]", () => app.refresh());
    return null;
  }
  if (!live()) return null;
  frame();

  on(view, "click", "[data-action=bu-add]", () => openChooser());
  on(view, "click", "[data-action=bu-edit]", (_e, target) => openEditor(Number(target.dataset.cat)));
  on(view, "click", "[data-action=bu-custom]", (_e, target) => {
    const s = state.suggestions.find((x) => x.id === Number(target.dataset.cat));
    openEditor(Number(target.dataset.cat), { amount: s ? s.suggested : null });
  });
  on(view, "click", "[data-action=bu-adopt]", (_e, target) => adopt(target));
  on(view, "click", "[data-action=bu-demo]", (_e, button) => busy(button, async () => {
    try {
      await api.post("/api/demo/load");
      toast("Beispieldaten geladen.");
      await app.refresh();
    } catch (error) {
      if (!error?.cancelled) showError(error);
    }
  }));

  // Deep links into the sheets (§5.9 „Query"), opened once after the first render; the address
  // forgets them right away, so a refresh or the back button does not open the sheet again.
  if (query.edit !== undefined || query.new !== undefined) {
    app.setQuery({});
    const edit = idOk(query.edit) ? Number(query.edit) : null;
    const fresh = query.new === "1";
    if (edit !== null || fresh) {
      setTimeout(() => {
        if (!live()) return;
        if (edit !== null) openEditor(edit);
        else openChooser();
      }, 0);
    }
  }

  return null;
}
