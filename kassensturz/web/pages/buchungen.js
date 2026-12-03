// Buchungen `#/buchungen` (design-spec §5.5): „Was ist auf meinen Konten passiert?"
// Every booking of every account, newest first, in day groups. A sticky search with the filter button
// (count badge), the segmented control [Alle | Ausgaben | Einnahmen], removable chips for the active
// filters, a summary line with the sum, the Stichwort as a collection (§7.13), paging by 50, the
// filter sheet (§5.5.1) and the sheet for a booking entered by hand (§5.5.3). The booking sheet
// itself is shared (`openTransaction`, lib/shared.js, §5.5.2).
//
// The filters live in the URL, so other pages link here: q, account, category, tag, kind, start,
// end, merchant, contract, and tx (opens the booking sheet once). The old `month=YYYY-MM` still means
// that calendar month.
//
// Security (security-model §3.8, §3.12, §3.23): everything goes through html`` (escaped) and mount();
// raw() only for constant attributes, no storage, network only through lib/api.js. Third-party text (counterparty,
// merchant, the purpose) only appears as data: rows show the merchant or counterparty as a title,
// the purpose is shown only in the booking sheet under „Text des Absenders", IBANs only masked as the
// API sends them. Nothing here moves money: a booking entered by hand is a note in the overview.

import { api, qs } from "../lib/api.js";
import {
  $, actionSheet, amountInput, avatar, busy, CHEVRON, chips, dateField, emptyState, fitMetas, html, icon, iconTile, mount, on, pageHeader,
  raw, searchField, segmented, sheet, showError, skeleton, submitState, toast,
} from "../lib/dom.js";
import { centsToInput, dateShortDE, eur, isoDate, parseEuro, parseISO, periodLabel, todayISO } from "../lib/format.js";
import { accounts as loadAccounts, categories as loadCategories, invalidateCaches, openTransaction, pickAccount, pickCategory, txListByDay } from "../lib/shared.js";

export const css = true;
export const shell = 2;

const PAGE = 50;
const MAX_LIMIT = 500; // the API caps `limit` at 500
const DEBOUNCE = 250;
const MAX_CENTS = 10_000_000_000; // 100 Mio. €, the server's limit for one booking
const ISO = /^\d{4}-\d{2}-\d{2}$/;
const ID = /^\d{1,9}$/;

const KINDS = ["", "expense", "income", "transfer", "pending", "uncategorized", "excluded"];
// The segmented control above the list (W22); every other kind („Vorgemerkt" …) is a filter of the sheet.
const KIND_CHIPS = [["", "Alle"], ["expense", "Ausgaben"], ["income", "Einnahmen"]];
const KIND_LABELS = {
  "": "Alle", expense: "Ausgaben", income: "Einnahmen", transfer: "Zwischen deinen Konten", pending: "Vorgemerkt",
  uncategorized: "Ohne Kategorie", excluded: "Nicht mitgezählt",
};
const CHIP_KINDS = new Set(KIND_CHIPS.map(([value]) => value));
const EMPTY_FILTERS = { kind: "", account: "", category: "", tag: "", merchant: "", contract: "", start: "", end: "" };

const SUBTITLE_EXPLAIN = "Alle Umsätze deiner Konten. Tippe eine Buchung an, um sie einzuordnen.";

let seq = 0;

// ---------------------------------------------------------------------------- filter state <-> URL

const validISO = (value) => typeof value === "string" && ISO.test(value) && isoDate(parseISO(value)) === value;
const clip = (value, max) => String(value ?? "").replace(/\s+/g, " ").trim().slice(0, max);

/** The page's filters from the route query; anything malformed is dropped (fail closed: no filter). */
export function readState(query = {}) {
  const digits = (value) => (ID.test(String(value ?? "")) ? String(value) : "");
  const account = String(query.account ?? "");
  const state = {
    q: clip(query.q, 100),
    kind: KINDS.includes(query.kind) ? query.kind : "",
    account: /^(shared|private|\d{1,9}(,\d{1,9}){0,19})$/.test(account) ? account : "",
    category: digits(query.category),
    tag: clip(query.tag, 100),
    merchant: clip(query.merchant, 80),
    contract: digits(query.contract),
    start: validISO(query.start) ? query.start : "",
    end: validISO(query.end) ? query.end : "",
  };
  // Older links: ?month=2026-10 means that calendar month.
  if (!state.start && !state.end && /^\d{4}-(0[1-9]|1[0-2])$/.test(String(query.month ?? ""))) {
    const [y, m] = query.month.split("-").map(Number);
    state.start = `${query.month}-01`;
    state.end = isoDate(new Date(y, m, 0));
  }
  if (state.start && state.end && state.start > state.end) [state.start, state.end] = [state.end, state.start];
  return state;
}

/** What goes into the address bar (never `tx`: the booking sheet opens once). */
function urlQuery(state) {
  return {
    q: state.q.trim(), kind: state.kind, account: state.account, category: state.category, tag: state.tag,
    merchant: state.merchant, contract: state.contract, start: state.start, end: state.end,
  };
}

function listPath(state, offset, limit) {
  let { start, end } = state;
  if (start && end && start > end) [start, end] = [end, start];
  return `/api/transactions${qs({
    q: state.q.trim().slice(0, 100), kind: state.kind, account: state.account, category: state.category, tag: state.tag,
    merchant: state.merchant, contract: state.contract, start, end, limit, offset,
  })}`;
}

/** Filters behind the filter chip (design-spec §5.5: account, category, tag, start/end, merchant, contract, kind ∉ chips). */
export function filterCount(state) {
  return [state.account, state.category, state.tag, state.start || state.end, state.merchant, state.contract, !CHIP_KINDS.has(state.kind)]
    .filter(Boolean).length;
}

const isFiltered = (state) => Boolean(state.q.trim() || state.kind || filterCount(state));

export const countLabel = (n) => (n === 1 ? "1 Buchung" : `${Number(n || 0).toLocaleString("de-DE")} Buchungen`);

function rangeLabel(start, end) {
  if (start && end) return start === end ? dateShortDE(start) : periodLabel(start, end);
  if (start) return `ab ${dateShortDE(start)}`;
  if (end) return `bis ${dateShortDE(end)}`;
  return "";
}

// From the Mac's today (QA-19), so „Letzte 90 Tage" ends on the same day as everything else.
const shiftDays = (days) => {
  const d = parseISO(todayISO());
  d.setHours(12, 0, 0, 0);
  d.setDate(d.getDate() + days);
  return isoDate(d);
};

/** Fetch `count` bookings from offset 0 in chunks the API accepts. */
async function fetchRows(state, count) {
  let out = null;
  for (;;) {
    const have = out ? out.items.length : 0;
    const limit = Math.min(MAX_LIMIT, count - have);
    const data = await api.get(listPath(state, have, limit));
    if (!data || !Array.isArray(data.items)) throw new Error("Ungültige Antwort.");
    if (!out) out = { items: data.items.slice(), total: data.total, sum: data.sum };
    else out.items.push(...data.items);
    if (data.items.length < limit || out.items.length >= count) return out;
  }
}

function calendarMonth(offset) {
  const now = new Date();
  return { start: isoDate(new Date(now.getFullYear(), now.getMonth() + offset, 1)), end: isoDate(new Date(now.getFullYear(), now.getMonth() + offset + 1, 0)) };
}

/** The page's own error card with „Erneut versuchen" (data-bk-retry). Only our own German texts reach the screen. */
function errorCard(error) {
  return html`<div class="card bk-error" role="alert">
    <p class="bk-error-title">${icon("exclamation-circle", { size: 20 })}<span>Buchungen konnten nicht geladen werden</span></p>
    <p class="bk-error-text">${error?.message || "Unerwarteter Fehler. Versuch es gleich noch einmal."}</p>
    <button type="button" class="btn small" data-bk-retry>Erneut versuchen</button>
  </div>`;
}

// ---------------------------------------------------------------------------- page

export async function render(view, route, app) {
  view.classList.add("bk-page");
  mount(view, skeleton("list"));

  const state = readState(route.query);
  const deepTx = ID.test(String(route.query.tx ?? "")) ? Number(route.query.tx) : null;
  const filtered = isFiltered(state);
  // Back to this page (tab tap, ‹ back): load as many rows as were loaded before, so the shell can put
  // the same row back on top (W36). The count lives in the shell's memory only, never in storage.
  const restore = route.restore && typeof route.restore === "object" ? route.restore : null;
  const restoreRows = restore && Number(restore.rows) > PAGE ? Math.min(Number(restore.rows), 2000) : 0;
  const firstLoad = restoreRows
    ? fetchRows(state, restoreRows).catch(() => {
      restore.skip = true; // the same rows cannot come back: start at the top instead
      return api.get(listPath(state, 0, PAGE));
    })
    : api.get(listPath(state, 0, PAGE));

  let accountList;
  let groups;
  let first;
  let everything;
  let contractInfo;
  let merchantInfo;
  try {
    [accountList, groups, first, everything, contractInfo, merchantInfo] = await Promise.all([
      loadAccounts(),
      loadCategories(),
      firstLoad.catch((error) => ({ error })),
      filtered ? api.get("/api/transactions?limit=1").catch(() => null) : null,
      state.contract ? api.get(`/api/contracts/${state.contract}`).catch(() => null) : null,
      state.merchant ? api.get(`/api/transactions${qs({ merchant: state.merchant, limit: 1 })}`).catch(() => null) : null,
    ]);
  } catch (error) {
    // QA-03: the accounts or categories did not load – the page keeps its own header and „Erneut versuchen".
    if (error?.cancelled) return null;
    mount(view, html`${pageHeader({ title: "Buchungen", subtitle: SUBTITLE_EXPLAIN })}${errorCard(error)}`);
    const off = on(view, "click", "[data-bk-retry]", (_event, button) => busy(button, () => app.refresh()));
    return () => off();
  }

  const listOk = first && !first.error && Array.isArray(first.items);
  let items = listOk ? first.items.slice() : [];
  let total = listOk ? Number(first.total) || 0 : 0;
  let sum = listOk ? Number(first.sum) || 0 : 0;
  const allTotal = filtered ? (everything && Number.isFinite(everything.total) ? everything.total : null) : listOk ? total : null;
  const visibleAccounts = accountList.filter((a) => !a.hidden);
  let contractName = contractInfo ? String(contractInfo.user_name || contractInfo.name || "") : "";
  let merchantName = merchantInfo?.items?.[0]?.merchant || "";

  let disposed = false;
  let token = 0;
  let searchTimer = null;
  let staleTimer = null;
  let loadingMore = false;
  let observer = null;
  let periodCache = null;
  const timers = new Set();
  const later = (fn, ms) => {
    const id = setTimeout(() => {
      timers.delete(id);
      if (!disposed) fn();
    }, ms);
    timers.add(id);
    return id;
  };

  // ------------------------------------------------------------------ lookups

  const findCategory = (id) => {
    for (const g of groups || []) {
      if (String(g.id) === String(id)) return { name: g.name, key: g.key, icon: g.icon, kind: g.kind };
      const child = (g.children || []).find((c) => String(c.id) === String(id));
      if (child) return { name: child.name, key: g.key, icon: g.icon, kind: g.kind };
    }
    return null;
  };

  const accountLabel = (value) => {
    if (!value) return "Alle Konten";
    if (value === "shared") return "Nur Gemeinschaftskonto";
    if (value === "private") return "Nur private Konten";
    if (value.includes(",")) return `${value.split(",").length} Konten`;
    return accountList.find((a) => String(a.id) === value)?.name || "Unbekanntes Konto";
  };

  const sameTag = (a, b) => String(a).toLocaleLowerCase("de-DE") === String(b).toLocaleLowerCase("de-DE");

  /** The tag as the owner spells it (the URL may hold another case). */
  const tagSpelling = () => {
    const wanted = state.tag.toLocaleLowerCase("de-DE");
    for (const tx of items) {
      const hit = (tx.tag_list || []).find((t) => String(t).toLocaleLowerCase("de-DE") === wanted);
      if (hit) return hit;
    }
    return state.tag;
  };

  // ------------------------------------------------------------------ the empty app (no bookings at all)

  if (listOk && total === 0 && (!filtered || allTotal === 0)) {
    const noAccounts = visibleAccounts.length === 0;
    mount(view, html`
      ${pageHeader({ title: "Buchungen", subtitle: SUBTITLE_EXPLAIN, actions: noAccounts ? [] : [{ icon: "plus", label: "Buchung von Hand eintragen", action: "bk-add" }] })}
      <div class="bk-empty-page">
        ${noAccounts
          ? html`${emptyState({ icon: "list", title: "Noch keine Buchungen", text: "Deine Bank verbindest du einmal am Mac – Kassensturz kann dort nur lesen. Danach erscheinen deine Umsätze hier von selbst.", action: { label: "Konto verbinden", href: "#/konten/verbinden", primary: true } })}
            <p class="bk-empty-foot"><a href="#/einstellungen/import">Oder eine CSV-Datei importieren</a></p>`
          : emptyState({ icon: "list", title: "Noch keine Buchungen", text: "Sobald deine Bank Umsätze meldet, erscheinen sie hier von selbst. Bargeld trägst du mit dem Plus oben ein.", action: { label: "Buchung von Hand eintragen", action: "bk-add", primary: true } })}
      </div>`);
    const offAdd = on(view, "click", "[data-action=bk-add]", () => addBooking({ accountList, findCategory, preset: "", kind: "", onSaved: () => app.refresh() }));
    return () => {
      disposed = true;
      offAdd();
    };
  }

  // ------------------------------------------------------------------ the page

  const context = Number.isFinite(allTotal) && allTotal > 0 ? countLabel(allTotal) : "";
  mount(view, html`
    ${pageHeader({
      title: "Buchungen",
      subtitle: { key: "buchungen", explain: SUBTITLE_EXPLAIN, context },
      actions: [{ icon: "plus", label: "Buchung von Hand eintragen", action: "bk-add" }],
    })}
    <div class="bk-search" role="search">${searchField({ name: "q", placeholder: "Suchen", value: state.q })}
      <button type="button" class="nav-plain bk-filter-btn" data-bk-filter aria-haspopup="dialog" aria-label="Filter">${icon("filter", { size: 22, stroke: 2 })}<span class="bk-badge" data-bk-badge aria-hidden="true" hidden></span></button></div>
    <div class="bk-controls" data-bk-controls></div>
    <div class="bk-status" data-bk-status aria-live="polite"></div>
    <div class="bk-results" data-bk-results></div>
    <div class="bk-foot" data-bk-foot></div>`);

  const controls = $("[data-bk-controls]", view);
  const status = $("[data-bk-status]", view);
  const results = $("[data-bk-results]", view);
  // A day group that comes into view (content-visibility) gets its row metas fitted then (W17).
  results.addEventListener("contentvisibilityautostatechange", (event) => {
    if (!event.skipped && event.target instanceof Element) fitMetas(event.target);
  }, true);
  const foot = $("[data-bk-foot]", view);
  const searchInput = $(".bk-search input", view);

  // ------------------------------------------------------------------ rendering

  /**
   * The full-width segmented control (Alle | Ausgaben | Einnahmen) and the active filter chips (W22). The
   * control is drawn once and only updated, so its focus stays; „Filter" is the icon button beside the
   * search field, with a count badge while filters are on.
   */
  function renderControls() {
    if (!controls.firstElementChild) {
      mount(controls, html`
        <div class="bk-segbar">${segmented({ fit: true, name: "bk-kind", label: "Welche Buchungen", value: CHIP_KINDS.has(state.kind) ? state.kind : "", options: KIND_CHIPS.map(([value, label]) => ({ value, label })) })}</div>
        <div class="bk-active" data-bk-active></div>`);
    }
    const seg = $("[data-seg=bk-kind]", controls);
    const buttons = seg ? [...seg.querySelectorAll(":scope > button")] : [];
    const index = Math.max(0, buttons.findIndex((b) => (b.dataset.value || "") === (CHIP_KINDS.has(state.kind) ? state.kind : "")));
    buttons.forEach((b, i) => {
      b.setAttribute("aria-checked", i === index ? "true" : "false");
      b.tabIndex = i === index ? 0 : -1;
    });
    seg?.style.setProperty("--i", index);
    const n = filterCount(state);
    const filterButton = $("[data-bk-filter]", view);
    const badge = $("[data-bk-badge]", view);
    filterButton?.classList.toggle("active", n > 0);
    filterButton?.setAttribute("aria-label", n ? `Filter, ${n} aktiv` : "Filter");
    if (badge) {
      badge.hidden = n === 0;
      badge.textContent = n ? String(n) : "";
    }

    const category = state.category ? findCategory(state.category) : null;
    const active = [];
    if (state.account) active.push({ value: "account", label: accountLabel(state.account) });
    if (state.category) active.push({ value: "category", label: category?.name || "Unbekannte Kategorie" });
    if (state.tag) active.push({ value: "tag", label: tagSpelling() });
    if (state.merchant) active.push({ value: "merchant", label: merchantName || state.merchant });
    if (state.contract) active.push({ value: "contract", label: `Vertrag: ${contractName || "unbekannt"}` });
    if (state.start || state.end) active.push({ value: "period", label: rangeLabel(state.start, state.end) });
    if (!CHIP_KINDS.has(state.kind)) active.push({ value: "kind", label: KIND_LABELS[state.kind] });
    const activeBox = $("[data-bk-active]", controls);
    activeBox.hidden = !active.length;
    mount(activeBox, active.length ? chips(active.map((a) => ({ ...a, removable: true })), { name: "bk-active", label: "Aktive Filter", wrap: true }) : "");
  }


  function renderStatus() {
    if (results.querySelector(".bk-error")) {
      mount(status, "");
      return;
    }
    if (state.tag && total > 0) {
      mount(status, html`<section class="card bk-collection" aria-label="Sammlung">
        <span class="bk-col-icon" aria-hidden="true">${icon("tag", { size: 20 })}</span>
        <div class="bk-col-body">
          <h2 class="bk-col-title">${tagSpelling()}</h2>
          <p class="bk-col-meta">${countLabel(total)} · Summe ${eur(sum)}</p>
          <button type="button" class="btn small bk-col-btn" data-bk-tags>Alle Stichwörter</button>
        </div>
      </section>`);
      return;
    }
    if (!total) {
      mount(status, "");
      return;
    }
    let text;
    if (!isFiltered(state)) {
      // The subtitle already says „741 Buchungen" after the first visits: do not say it twice.
      if ($(".subtitle", view)?.textContent.trim() === countLabel(total)) {
        mount(status, "");
        return;
      }
      text = countLabel(total);
    } else if (state.kind === "transfer" || state.kind === "excluded") {
      text = `${total.toLocaleString("de-DE")} Treffer · zählen nicht zur Summe`;
    } else {
      text = `${total.toLocaleString("de-DE")} Treffer · Summe ${eur(sum, { sign: true })}`;
    }
    mount(status, html`<p class="bk-summary">${text}</p>`);
  }

  /** One day block: the shared day head and group, wrapped so the sticky head leaves with its day. */
  function dayBlock(day, dayItems) {
    // The account only when several accounts are in one list without an account filter (W17).
    const showAccount = !state.account && new Set(items.map((t) => t.account_id ?? t.account_name)).size > 1;
    // D03: a day that is not drawn yet keeps about its real height (head 40 px + 63 px per row at the default
    // text size, in rem so it grows with larger text), so the list never ends in a long empty band.
    const height = ((40 + dayItems.length * 63) / 17).toFixed(2);
    return html`<section class="bk-day" data-day="${day}" style="contain-intrinsic-size: auto ${height}rem">${txListByDay(dayItems, { showAccount })}</section>`;
  }

  function groupByDay(list) {
    const days = [];
    for (const tx of list) {
      const last = days[days.length - 1];
      if (last && last.day === tx.booking_date) last.items.push(tx);
      else days.push({ day: tx.booking_date, items: [tx] });
    }
    return days;
  }

  function renderResults() {
    results.classList.remove("is-stale");
    if (!items.length) {
      mount(results, noResults());
    } else {
      mount(results, html`${groupByDay(items).map((d) => dayBlock(d.day, d.items))}`);
    }
    renderFoot();
  }

  /** After paging: re-draw the last day if it continues, append the new days. */
  function appendResults(added) {
    if (!added.length) return renderFoot();
    const blocks = [...results.querySelectorAll(":scope > .bk-day")];
    const lastBlock = blocks[blocks.length - 1];
    let rest = added;
    const tmp = document.createElement("div");
    if (lastBlock && lastBlock.dataset.day === added[0].booking_date) {
      const day = lastBlock.dataset.day;
      mount(tmp, dayBlock(day, items.filter((t) => t.booking_date === day)));
      lastBlock.replaceWith(...tmp.childNodes);
      rest = added.filter((t) => t.booking_date !== day);
    }
    if (rest.length) {
      mount(tmp, html`${groupByDay(rest).map((d) => dayBlock(d.day, d.items))}`);
      results.append(...tmp.childNodes);
    }
    renderFoot();
  }

  function renderFoot() {
    const left = total - items.length;
    if (items.length && left > 0) {
      mount(foot, html`<button type="button" class="btn block bk-more" data-bk-more>Weitere laden</button>`);
    } else if (items.length > 5) {
      mount(foot, html`<p class="bk-end">Das waren alle Buchungen.</p>`);
    } else {
      mount(foot, "");
    }
  }

  function noResults() {
    const term = state.q.trim();
    if (!term && state.kind === "pending" && !filterCount(state)) {
      return emptyState({ icon: "clock", title: "Nichts vorgemerkt", text: "Vorgemerkte Zahlungen, z. B. mit Apple Pay, stehen hier, bis die Bank sie bucht.", action: { label: "Alle Buchungen zeigen", action: "bk-reset" } });
    }
    const shown = term.length > 40 ? `${term.slice(0, 39)}…` : term;
    // D22: only a search is set – the button says what it does.
    const onlySearch = Boolean(term) && !state.kind && !filterCount(state);
    return emptyState({
      icon: "search",
      title: term ? `Nichts gefunden für „${shown}“` : "Keine passenden Buchungen",
      text: "Du kannst nach Händler, Verwendungszweck, Notiz oder Betrag suchen, z. B. 15,99.",
      action: { label: onlySearch ? "Suche löschen" : "Filter zurücksetzen", action: "bk-reset" },
    });
  }

  function renderError(error) {
    results.classList.remove("is-stale");
    mount(results, errorCard(error));
    mount(status, "");
    mount(foot, "");
  }

  // ------------------------------------------------------------------ data

  const fetchFirst = (count) => fetchRows(state, count);
  /** Tell the shell how many rows are loaded (for the next visit, W36). */
  const keepCount = () => app.remember?.(route.path, { rows: items.length });

  /** (Re)load the list. keep: as many rows as are shown now (after an edit), so the place stays. */
  async function load({ keep = false } = {}) {
    const mine = ++token;
    loadingMore = false;
    clearTimeout(staleTimer);
    staleTimer = later(() => results.classList.add("is-stale"), 150);
    results.setAttribute("aria-busy", "true");
    try {
      const data = await fetchFirst(keep ? Math.max(PAGE, items.length) : PAGE);
      if (mine !== token || disposed) return false;
      items = data.items;
      total = Number(data.total) || 0;
      sum = Number(data.sum) || 0;
      if (state.merchant && !merchantName) merchantName = items.find((t) => t.merchant_key === state.merchant)?.merchant || "";
      renderControls();
      renderResults();
      renderStatus();
      keepCount();
      return true;
    } catch (error) {
      if (mine !== token || disposed) return false;
      if (error?.cancelled) return false;
      renderError(error);
      return false;
    } finally {
      if (mine === token) {
        clearTimeout(staleTimer);
        results.removeAttribute("aria-busy");
      }
    }
  }

  async function loadMore(button) {
    if (loadingMore || items.length >= total || disposed) return;
    loadingMore = true;
    const mine = token;
    const run = async () => {
      try {
        const data = await api.get(listPath(state, items.length, PAGE));
        if (mine !== token || disposed) return;
        const seen = new Set(items.map((t) => t.id));
        const added = (data.items || []).filter((t) => !seen.has(t.id));
        items = items.concat(added);
        total = Number(data.total) || total;
        sum = Number(data.sum) || 0;
        if (!added.length) total = items.length; // the list shrank meanwhile: stop asking
        appendResults(added);
        renderStatus();
        keepCount();
      } catch (error) {
        if (!error?.cancelled) showError(error);
      }
    };
    try {
      if (button && button.isConnected) await busy(button, run);
      else await run();
    } finally {
      if (mine === token) loadingMore = false;
    }
  }

  /** Apply the state: address bar, controls, list. */
  function update() {
    clearTimeout(searchTimer);
    app.setQuery(urlQuery(state));
    renderControls();
    return load();
  }

  const reloadAfterChange = () => load({ keep: true });

  // ------------------------------------------------------------------ the period presets of the filter sheet

  async function periodInfo() {
    if (periodCache) return periodCache;
    const [cur, prev] = await Promise.all([0, -1].map((offset) => api.get(`/api/analysis/period?offset=${offset}`).catch(() => null)));
    const ok = (p) => p && validISO(p.start) && validISO(p.end);
    periodCache = {
      salary: Boolean(ok(cur) && cur.mode === "salary"),
      cur: ok(cur) ? { start: cur.start, end: cur.end } : calendarMonth(0),
      prev: ok(prev) ? { start: prev.start, end: prev.end } : calendarMonth(-1),
    };
    return periodCache;
  }

  function presets(info) {
    const year = Number(todayISO().slice(0, 4));
    return [
      { value: "all", label: "Alle", start: "", end: "" },
      { value: "cur", label: info.salary ? "Dieser Gehaltsmonat" : "Dieser Monat", ...info.cur },
      { value: "prev", label: info.salary ? "Letzter Gehaltsmonat" : "Letzter Monat", ...info.prev },
      { value: "d90", label: "Letzte 90 Tage", start: shiftDays(-89), end: todayISO() },
      { value: "year", label: "Dieses Jahr", start: `${year}-01-01`, end: `${year}-12-31` },
    ];
  }

  // ------------------------------------------------------------------ filter sheet (§5.5.1)

  async function openFilter() {
    const info = await periodInfo();
    if (disposed) return;
    const id = ++seq;
    const draft = { ...state };
    const list = presets(info);
    let countTimer = null;
    let countToken = 0;
    const presetOf = (d) => {
      const hit = list.find((p) => p.start === d.start && p.end === d.end);
      return hit ? hit.value : "custom";
    };

    const radios = (name, label, options, value) => html`<div class="group bk-radios" role="radiogroup" aria-label="${label}">
      ${options.map((o) => html`<label class="item no-lead bk-opt">
        <input type="radio" class="bk-radio" name="${name}" value="${o.value}" ${o.value === value ? raw("checked") : ""}>
        <span class="body"><span class="title">${o.label}</span>${o.meta ? html`<span class="meta">${o.meta}</span>` : ""}</span>
        ${icon("check", { size: 20, stroke: 2.4, cls: "bk-check" })}
      </label>`)}
    </div>`;

    const accountOptions = () => {
      const options = [{ value: "", label: "Alle Konten" }];
      if (visibleAccounts.some((a) => a.shared)) {
        options.push({ value: "shared", label: "Nur Gemeinschaftskonto" }, { value: "private", label: "Nur private Konten" });
      }
      for (const a of visibleAccounts) options.push({ value: String(a.id), label: a.name });
      if (draft.account && !options.some((o) => o.value === draft.account)) options.push({ value: draft.account, label: accountLabel(draft.account) });
      return options;
    };

    const pickerRows = () => {
      const category = draft.category ? findCategory(draft.category) : null;
      return html`
        <div class="form-row bk-pick">
          <button type="button" class="bk-pick-main" data-bk-pick="category">
            <span class="label">Kategorie</span>
            <span class="form-value">${category ? avatar(category.key, category.icon, { size: 29 }) : ""}<span>${draft.category ? category?.name || "Unbekannte Kategorie" : "Alle"}</span>${CHEVRON}</span>
          </button>
          ${draft.category ? html`<button type="button" class="bk-pick-clear" data-bk-unset="category" aria-label="Kategorie-Filter entfernen">${icon("close-circle", { size: 20 })}</button>` : ""}
        </div>
        <div class="form-row bk-pick">
          <button type="button" class="bk-pick-main" data-bk-pick="tag">
            <span class="label">Stichwort</span>
            <span class="form-value"><span>${draft.tag ? (sameTag(draft.tag, state.tag) ? tagSpelling() : draft.tag) : "Alle"}</span>${CHEVRON}</span>
          </button>
          ${draft.tag ? html`<button type="button" class="bk-pick-clear" data-bk-unset="tag" aria-label="Stichwort-Filter entfernen">${icon("close-circle", { size: 20 })}</button>` : ""}
        </div>`;
    };

    const extraRows = () => {
      const rows = [];
      if (draft.merchant) rows.push(["merchant", "Händler", merchantName || draft.merchant]);
      if (draft.contract) rows.push(["contract", "Vertrag", contractName || "unbekannt"]);
      if (!rows.length) return "";
      return html`<p class="group-head" role="heading" aria-level="3">Außerdem</p>
        <div class="form-group">${rows.map(([key, label, value]) => html`<div class="form-row bk-pick">
          <span class="bk-pick-static"><span class="label">${label}</span><span class="form-value"><span>${value}</span></span></span>
          <button type="button" class="bk-pick-clear" data-bk-unset="${key}" aria-label="${label}-Filter entfernen">${icon("close-circle", { size: 20 })}</button>
        </div>`)}</div>`;
    };

    const body = () => {
      const preset = presetOf(draft);
      const range = preset === "custom" ? { start: draft.start, end: draft.end } : { start: "", end: "" };
      return html`
        <div data-bk-extra>${extraRows()}</div>
        <p class="group-head" role="heading" aria-level="3">Zeitraum</p>
        ${radios(`bk-period-${id}`, "Zeitraum", [
          ...list.map((p) => ({ value: p.value, label: p.label, meta: p.value === "all" ? "" : rangeLabel(p.start, p.end) })),
          { value: "custom", label: "Eigener Zeitraum …" },
        ], preset)}
        <div class="form-group bk-custom" data-bk-custom ${preset === "custom" ? "" : raw("hidden")}>
          <div class="form-row"><label for="bk-from-${id}">Von</label><input type="date" id="bk-from-${id}" name="bk-start" value="${range.start}"></div>
          <div class="form-row"><label for="bk-to-${id}">Bis</label><input type="date" id="bk-to-${id}" name="bk-end" value="${range.end}"></div>
        </div>
        <p class="group-head" role="heading" aria-level="3">Konto</p>
        ${radios(`bk-account-${id}`, "Konto", accountOptions(), draft.account)}
        <p class="group-head" role="heading" aria-level="3">Kategorie und Stichwort</p>
        <div class="form-group" data-bk-pickers>${pickerRows()}</div>
        <p class="group-head" role="heading" aria-level="3">Art</p>
        ${radios(`bk-kind-${id}`, "Art", KINDS.map((value) => ({ value, label: KIND_LABELS[value] })), draft.kind)}`;
    };

    const s = sheet("Filter", html`<div class="bk-filter" data-bk-filter-body></div>`, {
      detent: "large",
      className: "bk-sheet",
      lead: {
        label: "Zurücksetzen",
        action: () => {
          Object.assign(draft, EMPTY_FILTERS);
          paint();
          count();
        },
      },
      foot: html`<button type="button" class="btn primary block" data-bk-apply>${countLabel(total)} anzeigen</button>`,
      onClose: () => {
        clearTimeout(countTimer);
        countToken += 1;
      },
    });
    const root = $("[data-bk-filter-body]", s.element);
    const applyButton = $("[data-bk-apply]", s.element);

    function paint() {
      mount(root, body());
    }

    function setApply(n) {
      applyButton.disabled = n === 0;
      applyButton.textContent = n === 0 ? "Keine passenden Buchungen" : `${countLabel(n)} anzeigen`;
    }

    /** Live count for the foot button (250 ms after the last change). */
    function count() {
      clearTimeout(countTimer);
      const mine = ++countToken;
      countTimer = setTimeout(async () => {
        try {
          const data = await api.get(listPath(draft, 0, 1));
          if (mine === countToken && !disposed) setApply(Number(data?.total) || 0);
        } catch (error) {
          if (mine === countToken && !error?.cancelled) applyButton.textContent = "Buchungen anzeigen";
        }
      }, DEBOUNCE);
    }

    paint();
    setApply(total);

    on(root, "change", "input", (_event, input) => {
      if (input.name === `bk-period-${id}`) {
        const custom = $("[data-bk-custom]", root);
        if (input.value === "custom") {
          if (presetOf(draft) !== "custom" || (!draft.start && !draft.end)) {
            draft.start = draft.start || shiftDays(-30);
            draft.end = draft.end || todayISO();
          }
          custom.hidden = false;
          $(`#bk-from-${id}`, root).value = draft.start;
          $(`#bk-to-${id}`, root).value = draft.end;
        } else {
          const preset = list.find((p) => p.value === input.value) || list[0];
          draft.start = preset.start;
          draft.end = preset.end;
          custom.hidden = true;
        }
      } else if (input.name === "bk-start" || input.name === "bk-end") {
        draft[input.name === "bk-start" ? "start" : "end"] = validISO(input.value) ? input.value : "";
      } else if (input.name === `bk-account-${id}`) {
        draft.account = input.value;
      } else if (input.name === `bk-kind-${id}`) {
        draft.kind = KINDS.includes(input.value) ? input.value : "";
      } else {
        return;
      }
      count();
    });

    on(root, "click", "[data-bk-pick]", async (_event, button) => {
      if (button.dataset.bkPick === "category") {
        const picked = await pickCategory({ title: "Nach Kategorie filtern", current: draft.category ? Number(draft.category) : null });
        if (!picked) return;
        draft.category = String(picked);
      } else {
        const picked = await pickTag({ current: draft.tag, allowAll: true });
        if (picked === undefined) return;
        draft.tag = picked;
      }
      s.markDirty();
      mount($("[data-bk-pickers]", root), pickerRows());
      $(`[data-bk-pick="${button.dataset.bkPick}"]`, root)?.focus({ preventScroll: true });
      count();
    });

    on(root, "click", "[data-bk-unset]", (_event, button) => {
      const key = button.dataset.bkUnset;
      draft[key] = "";
      s.markDirty();
      if (key === "category" || key === "tag") {
        mount($("[data-bk-pickers]", root), pickerRows());
        $(`[data-bk-pick="${key}"]`, root)?.focus({ preventScroll: true });
      } else {
        mount($("[data-bk-extra]", root), extraRows());
      }
      count();
    });

    applyButton.addEventListener("click", () => {
      Object.assign(state, { ...draft, q: state.q });
      if (state.start && state.end && state.start > state.end) [state.start, state.end] = [state.end, state.start];
      s.markClean();
      s.close();
      update();
      if (!view.contains(document.activeElement)) $("[data-bk-filter]", view)?.focus({ preventScroll: true });
    });
    return s.done;
  }

  // ------------------------------------------------------------------ Stichwörter (§7.13)

  /** The Stichwort choice: every tag with its count and sum. Resolves with the tag, "" (all) or undefined. */
  async function pickTag({ current = "", allowAll = false, title = "Stichwort wählen" } = {}) {
    let list;
    try {
      list = await api.get("/api/tags");
    } catch (error) {
      if (!error?.cancelled) showError(error);
      return undefined;
    }
    list = (Array.isArray(list) ? list : []).filter((t) => t && typeof t.tag === "string" && t.tag.trim());
    const wanted = String(current || "").toLocaleLowerCase("de-DE");
    const check = icon("check", { size: 20, stroke: 2.4, cls: "check-glyph" });
    const content = list.length
      ? html`<div class="group pick-list bk-tag-list">
          ${allowAll ? html`<button type="button" class="item pick no-lead" data-tag-all ${wanted ? "" : raw('aria-current="true"')}>
            <span class="body"><span class="title">Alle Stichwörter</span></span>${wanted ? "" : check}</button>` : ""}
          ${list.map((t, i) => {
            const selected = t.tag.toLocaleLowerCase("de-DE") === wanted;
            return html`<button type="button" class="item pick" data-tag-index="${i}" ${selected ? raw('aria-current="true"') : ""}>
              ${iconTile("tag")}
              <span class="body"><span class="title">${t.tag}</span><span class="meta">${countLabel(t.count)}</span></span>
              <span class="end"><span class="amount ${Number(t.sum) > 0 ? "pos" : ""}">${eur(Number(t.sum) || 0, { sign: true })}</span></span>
              ${selected ? check : ""}</button>`;
          })}
        </div>
        <p class="section-foot">Alle Buchungen mit demselben Stichwort bilden eine Sammlung mit Summe. Stichwörter vergibst du in einer Buchung.</p>`
      : emptyState({ icon: "tag", title: "Noch keine Stichwörter", text: "Tippe eine Buchung an und gib ihr unter „Stichwörter“ z. B. „Urlaub“. Dann siehst du hier alle Buchungen dazu mit ihrer Summe." });
    const s = sheet(title, content, { detent: "auto" });
    on(s.element, "click", "[data-tag-index]", (_event, button) => s.close(list[Number(button.dataset.tagIndex)]?.tag ?? undefined));
    on(s.element, "click", "[data-tag-all]", () => s.close(""));
    return s.done;
  }

  // ------------------------------------------------------------------ events (delegated on the view)

  const offs = [];

  offs.push(on(view, "input", ".bk-search input", (_event, input) => {
    clearTimeout(searchTimer);
    searchTimer = later(() => {
      state.q = clip(input.value, 100);
      update();
    }, DEBOUNCE);
  }));
  offs.push(on(view, "keydown", ".bk-search input", (event, input) => {
    if (event.key === "Enter") {
      event.preventDefault();
      state.q = clip(input.value, 100);
      update();
      if (window.matchMedia?.("(pointer: coarse)").matches) input.blur();
    } else if (event.key === "Escape" && input.value) {
      event.preventDefault();
      event.stopPropagation();
      input.value = "";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    }
  }));

  offs.push(on(view, "change", "[data-seg=bk-kind]", (event) => {
    const value = String(event.detail?.value ?? "");
    if (!CHIP_KINDS.has(value) || state.kind === value) return;
    state.kind = value;
    update();
  }));

  let filterOpen = false;
  offs.push(on(view, "click", "[data-bk-filter], [data-chips=bk-active] .chip-main", async () => {
    if (filterOpen) return;
    filterOpen = true;
    try {
      await openFilter();
    } finally {
      filterOpen = false;
    }
  }));

  offs.push(on(view, "click", "[data-chips=bk-active] [data-remove]", (_event, button) => {
    const key = button.dataset.remove;
    if (key === "period") {
      state.start = "";
      state.end = "";
    } else if (key in EMPTY_FILTERS) {
      state[key] = "";
    }
    update();
    ($("[data-chips=bk-active] .chip-main", view) || $("[data-bk-filter]", view))?.focus({ preventScroll: true });
  }));

  offs.push(on(view, "click", "[data-bk-tags]", async () => {
    const picked = await pickTag({ current: state.tag, title: "Stichwörter" });
    if (picked === undefined || disposed || picked === state.tag) return;
    state.tag = picked;
    update();
  }));

  offs.push(on(view, "click", "[data-action=bk-reset]", () => {
    Object.assign(state, EMPTY_FILTERS, { q: "" });
    if (searchInput) {
      searchInput.value = "";
      searchInput.closest(".search-wrap")?.classList.remove("has-value");
    }
    update();
  }));

  offs.push(on(view, "click", "[data-bk-retry]", () => load({ keep: true })));
  offs.push(on(view, "click", "[data-bk-more]", (_event, button) => loadMore(button)));
  offs.push(on(view, "click", "[data-tx]", (_event, row) => {
    const txId = Number(row.dataset.tx);
    if (ID.test(String(txId))) openTransaction(txId, { onChange: reloadAfterChange });
  }));

  offs.push(on(view, "click", "[data-action=bk-add]", () => addBooking({
    accountList,
    findCategory,
    preset: state.account,
    kind: state.kind,
    onSaved: async (newId) => {
      const ok = await load({ keep: true });
      if (!ok || disposed) return;
      const row = $(`[data-tx="${Number(newId)}"]`, results);
      if (row) {
        const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
        row.classList.add("bk-flash");
        row.scrollIntoView({ block: "center", behavior: reduce ? "auto" : "smooth" });
        toast("Buchung gespeichert.");
      } else {
        toast("Gespeichert. Sie passt gerade nicht zu deinen Filtern.");
      }
    },
  })));

  // ------------------------------------------------------------------ go

  renderControls();
  if (listOk) {
    renderResults();
    renderStatus();
    keepCount();
  } else {
    if (restore) restore.skip = true;
    renderError(first?.error);
  }
  app.setQuery(urlQuery(state));

  // Paging: the next 50 load when the person scrolls near the end of the list. Only scrolling by
  // hand loads more (wheel, touch, scroll keys); a jump by code (scroll restore, a new row scrolled
  // into view) does not start a chain of requests. The button stays as the fallback.
  let near = false;
  let scrolledByHand = -Infinity;
  const maybeMore = () => {
    if (!near || disposed || view.classList.contains("is-pending") || performance.now() - scrolledByHand > 3000) return;
    const button = $("[data-bk-more]", foot);
    if (button) loadMore(button);
  };
  const onHandScroll = (event) => {
    if (event.type === "keydown" && !["PageDown", "End", "ArrowDown", " ", "Spacebar"].includes(event.key)) return;
    scrolledByHand = performance.now();
    maybeMore();
  };
  const handEvents = ["wheel", "touchmove", "keydown"];
  handEvents.forEach((type) => window.addEventListener(type, onHandScroll, { passive: true }));
  window.addEventListener("scroll", maybeMore, { passive: true }); // momentum after the finger left the glass
  if ("IntersectionObserver" in window) {
    observer = new IntersectionObserver((entries) => {
      near = entries.some((e) => e.isIntersecting);
      maybeMore();
    }, { rootMargin: "0px 0px 600px 0px" });
    observer.observe(foot);
  }

  // Deep link ?tx=ID: the booking sheet opens once, after the list is on screen.
  if (deepTx) {
    later(() => {
      if (!view.isConnected) return;
      openTransaction(deepTx, { onChange: reloadAfterChange });
    }, 60);
  }

  return () => {
    disposed = true;
    token += 1;
    clearTimeout(searchTimer);
    clearTimeout(staleTimer);
    timers.forEach((t) => clearTimeout(t));
    timers.clear();
    observer?.disconnect();
    handEvents.forEach((type) => window.removeEventListener(type, onHandScroll));
    window.removeEventListener("scroll", maybeMore);
    offs.forEach((off) => off());
  };
}

// ---------------------------------------------------------------------------- new booking (§5.5.3)

function addBooking({ accountList, findCategory, preset, kind, onSaved }) {
  const visible = accountList.filter((a) => !a.hidden);
  if (!visible.length) {
    actionSheet({
      title: "Noch kein Konto",
      message: "Leg zuerst ein Konto an, zum Beispiel „Bargeld“. Dann kannst du hier Buchungen eintragen.",
      actions: [{ label: "Konto anlegen", value: "go", bold: true }],
    }).then((value) => {
      if (value === "go") location.hash = "#/einstellungen/konten";
    });
    return;
  }
  const id = ++seq;
  // SW-02: a hand entry goes to the cash account – never silently to an account the bank (or a CSV import)
  // already reports. Preselected is only the account the list is filtered by, or a Bargeld-Konto made by hand.
  const isCash = (a) => Boolean(a && a.manual && a.type === "cash" && !a.hidden);
  const initial = (ID.test(preset || "") && visible.find((a) => String(a.id) === preset)) || visible.find(isCash) || null;
  const form = { direction: kind === "income" ? "in" : "out", accountId: initial ? initial.id : null, categoryId: null };
  const accountOf = (accountId) => visible.find((a) => a.id === accountId) || null;
  // QA-14: the dates the server accepts, from the Mac's today − 10 years to today + 1 year.
  const today = todayISO();
  const shiftYears = (years) => {
    const [y, m, d] = today.split("-").map(Number);
    return isoDate(new Date(y + years, m - 1, d));
  };

  const categoryValue = () => {
    const category = form.categoryId ? findCategory(form.categoryId) : null;
    return category
      ? html`${avatar(category.key, category.icon, { size: 29 })}<span>${category.name}</span>${CHEVRON}`
      : html`<span>Automatisch</span>${CHEVRON}`;
  };
  const accountValue = () => {
    const account = accountOf(form.accountId);
    return html`<span>${account ? account.name : "Bitte wählen"}</span>${CHEVRON}`;
  };
  const cashRow = () => (visible.some(isCash) ? "" : html`<div class="group bk-cash" data-bk-cash>
      <div class="item">${iconTile("banknote")}<span class="body"><span class="title">Für Bargeld legst du am besten ein Bargeld-Konto an.</span>
        <span class="bk-cash-action"><button type="button" class="btn small" data-bk-cash-new>Bargeld-Konto anlegen</button></span></span></div>
    </div>`);

  // D14: a short title (the line under it says what it is for); D06: a create sheet says „Hinzufügen".
  const s = sheet("Neue Buchung", html`<form class="bk-add" data-bk-add novalidate>
      ${cashRow()}
      <p class="sheet-sub bk-add-lead">Für Bargeld und Ausgaben, die keine Bank meldet. Kassensturz überweist nichts.</p>
      ${segmented({ name: `bk-direction-${id}`, label: "Art der Buchung", value: form.direction, options: [{ value: "out", label: "Ausgabe" }, { value: "in", label: "Einnahme" }] })}
      <div class="bk-amount">${amountInput("amount", null, { label: "Betrag" })}</div>
      <p class="field-error bk-amount-error" id="bk-amount-error-${id}" data-bk-amount-error hidden>${icon("exclamation-circle", { size: 13 })}<span>Bitte einen Betrag eingeben, z. B. 12,50.</span></p>
      <div class="form-group">
        <div class="form-row"><label for="bk-merchant-${id}">Händler</label><input id="bk-merchant-${id}" name="counterparty" maxlength="120" placeholder="z. B. Wochenmarkt" autocomplete="off" enterkeyhint="next"></div>
        <button type="button" class="form-row as-button" data-bk-pick="category"><span class="label">Kategorie</span><span class="form-value" data-bk-category>${categoryValue()}</span></button>
        <button type="button" class="form-row as-button" data-bk-pick="account"><span class="label">Konto</span><span class="form-value" data-bk-account>${accountValue()}</span></button>
        ${dateField({ id: `bk-date-${id}`, name: "date", label: "Datum", value: today, required: true, min: shiftYears(-10), max: shiftYears(1) })}
        <div class="form-row"><label for="bk-note-${id}">Notiz</label><input id="bk-note-${id}" name="note" maxlength="500" placeholder="Optional" autocomplete="off" enterkeyhint="done"></div>
      </div>
      <p class="section-foot bk-bank-note" data-bk-bank-note hidden>Zählt zusätzlich zu den Buchungen deiner Bank.</p>
    </form>`, {
    detent: "large",
    className: "bk-sheet",
    lead: { label: "Abbrechen" },
    trail: { label: "Hinzufügen", strong: true, action: () => save() },
  });

  const element = s.element;
  const root = $("[data-bk-add]", element);
  const amount = $("input[name=amount]", root);
  const date = $("input[name=date]", root);
  const errorLine = $("[data-bk-amount-error]", root);
  const saveButton = $("[data-sheet-trail]", element);
  amount.setAttribute("aria-describedby", `bk-amount-error-${id}`);
  let saving = false;

  const cents = () => {
    const value = parseEuro(amount.value);
    return value && Math.abs(value) <= MAX_CENTS ? Math.abs(value) : null;
  };
  const inRange = () => validISO(date.value) && (!date.min || date.value >= date.min) && (!date.max || date.value <= date.max);
  const valid = () => Boolean(cents() && form.accountId && inRange());
  const refresh = () => {
    submitState(saveButton, { busy: saving, ready: valid() });
    // SW-02: an account the bank already reports – say that this entry counts on top of the bank's bookings.
    const account = accountOf(form.accountId);
    const note = $("[data-bk-bank-note]", root);
    if (note) note.hidden = !account || isCash(account) || account.type === "cash";
  };
  const showAmountError = (show) => {
    errorLine.hidden = !show;
    if (show) amount.setAttribute("aria-invalid", "true");
    else amount.removeAttribute("aria-invalid");
  };

  root.addEventListener("submit", (event) => event.preventDefault());
  root.addEventListener("input", () => {
    if (!errorLine.hidden && cents()) showAmountError(false);
    refresh();
  });
  refresh(); // D06: dimmed from the start until amount, account and date are there
  date.addEventListener("change", refresh);
  amount.addEventListener("blur", () => showAmountError(Boolean(amount.value.trim()) && !cents()));
  root.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || !(event.target instanceof HTMLInputElement)) return;
    event.preventDefault();
    if (valid()) save();
    else if (event.target === amount) showAmountError(!cents());
  });

  $(`[data-seg="bk-direction-${id}"]`, root).addEventListener("change", (event) => {
    form.direction = event.detail.value === "in" ? "in" : "out";
    const category = form.categoryId ? findCategory(form.categoryId) : null;
    if (category && category.kind !== "neutral" && category.kind !== (form.direction === "in" ? "income" : "expense")) {
      form.categoryId = null;
      mount($("[data-bk-category]", root), categoryValue());
    }
    s.markDirty();
  });

  /** „Bargeld-Konto anlegen" (SW-02): the usual manual account (POST /api/accounts, type cash), then chosen here. */
  on(root, "click", "[data-bk-cash-new]", (_event, button) => busy(button, async () => {
    let created;
    try {
      created = await api.post("/api/accounts", { name: "Bargeld", type: "cash" });
    } catch (error) {
      if (!error?.cancelled) showError(error);
      return;
    }
    const newId = Number(created?.id);
    let fresh = null;
    try {
      fresh = (await loadAccounts(true)).find((a) => a.id === newId) || null;
    } catch {
      /* shown with the name it was made with */
    }
    const account = fresh || { id: newId, name: "Bargeld", type: "cash", manual: true, hidden: 0 };
    if (!Number.isSafeInteger(account.id) || account.id <= 0) return;
    if (!visible.some((a) => a.id === account.id)) {
      visible.push(account);
      accountList.push(account);
    }
    form.accountId = account.id;
    mount($("[data-bk-account]", root), accountValue());
    $("[data-bk-cash]", root)?.remove();
    toast("Bargeld-Konto angelegt.");
    refresh();
    $('[data-bk-pick="account"]', root)?.focus({ preventScroll: true });
  }));

  on(root, "click", "[data-bk-pick]", async (_event, button) => {
    if (button.dataset.bkPick === "category") {
      const picked = await pickCategory({ current: form.categoryId, kind: form.direction === "in" ? "income" : "expense" });
      if (!picked) return;
      form.categoryId = picked;
      mount($("[data-bk-category]", root), categoryValue());
    } else {
      const picked = await pickAccount({ title: "Konto wählen", current: form.accountId, filter: (a) => visible.some((v) => v.id === a.id) });
      if (!picked) return;
      form.accountId = picked;
      mount($("[data-bk-account]", root), accountValue());
    }
    s.markDirty();
    refresh();
    button.focus({ preventScroll: true });
  });

  async function save() {
    if (saving) return;
    if (!valid()) {
      // The first field that is not right gets the focus (W12).
      showAmountError(!cents());
      if (!cents()) amount.focus();
      else if (!form.accountId) $('[data-bk-pick="account"]', root)?.focus();
      else if (!inRange()) date.focus();
      return;
    }
    saving = true;
    refresh();
    const note = clip($("input[name=note]", root).value, 500);
    const body = {
      account_id: Number(form.accountId),
      amount: centsToInput(cents()),
      date: date.value,
      direction: form.direction,
      counterparty: clip($("input[name=counterparty]", root).value, 120),
    };
    if (form.categoryId) body.category_id = Number(form.categoryId);
    // The note goes with the booking in the same request (api-contract §3.4): stored together or not at all.
    if (note) body.note = note;
    try {
      await busy(saveButton, async () => {
        const result = await api.post("/api/transactions", body);
        const newId = Number(result?.id);
        invalidateCaches();
        s.markClean();
        s.close();
        onSaved(newId);
      });
    } catch (error) {
      if (!error?.cancelled) showError(error);
    } finally {
      saving = false;
      if (element.isConnected) refresh();
    }
  }
}
