// Buchungen: every booking across all accounts with search, filters (kept in the URL so other pages can link
// here, e.g. #/buchungen?account=5, ?merchant=netflix, ?category=12, ?contract=3), day groups, paging and a
// sheet for entering a booking by hand.

import { api, qs } from "../lib/api.js";
import { $, avatar, busy, emptyState, formData, html, icon, mount, on, sheet, showError, skeleton, toast } from "../lib/dom.js";
import { centsToInput, dateShort, eur, isoDate, parseEuro } from "../lib/format.js";
import {
  accountOptions,
  accounts as loadAccounts,
  categories as loadCategories,
  invalidateCaches,
  openTransaction,
  pickCategory,
  txListByDay,
} from "../lib/shared.js";

export const css = true;

const PAGE_SIZE = 100;
const MAX_LIMIT = 500; // the API caps limit at 500
const SEARCH_DELAY = 250;

const KINDS = [
  ["", "Alle"],
  ["expense", "Ausgaben"],
  ["income", "Einnahmen"],
  ["transfer", "Umbuchungen"],
  ["pending", "Vorgemerkt"],
  ["uncategorized", "Ohne Kategorie"],
  ["excluded", "Ausgeschlossen"],
];

const PERIODS = [
  ["", "Alle"],
  ["month", "Dieser Monat"],
  ["lastmonth", "Letzter Monat"],
  ["90", "Letzte 90 Tage"],
  ["year", "Dieses Jahr"],
  ["custom", "Eigener Zeitraum"],
];

// Same rule the API uses to treat a search term as an amount ("15,99", "12", "8.50 €").
const AMOUNT_RE = /^[-+]?\d+([.,]\d{1,2})?\s*€?$/;
const ISO_RE = /^\d{4}-\d{2}-\d{2}$/;

// ---------------------------------------------------------------------------- filter state <-> URL

function readState(query) {
  const digits = (value) => (/^\d+$/.test(value || "") ? value : "");
  const iso = (value) => (ISO_RE.test(value || "") ? value : "");
  const account = query.account || "";
  const state = {
    q: query.q || "",
    kind: KINDS.some(([key]) => key && key === query.kind) ? query.kind : "",
    account: account === "shared" || account === "private" || /^\d+(,\d+)*$/.test(account) ? account : "",
    category: digits(query.category),
    merchant: query.merchant || "",
    contract: digits(query.contract),
    period: PERIODS.some(([key]) => key && key === query.period) ? query.period : "",
    start: iso(query.start),
    end: iso(query.end),
  };
  // Convenience for links from other pages: ?month=2026-10 means that calendar month.
  if (/^\d{4}-\d{2}$/.test(query.month || "") && !state.start && !state.end && !state.period) {
    const [y, m] = query.month.split("-").map(Number);
    state.period = "custom";
    state.start = `${query.month}-01`;
    state.end = isoDate(new Date(y, m, 0));
  }
  if (!state.period && (state.start || state.end)) state.period = "custom";
  if (state.period !== "custom") {
    state.start = "";
    state.end = "";
  }
  return state;
}

function urlQuery(state) {
  const custom = state.period === "custom";
  return {
    q: state.q.trim(),
    kind: state.kind,
    account: state.account,
    category: state.category,
    merchant: state.merchant,
    contract: state.contract,
    period: state.period,
    start: custom ? state.start : "",
    end: custom ? state.end : "",
  };
}

/** Preset -> concrete dates (computed at request time so a saved link "Dieser Monat" stays current). */
function periodRange(state) {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const y = today.getFullYear();
  const m = today.getMonth();
  switch (state.period) {
    case "month":
      return { start: isoDate(new Date(y, m, 1)), end: isoDate(new Date(y, m + 1, 0)) };
    case "lastmonth":
      return { start: isoDate(new Date(y, m - 1, 1)), end: isoDate(new Date(y, m, 0)) };
    case "90":
      return { start: isoDate(new Date(y, m, today.getDate() - 89)), end: isoDate(today) };
    case "year":
      return { start: `${y}-01-01`, end: `${y}-12-31` };
    case "custom":
      // dates typed the wrong way round still mean "between these two days"
      return state.start && state.end && state.start > state.end
        ? { start: state.end, end: state.start }
        : { start: state.start, end: state.end };
    default:
      return { start: "", end: "" };
  }
}

function apiPath(state, offset, limit) {
  const { start, end } = periodRange(state);
  return `/api/transactions${qs({
    q: state.q.trim(),
    kind: state.kind,
    account: state.account,
    category: state.category,
    merchant: state.merchant,
    contract: state.contract,
    start,
    end,
    limit,
    offset,
  })}`;
}

/** Filters besides the kind chips. */
function hasFilters(state) {
  return Boolean(state.q.trim() || state.account || state.category || state.merchant || state.contract || state.period);
}

/** Number of active filters incl. search and kind (a single one has its own ×, so "Alle zurücksetzen" waits for two). */
function activeCount(state) {
  return [state.q.trim(), state.kind, state.account, state.category, state.merchant, state.contract, state.period].filter(Boolean).length;
}

function amountSearch(term) {
  const text = term.trim();
  if (!AMOUNT_RE.test(text)) return null;
  const cents = parseEuro(text);
  return cents ? Math.abs(cents) : null;
}

function countLabel(n) {
  return n === 1 ? "1 Buchung" : `${n.toLocaleString("de-DE")} Buchungen`;
}

// ---------------------------------------------------------------------------- page

export async function render(view, route, app) {
  mount(view, skeleton(6));
  const [accountList, groups] = await Promise.all([loadAccounts(), loadCategories()]);
  const state = readState(route.query);

  let items = [];
  let total = 0;
  let sum = 0;
  let token = 0;
  let timer = null;
  let merchantName = "";
  let contractName = "";

  const findCategory = (id) => {
    for (const group of groups) {
      if (String(group.id) === String(id)) return { name: group.name, key: group.key, icon: group.icon, kind: group.kind };
      const child = group.children.find((c) => String(c.id) === String(id));
      if (child) return { name: child.name, key: group.key, icon: group.icon, kind: group.kind };
    }
    return null;
  };

  const accountLabel = (value) => {
    if (!value) return "Alle Konten";
    if (value === "shared") return "Gemeinschaftskonten";
    if (value === "private") return "Private Konten";
    if (value.includes(",")) return `${value.split(",").length} Konten`;
    return accountList.find((a) => String(a.id) === value)?.name || "Unbekanntes Konto";
  };

  const periodLabel = () => {
    if (state.period !== "custom") return state.period ? PERIODS.find(([key]) => key === state.period)[1] : "Zeitraum";
    const { start, end } = periodRange(state);
    if (start && end) return start === end ? dateShort(start) : `${dateShort(start)} – ${dateShort(end)}`;
    if (start) return `ab ${dateShort(start)}`;
    if (end) return `bis ${dateShort(end)}`;
    return "Eigener Zeitraum";
  };

  // An account from a link may be hidden (not offered by accountOptions): keep it selectable.
  const accountSelectOptions = () => {
    const extra = /^\d+$/.test(state.account) && !accountList.some((a) => !a.hidden && String(a.id) === state.account);
    return html`${accountOptions(accountList, state.account)}${extra ? html`<option value="${state.account}" selected>${accountLabel(state.account)}</option>` : ""}`;
  };

  mount(view, html`<div class="bk" data-bk-root>
    <div class="page-head">
      <div><h1>Buchungen</h1><div class="sub" data-bk-summary><span class="skeleton bk-sub-skel"></span></div></div>
      <div class="actions">
        <a class="btn" href="#/mehr/import">${icon("upload")} CSV-Import</a>
        <button class="btn primary" data-bk-action="add">${icon("plus")} Buchung</button>
      </div>
    </div>
    <div class="bk-filters">
      <div class="search bk-search" role="search">
        ${icon("search")}
        <input class="input" type="search" data-bk-search value="${state.q}" placeholder="Händler, Zweck, Notiz oder Betrag"
          aria-label="Buchungen durchsuchen" autocomplete="off" enterkeyhint="search" spellcheck="false">
        <button type="button" class="bk-clear ${state.q ? "" : "hidden"}" data-bk-action="clear-search" aria-label="Suche leeren">${icon("close")}</button>
      </div>
      <p class="bk-hint hidden" data-bk-hint></p>
      <div class="chips bk-kinds" data-bk-kinds></div>
      <div data-bk-chiprow></div>
      <div data-bk-range></div>
    </div>
    <div class="bk-results" data-bk-results aria-live="polite">${skeleton(6)}</div>
  </div>`);

  const root = $("[data-bk-root]", view);
  const searchInput = $("[data-bk-search]", root);
  const results = $("[data-bk-results]", root);

  // ------------------------------------------------------------------ rendering

  function renderHint() {
    const cents = amountSearch(state.q);
    const hint = $("[data-bk-hint]", root);
    hint.textContent = cents ? `Suche nach dem Betrag ${eur(cents)}` : "";
    hint.classList.toggle("hidden", !cents);
    $("[data-bk-action=clear-search]", root).classList.toggle("hidden", !state.q);
  }

  /** keepRange: leave the date inputs alone (re-rendering them would interrupt someone typing a date). */
  function renderFilters({ keepRange = false } = {}) {
    mount($("[data-bk-kinds]", root), html`${KINDS.map(([key, label]) => html`<button type="button" class="chip ${state.kind === key ? "active" : ""}"
      data-bk-kind="${key}" aria-pressed="${state.kind === key ? "true" : "false"}">${label}</button>`)}`);

    const category = state.category ? findCategory(state.category) : null;
    const clear = (what, label) => html`<button type="button" class="fchip-x" data-bk-clear="${what}" aria-label="${label}">${icon("close")}</button>`;
    mount($("[data-bk-chiprow]", root), html`
      <div class="bk-fchips">
        <span class="fchip ${state.account ? "on" : ""}">
          <label class="fchip-main">
            ${icon(state.account === "shared" ? "shared" : "bank")}<span class="fchip-label">${accountLabel(state.account)}</span>${icon("down", "chev")}
            <select data-bk-filter="account" aria-label="Konto">${accountSelectOptions()}</select>
          </label>
          ${state.account ? clear("account", "Kontofilter entfernen") : ""}
        </span>
        <span class="fchip ${state.category ? "on" : ""}">
          <button type="button" class="fchip-main" data-bk-action="category" aria-label="Kategorie wählen">
            ${icon(category ? category.icon : "tag")}<span class="fchip-label">${state.category ? category?.name || "Unbekannte Kategorie" : "Kategorie"}</span>${icon("down", "chev")}
          </button>
          ${state.category ? clear("category", "Kategoriefilter entfernen") : ""}
        </span>
        <span class="fchip ${state.period ? "on" : ""}">
          <label class="fchip-main">
            ${icon("calendar")}<span class="fchip-label">${periodLabel()}</span>${icon("down", "chev")}
            <select data-bk-filter="period" aria-label="Zeitraum">${PERIODS.map(([key, label]) => html`<option value="${key}" ${state.period === key ? "selected" : ""}>${label}</option>`)}</select>
          </label>
          ${state.period ? clear("period", "Zeitraum entfernen") : ""}
        </span>
        ${state.merchant ? html`<span class="fchip on special"><span class="fchip-main static">${icon("bag")}<span class="fchip-label">Händler: ${merchantName || state.merchant}</span></span>${clear("merchant", "Händlerfilter entfernen")}</span>` : ""}
        ${state.contract ? html`<span class="fchip on special"><span class="fchip-main static">${icon("contract")}<span class="fchip-label">Vertrag: ${contractName || `#${state.contract}`}</span></span>${clear("contract", "Vertragsfilter entfernen")}</span>` : ""}
        ${activeCount(state) >= 2 ? html`<button type="button" class="linklike small bk-reset" data-bk-action="reset">Alle zurücksetzen</button>` : ""}
      </div>`);

    const rangeBox = $("[data-bk-range]", root);
    const custom = state.period === "custom";
    if (keepRange && custom && rangeBox.firstElementChild) return;
    mount(rangeBox, custom ? html`<div class="bk-range">
        <label class="field"><span>Von</span><input class="input" type="date" data-bk-filter="start" value="${state.start}"></label>
        <label class="field"><span>Bis</span><input class="input" type="date" data-bk-filter="end" value="${state.end}"></label>
      </div>` : "");
  }

  function renderSummary() {
    const element = $("[data-bk-summary]", root);
    if (!total) {
      mount(element, html`Keine Buchungen`);
      return;
    }
    const noSum = state.kind === "transfer" || state.kind === "excluded";
    mount(element, html`${countLabel(total)}${noSum
      ? html` · <span title="Umbuchungen und ausgeschlossene Buchungen zählen nicht zu Einnahmen und Ausgaben">zählen nicht zur Summe</span>`
      : html` · Summe <span class="num ${sum > 0 ? "pos" : ""}" title="Ohne Umbuchungen und ausgeschlossene Buchungen">${eur(sum, { sign: true })}</span>`}`);
  }

  function emptyView() {
    const filtered = hasFilters(state);
    let content;
    if (!filtered && state.kind === "pending") {
      content = emptyState("clock", "Nichts vorgemerkt", "Vorgemerkte Zahlungen, z. B. von Apple Pay, stehen hier, bis die Bank sie bucht.");
    } else if (!filtered && state.kind === "uncategorized") {
      content = emptyState("check", "Alles einsortiert", "Jede Buchung hat eine Kategorie.");
    } else if (!filtered && state.kind === "excluded") {
      content = emptyState("eyeoff", "Nichts ausgeschlossen", "Buchungen, die du aus den Auswertungen nimmst (z. B. Auslagen, die erstattet werden), findest du hier.");
    } else if (!filtered && !state.kind) {
      content = emptyState("list", "Noch keine Buchungen", "Verbinde ein Konto oder importiere eine CSV-Datei aus deinem Online-Banking.",
        html`<div class="bk-empty-actions"><a class="btn primary" href="#/mehr/verbindungen">${icon("bank")} Konto verbinden</a><a class="btn" href="#/mehr/import">${icon("upload")} CSV importieren</a></div>`);
    } else {
      const term = state.q.trim();
      const text = term
        ? `Nichts passt zu „${term}“. Prüf die Schreibweise oder setz die Filter zurück.`
        : state.period
          ? "In diesem Zeitraum passt keine Buchung zu deinen Filtern. Wähl einen längeren Zeitraum oder setz die Filter zurück."
          : "Keine Buchung passt zu deinen Filtern. Setz sie zurück, um wieder alle zu sehen.";
      content = emptyState("search", "Keine Buchungen gefunden", text, html`<button type="button" class="btn" data-bk-action="reset">Filter zurücksetzen</button>`);
    }
    return html`<section class="card">${content}</section>`;
  }

  function renderResults() {
    if (!items.length) {
      mount(results, emptyView());
      return;
    }
    const left = total - items.length;
    mount(results, html`
      <section class="card tight bk-list" data-bk-list>${txListByDay(items)}</section>
      ${left > 0
        ? html`<div class="bk-loadmore">
            <button type="button" class="btn" data-bk-action="more">${icon("down")} Weitere laden</button>
            <span class="small faint">${items.length.toLocaleString("de-DE")} von ${total.toLocaleString("de-DE")} angezeigt</span></div>`
        : items.length > 12 ? html`<p class="small faint bk-end">Das waren alle ${countLabel(total)}.</p>` : ""}`);
    // txListByDay renders day headers and lists as flat siblings; wrap each day so its sticky header
    // scrolls away together with the day's bookings instead of piling up.
    const list = $("[data-bk-list]", results);
    for (const header of [...list.querySelectorAll(":scope > .list-day")]) {
      const day = document.createElement("div");
      day.className = "bk-day";
      header.before(day);
      const rows = header.nextElementSibling;
      day.append(header);
      if (rows?.classList.contains("list")) day.append(rows);
    }
  }

  function renderError(error) {
    mount(results, html`<section class="card"><div class="callout alert">${icon("alert")}<div>
      <div class="title">Buchungen konnten nicht geladen werden</div><div class="text">${error?.message || "Unbekannter Fehler."}</div></div></div>
      <button type="button" class="btn mt-2" data-bk-action="retry">${icon("refresh")} Erneut versuchen</button></section>`);
    mount($("[data-bk-summary]", root), html`–`);
  }

  // ------------------------------------------------------------------ data

  /** Fetch `count` bookings from offset 0 in chunks the API accepts. */
  async function fetchFirst(count) {
    let out = null;
    for (;;) {
      const have = out ? out.items.length : 0;
      const limit = Math.min(MAX_LIMIT, count - have);
      const data = await api.get(apiPath(state, have, limit));
      if (!out) out = data;
      else out.items.push(...data.items);
      if (data.items.length < limit || out.items.length >= count) return out;
    }
  }

  /** (Re)load the list. keep: reload as many rows as are currently shown (after an edit). */
  async function load({ keep = false } = {}) {
    const mine = ++token;
    results.classList.add("is-loading");
    results.setAttribute("aria-busy", "true");
    try {
      const data = await fetchFirst(keep ? Math.max(PAGE_SIZE, items.length) : PAGE_SIZE);
      if (mine !== token) return false;
      items = data.items;
      total = data.total;
      sum = data.sum;
      const knownMerchant = state.merchant && items.find((t) => t.merchant_key === state.merchant)?.merchant;
      if (knownMerchant && knownMerchant !== merchantName) {
        merchantName = knownMerchant;
        renderFilters();
      }
      renderResults();
      renderSummary();
      return true;
    } catch (error) {
      if (mine !== token) return false;
      console.warn(error);
      renderError(error);
      return false;
    } finally {
      if (mine === token) {
        results.classList.remove("is-loading");
        results.removeAttribute("aria-busy");
      }
    }
  }

  async function loadMore(button) {
    const mine = token;
    await busy(button, async () => {
      try {
        const data = await api.get(apiPath(state, items.length, PAGE_SIZE));
        if (mine !== token) return;
        const seen = new Set(items.map((t) => t.id));
        items = items.concat(data.items.filter((t) => !seen.has(t.id)));
        total = data.total;
        sum = data.sum;
      } catch (error) {
        showError(error);
      }
    });
    if (mine !== token) return;
    renderResults();
    renderSummary();
    $("[data-bk-action=more]", results)?.focus({ preventScroll: true });
  }

  function apply({ keepRange = false } = {}) {
    clearTimeout(timer);
    app.setQuery(urlQuery(state));
    renderFilters({ keepRange });
    renderHint();
    return load();
  }

  const reloadAfterChange = () => load({ keep: true });

  // Re-rendering the filter row replaces its controls; give keyboard users their focus back.
  let keyboard = false;
  root.addEventListener("keydown", () => (keyboard = true), true);
  root.addEventListener("pointerdown", () => (keyboard = false), true);
  const refocus = (selector) => {
    if (keyboard) $(selector, root)?.focus({ preventScroll: true });
  };

  // ------------------------------------------------------------------ events (on our own root, which dies with
  // the next render, so nothing piles up on the shared #view element)

  on(root, "input", "[data-bk-search]", (_event, input) => {
    state.q = input.value;
    renderHint();
    clearTimeout(timer);
    timer = setTimeout(apply, SEARCH_DELAY);
  });
  on(root, "keydown", "[data-bk-search]", (event, input) => {
    if (event.key === "Enter") {
      event.preventDefault();
      state.q = input.value;
      apply();
      if (matchMedia("(pointer: coarse)").matches) input.blur();
    } else if (event.key === "Escape" && input.value) {
      event.stopPropagation();
      input.value = "";
      state.q = "";
      apply();
    }
  });
  on(root, "click", "[data-bk-action=clear-search]", () => {
    searchInput.value = "";
    state.q = "";
    apply();
    searchInput.focus();
  });

  on(root, "click", "[data-bk-kind]", (_event, chip) => {
    if (state.kind === chip.dataset.bkKind) return;
    state.kind = chip.dataset.bkKind;
    apply();
    refocus(`[data-bk-kind="${state.kind}"]`);
    $(`[data-bk-kind="${state.kind}"]`, root)?.scrollIntoView({ block: "nearest", inline: "nearest" });
  });

  on(root, "change", "[data-bk-filter]", (_event, input) => {
    const what = input.dataset.bkFilter;
    if (what === "account") state.account = input.value;
    if (what === "period") {
      state.period = input.value;
      if (state.period === "custom" && !state.start && !state.end) {
        const today = new Date();
        state.end = isoDate(today);
        state.start = isoDate(new Date(today.getFullYear(), today.getMonth(), today.getDate() - 30));
      }
      if (state.period !== "custom") {
        state.start = "";
        state.end = "";
      }
    }
    if (what === "start" || what === "end") {
      state[what] = ISO_RE.test(input.value) ? input.value : "";
      apply({ keepRange: true });
      return;
    }
    apply();
    refocus(`[data-bk-filter=${what}]`);
  });

  on(root, "click", "[data-bk-action=category]", async () => {
    const id = await pickCategory({ title: "Nach Kategorie filtern", current: state.category ? Number(state.category) : null });
    if (!id) return;
    state.category = String(id);
    apply();
    refocus("[data-bk-action=category]");
  });

  on(root, "click", "[data-bk-clear]", (_event, button) => {
    const what = button.dataset.bkClear;
    state[what] = "";
    if (what === "period") {
      state.start = "";
      state.end = "";
    }
    apply();
    const target = { account: "[data-bk-filter=account]", category: "[data-bk-action=category]", period: "[data-bk-filter=period]" }[what];
    refocus(target || "[data-bk-search]");
  });

  on(root, "click", "[data-bk-action=reset]", () => {
    Object.assign(state, { q: "", kind: "", account: "", category: "", merchant: "", contract: "", period: "", start: "", end: "" });
    searchInput.value = "";
    apply();
  });

  on(root, "click", "[data-bk-action=retry]", () => load({ keep: true }));
  on(root, "click", "[data-bk-action=more]", (_event, button) => loadMore(button));

  on(root, "click", "[data-tx]", (event, row) => {
    // Other pages may have left delegated [data-tx] handlers on #view; keep this click to ourselves.
    event.stopPropagation();
    openTransaction(Number(row.dataset.tx), { onChange: reloadAfterChange });
  });

  on(root, "click", "[data-bk-action=add]", () =>
    addBooking({
      accountList,
      findCategory,
      preset: state.account,
      kind: state.kind,
      onSaved: async (id) => {
        const ok = await load({ keep: true });
        if (!ok) return;
        const row = $(`[data-tx="${id}"]`, results);
        if (row) {
          row.classList.add("bk-flash");
          row.scrollIntoView({ block: "center", behavior: "smooth" });
          toast("Buchung gespeichert.");
        } else {
          toast("Buchung gespeichert. Sie passt gerade nicht zu deinen Filtern.");
        }
      },
    }),
  );

  // Links inside sheets opened from here (e.g. "Alle von Netflix", the contract badge) navigate but would leave
  // the sheet open on top of the new page: close it first.
  const onDocumentClick = (event) => {
    const link = event.target.closest?.(".overlay .sheet a[href^='#/']");
    if (!link || event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey) return;
    const closer = link.closest(".sheet").querySelector("[data-close]");
    if (!closer) return;
    event.preventDefault();
    closer.click();
    location.hash = link.getAttribute("href");
  };
  document.addEventListener("click", onDocumentClick);

  // ------------------------------------------------------------------ go

  renderFilters();
  renderHint();
  app.setQuery(urlQuery(state));
  load();

  if (state.contract) {
    api.get(`/api/contracts/${state.contract}`)
      .then((contract) => {
        contractName = contract.user_name || contract.name || "";
        if (root.isConnected) renderFilters();
      })
      .catch(() => {});
  }

  return () => {
    clearTimeout(timer);
    token++;
    document.removeEventListener("click", onDocumentClick);
  };
}

// ---------------------------------------------------------------------------- manual booking

function addBooking({ accountList, findCategory, preset, kind, onSaved }) {
  const visible = accountList.filter((a) => !a.hidden);
  if (!visible.length) {
    toast("Leg zuerst ein Konto an: Mehr → Konten.", { error: true });
    return;
  }
  const chosen = (/^\d+$/.test(preset || "") && visible.find((a) => String(a.id) === preset))
    || visible.find((a) => a.manual && a.type === "cash")
    || visible.find((a) => a.type === "giro" && !a.shared)
    || visible[0];
  let direction = kind === "income" ? "in" : "out";
  let categoryId = null;

  const s = sheet("Buchung hinzufügen", html`<form data-bk-add novalidate>
    <div class="segmented bk-dir" role="group" aria-label="Art der Buchung">
      <button type="button" data-dir="out" class="${direction === "out" ? "active" : ""}" aria-pressed="${direction === "out" ? "true" : "false"}">${icon("arrowdown")} Ausgabe</button>
      <button type="button" data-dir="in" class="${direction === "in" ? "active" : ""}" aria-pressed="${direction === "in" ? "true" : "false"}">${icon("up")} Einnahme</button>
    </div>
    <label class="field bk-amount"><span>Betrag</span>
      <span class="bk-amount-wrap"><input class="input num" name="amount" inputmode="decimal" autocomplete="off" placeholder="0,00" required><span class="bk-cur" aria-hidden="true">€</span></span>
    </label>
    <div class="grid cols-2 bk-pair">
      <label class="field"><span>Konto</span><select class="input" name="account_id">
        ${visible.map((a) => html`<option value="${a.id}" ${a.id === chosen.id ? "selected" : ""}>${a.name}${a.shared ? " (gemeinsam)" : ""}</option>`)}
      </select></label>
      <label class="field"><span>Datum</span><input class="input" type="date" name="date" value="${isoDate(new Date())}" required></label>
    </div>
    <p class="small muted bk-acc-hint" data-acc-hint></p>
    <label class="field"><span>Händler / Gegenpartei</span><input class="input" name="counterparty" maxlength="120" autocomplete="off" placeholder="z. B. Wochenmarkt"></label>
    <label class="field"><span>Verwendungszweck <span class="faint">(optional)</span></span><input class="input" name="purpose" maxlength="240" autocomplete="off" placeholder="z. B. Obst und Gemüse"></label>
    <div class="field"><span>Kategorie <span class="faint">(optional)</span></span><div data-cat></div></div>
    <p class="small neg hidden" data-error role="alert"></p>
    <div class="sheet-actions">
      <button type="button" class="btn" data-close>Abbrechen</button>
      <button type="submit" class="btn primary">${icon("check")} Speichern</button>
    </div>
  </form>`);

  const form = $("[data-bk-add]", s.element);
  const errorBox = $("[data-error]", form);

  const renderCategory = () => {
    const category = categoryId ? findCategory(categoryId) : null;
    mount($("[data-cat]", form), category
      ? html`<div class="bk-catpick"><button type="button" class="bk-catbtn" data-pick-cat>${avatar(category.key, category.icon, true)}<span class="ellipsis">${category.name}</span></button>
          <button type="button" class="btn ghost icon" data-clear-cat aria-label="Kategorie entfernen">${icon("close")}</button></div>`
      : html`<div class="bk-catpick"><button type="button" class="bk-catbtn" data-pick-cat><span class="avatar sm">${icon("sparkle")}</span>
          <span class="body"><span>Automatisch erkennen</span><span class="tiny faint">Tippen, um selbst zu wählen</span></span>${icon("right")}</button></div>`);
  };

  const renderAccountHint = () => {
    const account = visible.find((a) => String(a.id) === form.account_id.value);
    $("[data-acc-hint]", form).textContent = !account
      ? ""
      : account.manual
        ? `Der Kontostand von „${account.name}“ wird um den Betrag angepasst.`
        : `„${account.name}“ wird von der Bank abgerufen. Trag hier nur ein, was dort fehlt – der Kontostand ändert sich dadurch nicht.`;
  };

  renderCategory();
  renderAccountHint();

  on(form, "click", "[data-dir]", (_event, button) => {
    direction = button.dataset.dir;
    form.querySelectorAll("[data-dir]").forEach((b) => {
      b.classList.toggle("active", b === button);
      b.setAttribute("aria-pressed", b === button ? "true" : "false");
    });
    const category = categoryId ? findCategory(categoryId) : null;
    if (category && category.kind !== "neutral" && category.kind !== (direction === "in" ? "income" : "expense")) {
      categoryId = null;
      renderCategory();
    }
  });
  on(form, "click", "[data-pick-cat]", async () => {
    const id = await pickCategory({ current: categoryId, kind: direction === "in" ? "income" : "expense" });
    if (!id) return;
    categoryId = id;
    renderCategory();
  });
  on(form, "click", "[data-clear-cat]", () => {
    categoryId = null;
    renderCategory();
  });
  form.account_id.addEventListener("change", renderAccountHint);
  form.amount.addEventListener("input", () => {
    errorBox.classList.add("hidden");
    form.amount.removeAttribute("aria-invalid");
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = formData(form);
    const cents = parseEuro(data.amount);
    const fail = (message, field) => {
      errorBox.textContent = message;
      errorBox.classList.remove("hidden");
      if (field) {
        field.setAttribute("aria-invalid", "true");
        field.focus();
      }
    };
    if (!cents) return fail("Bitte einen Betrag eingeben, z. B. 12,50.", form.amount);
    if (!ISO_RE.test(data.date)) return fail("Bitte ein Datum wählen.", form.date);
    errorBox.classList.add("hidden");
    const body = {
      account_id: Number(data.account_id),
      date: data.date,
      amount: centsToInput(Math.abs(cents)),
      direction,
      counterparty: data.counterparty.trim(),
      purpose: data.purpose.trim(),
      category_id: categoryId,
    };
    await busy(event.submitter || $("[type=submit]", form), async () => {
      try {
        const result = await api.post("/api/transactions", body);
        invalidateCaches();
        s.close();
        await onSaved(result.id);
      } catch (error) {
        showError(error);
      }
    });
  });
}
