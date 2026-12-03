// App shell: the secure frame around every page, plus navigation and the hash router.
//
// Pages live in pages/<name>.js and export
//   render(view, route, app) -> optional cleanup function
//   css (optional): true -> pages/<module>.css, "start" -> pages/start.css (loaded once)
//   shell (optional): 2 -> the module is written for the new route shape (no legacy rewrites).
// Navigation follows design-spec §2: five tabs, per-tab stacks, back button, Einstellungen as a
// modal page below 1000 px, redirects for old links.
//
// Security (security-model §3.6–§3.12, api-contract §1.4/§1.5), all fail-closed:
// - Start: GET /api/auth/state decides: blocked screen, login, lock screen or the app.
// - Client idle lock: after `idle_lock_minutes` (default 5) without real input, and on returning
//   to the app after that time, the server session is locked (POST /api/auth/lock, best effort, never
//   awaited), the view DOM and all in-memory data are wiped first, then the
//   lock screen shows. The server locks on its own as well (401 {locked}).
// - Privacy cover while the app is in the background (created once, shown by a class, W08).
// - Update check (W05): the build id in <meta name="ks-build"> is compared with the server's start page
//   on start, after unlock and when the app comes back (at most every 5 minutes): new files load at once
//   on the lock and login screens, inside the app a toast offers „Neu laden".
// - Blocked screens for every blocked reason, the network gate (empty 403) and an unreachable Mac.
// - The shared password sheet for step-up and a locked vault (registered with lib/api.js).
// - Only our own service worker (/sw.js, scope /) may exist; stale push subscriptions go away.
// No inline handlers, no inline scripts, nothing from other servers (CSP, §3.8).

import {
  api, ApiError, endEpoch, idleSince, lastContact, latestBuild, lockSession, logout, onApi, OFFLINE_TEXT, setPasswordPrompt, setSessionActive,
} from "./lib/api.js";
import {
  $, busy, closeAllSheets, closeMenus, emptyState, ensureToastHost, fitAmounts, fitMetas, fitSettingRows, focusKey, html, icon, LOGO, mount, normalizeHeadings, noteNavigation,
  pageHeader, refocus, sheet, shellState, showError, toast,
} from "./lib/dom.js";
import { setToday, timeHM } from "./lib/format.js";
import { followJob } from "./lib/jobs.js";
import { showWelcome, welcomeDue } from "./lib/onboarding.js";
import { checkPushSubscription, markPushRemoved } from "./lib/push.js";
import { commandBlock, invalidateCaches } from "./lib/shared.js";

// ---------------------------------------------------------------------------- routes (§2.3, §2.4)

const TABS = [
  { key: "start", label: "Übersicht", icon: "house" },
  { key: "buchungen", label: "Buchungen", icon: "list" },
  { key: "ausgaben", label: "Ausgaben", icon: "chart" },
  { key: "vertraege", label: "Verträge", icon: "doc" },
  { key: "konten", label: "Konten", icon: "wallet" },
];
const TAB_KEYS = TABS.map((t) => t.key);

const parent = (label, href) => ({ label, href });
const UEBERSICHT = parent("Übersicht", "#/start");
const AUSGABEN = parent("Ausgaben", "#/ausgaben");
const VERTRAEGE = parent("Verträge", "#/vertraege");
const KONTEN = parent("Konten", "#/konten");
const EINSTELLUNGEN = parent("Einstellungen", "#/einstellungen");
const LEGACY_SETTINGS = { berechnung: "einstellungen", angaben: "einstellungen", sicherheit: "einstellungen", hilfe: "" };

// Matched in this order; the first match wins. `legacy` gives old page modules the route parts
// they understand until they are rebuilt (modules that export `shell = 2` get the new parts).
const ROUTES = [
  { re: /^start$/, module: "start", tab: "start" },
  { re: /^start\/prognose$/, module: "prognose", tab: "start", parent: UEBERSICHT },
  { re: /^start\/hinweise$/, module: "hinweise", tab: "start", parent: UEBERSICHT },
  { re: /^buchungen$/, module: "buchungen", tab: "buchungen" },
  { re: /^ausgaben$/, module: "analyse", tab: "ausgaben" },
  { re: /^ausgaben\/jahr$/, module: "jahr", tab: "ausgaben", parent: AUSGABEN },
  { re: /^ausgaben\/kategorie\/(\d+)$/, module: "analyse", tab: "ausgaben", params: ["id"], parent: AUSGABEN },
  { re: /^ausgaben\/budgets$/, module: "budgets", tab: "ausgaben", parent: AUSGABEN },
  { re: /^ausgaben\/rueckblick\/(\d{4}-\d{2})$/, module: "rueckblick", tab: "ausgaben", params: ["month"], parent: AUSGABEN },
  { re: /^vertraege$/, module: "vertraege", tab: "vertraege" },
  { re: /^vertraege\/(\d+)$/, module: "vertraege", tab: "vertraege", params: ["id"], parent: VERTRAEGE },
  { re: /^konten$/, module: "vermoegen", tab: "konten" },
  { re: /^konten\/verbindungen$/, module: "verbindungen", tab: "konten", parent: KONTEN },
  { re: /^konten\/verbinden$/, module: "verbindungen", tab: "konten", parent: KONTEN },
  { re: /^konten\/ziel\/neu$/, module: "ziele", tab: "konten", parent: KONTEN },
  { re: /^konten\/ziel\/(\d+)$/, module: "ziele", tab: "konten", params: ["id"], parent: KONTEN },
  { re: /^konten\/(\d+)$/, module: "konto", tab: "konten", params: ["id"], parent: KONTEN },
  { re: /^einstellungen$/, module: "mehr", tab: "einstellungen", modal: true, legacy: () => ["mehr"] },
  {
    re: /^einstellungen\/(konten|kategorien|import|berechnung|angaben|sicherheit|hilfe)$/, module: "mehr", tab: "einstellungen", params: ["section"], parent: EINSTELLUNGEN,
    legacy: (m) => (m[1] in LEGACY_SETTINGS ? ["mehr", LEGACY_SETTINGS[m[1]]].filter(Boolean) : ["mehr", m[1]]),
  },
  { re: /^einstellungen\/mitteilungen$/, module: "mitteilungen", tab: "einstellungen", parent: EINSTELLUNGEN },
  { re: /^einstellungen\/applepay$/, module: "verbindungen", tab: "einstellungen", parent: EINSTELLUNGEN, legacy: () => ["mehr", "applepay"] },
];

const REDIRECTS = [
  [/^$/, () => "start"],
  [/^analyse$/, () => "ausgaben"],
  [/^analyse\/kategorie\/(\d+)$/, (m) => `ausgaben/kategorie/${m[1]}`],
  [/^budgets$/, () => "ausgaben/budgets"],
  [/^vermoegen$/, () => "konten"],
  [/^mehr$/, () => "einstellungen"],
  [/^mehr\/(konten|kategorien|import)$/, (m) => `einstellungen/${m[1]}`],
  [/^mehr\/einstellungen$/, () => "einstellungen/berechnung"],
  [/^mehr\/verbindungen$/, () => "konten/verbindungen"],
  [/^mehr\/applepay$/, () => "einstellungen/applepay"],
  [/^prognose$/, () => "start/prognose"],
  [/^hinweise$/, () => "start/hinweise"],
  [/^rueckblick\/(\d{4}-\d{2})$/, (m) => `ausgaben/rueckblick/${m[1]}`],
];

function parseHash() {
  const hash = location.hash.replace(/^#\/?/, "");
  const cut = hash.indexOf("?");
  const path = (cut >= 0 ? hash.slice(0, cut) : hash).split("/").filter(Boolean).join("/");
  const queryString = cut >= 0 ? hash.slice(cut + 1) : "";
  return { path, queryString };
}

/** Current route: {name, parts, path, query, hash, tab, params, parent, module, modal, legacy}. */
function resolveRoute() {
  let { path, queryString } = parseHash();
  for (const [re, to] of REDIRECTS) {
    const match = path.match(re);
    if (match) {
      history.replaceState(history.state, "", `#/${to(match)}${queryString ? `?${queryString}` : ""}`);
      ({ path, queryString } = parseHash());
      break;
    }
  }
  const parts = path.split("/").filter(Boolean);
  const base = {
    name: parts[0] || "", parts, path, query: Object.fromEntries(new URLSearchParams(queryString)), hash: location.hash,
    full: `${path}${queryString ? `?${queryString}` : ""}`, tab: null, params: {}, parent: null, module: null, modal: false, legacy: null,
  };
  for (const r of ROUTES) {
    const match = path.match(r.re);
    if (!match) continue;
    const params = {};
    (r.params || []).forEach((key, i) => (params[key] = match[i + 1]));
    return { ...base, tab: r.tab, params, parent: r.parent || null, module: r.module, modal: Boolean(r.modal), legacy: r.legacy ? r.legacy(match) : null };
  }
  return base;
}

// ---------------------------------------------------------------------------- app object

/** "boot" | "auth" | "lock" | "blocked" | "shell" – pages render only in "shell". */
let mode = "boot";
const loadedCss = new Set();
/** The page on screen (#view): {view, cleanup, settled, swapped, retired, dead}; see renderRoute(). */
let shown = null;
let navMark = 0;
let current = null;
let renderToken = 0;
let navIdx = 0;
let modalReturn = "#/start";
let restoreScrollNext = false;
let headerObserver = null;
let firstRender = true;
const tabMemory = {};
const scrollMemory = new Map();
/** What a page keeps for its next visit, in memory only (app.remember), e.g. how many rows were loaded. */
const pageMemory = new Map();
let welcomeShown = false;
const reducedMotion = () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
const wide = () => window.matchMedia?.("(min-width: 1000px)").matches;

function normalize(hash) {
  return hash.startsWith("#") ? hash : `#/${String(hash).replace(/^\//, "")}`;
}

export const app = {
  navigate(hash, { replace = false } = {}) {
    const target = normalize(hash);
    if (replace) {
      history.replaceState({ idx: history.state?.idx ?? ++navIdx, from: history.state?.from ?? null }, "", target);
      renderRoute();
    } else if (location.hash === target) {
      renderRoute();
    } else {
      location.hash = target;
    }
  },
  /** Re-render the current page (after data changed), keeping the scroll position. */
  async refresh() {
    if (mode !== "shell") return undefined;
    // The focused control comes back after the re-render (W10): remember it before anything changes.
    const key = focusKey(document.activeElement);
    invalidateCaches();
    await loadState().catch(() => {});
    return renderRoute({ keepScroll: true, refresh: true, focus: key });
  },
  /** Update the query string of the current page without adding history entries. */
  setQuery(query) {
    if (mode !== "shell") return;
    const { path } = parseHash();
    const search = new URLSearchParams();
    for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== "") search.set(k, v);
    const text = search.toString();
    history.replaceState(history.state, "", `#/${path}${text ? `?${text}` : ""}`);
    if (current) {
      current.hash = location.hash;
      current.full = `${path}${text ? `?${text}` : ""}`;
      if (current.tab && TAB_KEYS.includes(current.tab)) tabMemory[current.tab] = `#/${current.full}`;
    }
  },
  /** The back button (§2.5): pop to the parent if it is the previous entry, else replace. */
  back() {
    const target = current?.parent?.href;
    if (!target) return history.back();
    const parentPath = target.replace(/^#\/?/, "").split("?")[0];
    const from = String(history.state?.from || "").split("?")[0];
    if (from === parentPath) history.back();
    else app.navigate(target, { replace: true });
  },
  /** „Fertig" in the Einstellungen modal (§2.6). */
  closeModal() {
    const target = modalReturn || "#/start";
    const view = document.getElementById("view");
    const go = () => {
      const from = String(history.state?.from || "");
      if (current?.path === "einstellungen" && from && `#/${from}` === target) history.back();
      else app.navigate(target);
    };
    if (view && !wide()) {
      view.classList.add("modal-exit");
      document.documentElement.dataset.presentation = "";
      setTimeout(go, reducedMotion() ? 100 : 240);
    } else go();
  },
  /** {demo, test_instance, has_data, intro_seen}, refreshed on every refresh(). */
  state: shellState,
  /**
   * Keep a little state for the page's next visit (in memory only, gone with every wipe): Buchungen
   * keeps how many rows it had loaded, so going back to it restores the same rows and place.
   */
  remember(path, data) {
    if (typeof path === "string" && data && typeof data === "object") pageMemory.set(path, { ...pageMemory.get(path), ...data });
  },
};

// ---------------------------------------------------------------------------- shell markup

function tabIcon(name) {
  return html`${icon(name, { cls: "ti-line" })}${icon(name, { filled: true, cls: "ti-fill" })}`;
}

/** The in-app „Darstellung": "auto" | "light" | "dark" (pages read it, e.g. Einstellungen). */
export function themeValue() {
  const theme = document.documentElement.dataset.theme;
  return theme === "light" || theme === "dark" ? theme : "auto";
}

export const THEME_LABELS = Object.freeze({ auto: "Automatisch", light: "Hell", dark: "Dunkel" });

function shell() {
  const sideLinks = TABS.map((t) => html`<a class="side-link" href="#/${t.key}" data-nav="${t.key}">${tabIcon(t.icon)}<span>${t.label}</span></a>`);
  const tabs = TABS.map((t) => html`<a href="#/${t.key}" data-nav="${t.key}">${tabIcon(t.icon)}<span>${t.label}</span></a>`);
  mount(document.getElementById("app"), html`
    <div class="shell">
      <nav class="sidebar" aria-label="Hauptnavigation">
        <div class="side-brand">${LOGO}<span>Kassensturz</span></div>
        ${sideLinks}
        <div class="side-spacer"></div>
        <a class="side-link" href="#/einstellungen" data-nav="einstellungen">${icon("gear", { cls: "ti-line" })}${icon("gear", { cls: "ti-fill" })}<span>Einstellungen</span></a>
        <div class="side-foot">
          <div class="trust-line side-trust" data-trust></div>
        </div>
      </nav>
      <main class="main" id="main"><div class="page" id="view">${viewSpinner()}</div></main>
      <nav class="tabbar" aria-label="Bereiche"><span class="tab-lens" aria-hidden="true"></span>${tabs}</nav>
    </div>`);
  // The sidebar foot holds only the trust line (D21); „Darstellung" lives in Einstellungen.
  syncThemeColor();
  renderTrust();
  ensureToastHost(); // the live region exists before the first message (W11)
}

/** The one spinner from the start until the first page has drawn (QA-18): the same place as the boot spinner. */
function viewSpinner() {
  return html`<div class="view-loading" data-view-loading><span class="spinner" role="img" aria-label="Wird geladen"></span></div>`;
}

function renderTrust(syncing = false) {
  const box = $("[data-trust]");
  if (!box) return;
  if (shellState.demo) mount(box, html`<span>Beispieldaten · nichts wird abgerufen</span>`);
  else if (syncing) mount(box, html`<span class="spinner" aria-hidden="true"></span><span>Wird aktualisiert …</span>`);
  else if (shellState.has_data) mount(box, html`<button type="button" class="btn plain" data-sync>${icon("refresh", { size: 16 })} Aktualisieren</button>`);
  else box.replaceChildren();
}

async function syncAll() {
  renderTrust(true);
  try {
    const result = await api.post("/api/sync-all");
    await Promise.all((result.jobs || []).map((job) => followJob(job)));
    app.refresh();
  } catch (error) {
    showError(error);
  } finally {
    renderTrust(false);
  }
}

/**
 * Set the „Darstellung" (the only localStorage key: „ks-theme"). Anything but "light"/"dark" means
 * "auto". Updates the theme-color metas and the sidebar control; the one implementation for every page.
 */
export function setTheme(value) {
  const root = document.documentElement;
  try {
    if (value === "light" || value === "dark") {
      root.dataset.theme = value;
      localStorage.setItem("ks-theme", value);
    } else {
      delete root.dataset.theme;
      localStorage.removeItem("ks-theme");
    }
  } catch {
    /* storage unavailable: the choice holds until reload */
  }
  syncThemeColor();
}

/** theme-color metas follow the in-app choice (§3.1). */
function syncThemeColor() {
  const theme = document.documentElement.dataset.theme;
  document.querySelectorAll('meta[name="theme-color"]').forEach((meta) => {
    const dark = (meta.getAttribute("media") || "").includes("dark");
    const value = theme === "dark" ? "#000000" : theme === "light" ? "#f2f2f7" : dark ? "#000000" : "#f2f2f7";
    meta.setAttribute("content", value);
  });
  const value = $("[data-side-theme-value]");
  if (value) value.textContent = THEME_LABELS[themeValue()];
}

function markNav(route) {
  const active = route.tab;
  document.querySelectorAll("[data-nav]").forEach((a) => {
    if (a.dataset.nav === active) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  });
  const bar = $(".tabbar");
  if (bar) {
    const index = TAB_KEYS.indexOf(active);
    bar.classList.toggle("no-active", index < 0);
    if (index >= 0) bar.style.setProperty("--i", index);
  }
}

// ---------------------------------------------------------------------------- rendering

function depth(route) {
  return route ? route.parts.length : 0;
}

function direction(prev, route) {
  if (!prev || prev.path === route.path) return null;
  if (prev.tab !== route.tab) return "tab";
  return depth(route) > depth(prev) ? "push" : depth(route) < depth(prev) ? "pop" : "tab";
}

function pageRoute(route, module) {
  const legacy = module && module.shell !== 2 && route.legacy;
  const parts = legacy ? route.legacy : route.parts;
  return {
    name: parts[0] || "", parts, path: parts.join("/"), query: route.query, hash: route.hash,
    tab: route.tab, params: route.params, parent: route.parent, restore: route.restore || null,
  };
}

function loadCss(module, name) {
  const file = typeof module.css === "string" ? module.css.replace(/[^a-z0-9-]/gi, "") : module.css ? name : null;
  if (!file || loadedCss.has(file)) return;
  const link = document.createElement("link");
  link.rel = "stylesheet";
  link.href = `pages/${file}.css`;
  document.head.append(link);
  loadedCss.add(file);
}

// Page lifetime. Every render gets a record; its cleanup runs exactly once, when its view leaves:
// when the next page is swapped in, when it is dropped before it was shown (a newer navigation won),
// or on a wipe. It never runs while the view is still on screen, also not with view transitions
// (whose swap runs later), overlapping navigations or skipped transitions.

/** Run the page's cleanup once (only after render resolved; else settle() runs it). */
function runPageCleanup(record) {
  const fn = record.cleanup;
  record.cleanup = null;
  if (typeof fn !== "function") return;
  try {
    fn();
  } catch (error) {
    console.error(error);
  }
}

/** The record's view has left (or will never show): its cleanup runs now, or as soon as render resolves. */
function retire(record) {
  if (!record || record.retired) return;
  record.retired = true;
  if (record.settled) runPageCleanup(record);
}

/** render() resolved with `result`; a record that already left runs its cleanup at once. */
function settle(record, result) {
  if (record.settled) return;
  record.settled = true;
  record.cleanup = typeof result === "function" ? result : null;
  if (record.retired) runPageCleanup(record);
}

/** Drop a record that will never be shown. */
function discard(record) {
  record.dead = true;
  record.view.remove();
  retire(record);
}

function notFound(view, { missing = false } = {}) {
  mount(view, emptyState({
    icon: "search",
    title: "Seite nicht gefunden",
    text: missing ? "Diese Seite gibt es in dieser Version noch nicht." : "Diese Adresse gibt es in Kassensturz nicht.",
    action: { label: "Zur Übersicht", href: "#/start" },
  }));
}

// Titles for the shell's own notices (offline, a page that did not load), so the view still has a heading.
const NOTICE_TITLES = {
  start: "Übersicht", prognose: "Prognose", hinweise: "Hinweise", buchungen: "Buchungen", analyse: "Ausgaben", budgets: "Budgets",
  rueckblick: "Rückblick", jahr: "Rein und raus", vertraege: "Verträge", vermoegen: "Konten", verbindungen: "Bankverbindungen", ziele: "Sparziel", konto: "Konto",
  mehr: "Einstellungen", mitteilungen: "Mitteilungen",
};

/** The shell's notice in place of a page: header (with ‹ back on detail pages), a callout and one button. */
function shellNotice(view, route, { title, text, button, attr, alert = false }) {
  const back = route.parent ? { label: route.parent.label, href: route.parent.href } : null;
  const heading = route.module === "vertraege" && route.params.id ? "Vertrag" : route.module === "analyse" && route.params.id ? "Kategorie" : NOTICE_TITLES[route.module] || "Kassensturz";
  mount(view, html`${pageHeader({ title: heading, back, modal: Boolean(route.modal) })}
    <div class="card mt-3 shell-notice" ${alert ? html`role="alert"` : ""}><div class="callout ${alert ? "alert" : ""}">${icon("exclamation-circle")}<div><div class="title">${title}</div>
    <div class="text">${text}</div></div></div><div class="mt-2"><button type="button" class="btn" ${attr}>${icon("refresh")} ${button}</button></div></div>`);
}

/** The Mac does not answer (a page module could not be loaded and /api/auth/state did not answer either). */
function offlineView(view, route) {
  const [first, ...rest] = OFFLINE_TEXT.split(/(?<=\.)\s+/);
  shellNotice(view, route, { title: first, text: rest.join(" "), button: "Erneut versuchen", attr: html`data-shell-retry` });
}

/** The page's code did not load although the Mac answers (an old file in a cache, a broken download). */
function loadFailedView(view, route) {
  shellNotice(view, route, {
    title: "Diese Seite ließ sich nicht laden.", text: "Lade Kassensturz neu. Hilft das nicht, starte Kassensturz am Mac neu.",
    button: "Neu laden", attr: html`data-shell-reload`,
  });
}

const SLOW_IMPORT_MS = 2500;
const IMPORT_LIMIT_MS = 20000;

/** Does the Mac answer at all (GET /api/auth/state, passive, 5 s)? */
async function macAnswers() {
  try {
    await api.get("/api/auth/state", { passive: true, timeout: 5000 });
    return true;
  } catch (error) {
    return !(error instanceof ApiError && error.offline);
  }
}

/**
 * Import a page module. A Mac that does not answer never answers the import either: after 2,5 s the shell
 * asks /api/auth/state, and when that fails too it stops waiting (an error with `ksOffline`), so the offline
 * notice shows within about ten seconds. A module that is still loading while the Mac answers gets 20 s.
 */
async function importPage(name) {
  const loading = import(`./pages/${name}.js`);
  loading.catch(() => {}); // when the shell stops waiting, a late failure is no unhandled rejection
  let timer = null;
  const slow = new Promise((resolve) => {
    timer = setTimeout(() => resolve(importPage.SLOW), SLOW_IMPORT_MS);
  });
  const first = await Promise.race([loading, slow]);
  clearTimeout(timer);
  if (first !== importPage.SLOW) return first;
  if (!(await macAnswers())) throw Object.assign(new Error("Mac nicht erreichbar"), { ksOffline: true });
  let limit = null;
  const timeout = new Promise((_, reject) => {
    limit = setTimeout(() => reject(new Error("Die Seite lädt zu lange.")), IMPORT_LIMIT_MS - SLOW_IMPORT_MS);
  });
  try {
    return await Promise.race([loading, timeout]);
  } finally {
    clearTimeout(limit);
  }
}
importPage.SLOW = Symbol("slow");

/**
 * A page module failed to import: offline → the offline notice; a new version on the Mac → reload
 * (two versions must not mix); else „Diese Seite ließ sich nicht laden." (never „Seite nicht gefunden").
 */
async function importFailed(view, route) {
  if (!(await macAnswers())) return offlineView(view, route);
  if (await checkForUpdate({ force: true, reloadInShell: true })) return undefined;
  return loadFailedView(view, route);
}

/**
 * A page that failed while drawing (QA-03): its own header with the route's title and ‹ back or „Fertig", so there
 * is always a way out (also in the home-screen app without a browser back button), and „Erneut versuchen".
 */
function errorView(view, route, error) {
  // Only our own German texts reach the screen; a program error says so in German.
  const text = error instanceof ApiError ? error.message : "In der Anzeige ist ein Fehler aufgetreten. Versuch es noch einmal; hilft das nicht, starte Kassensturz am Mac neu.";
  shellNotice(view, route, { title: "Diese Seite konnte nicht geladen werden", text, button: "Erneut versuchen", attr: html`data-shell-retry`, alert: true });
}

/**
 * The ‹ back bar of a detail page gets the bar material as soon as anything scrolls under it (iOS,
 * W09): `.is-scrolled` while scrollY > 0. One passive listener for the whole app.
 */
function markScrolled() {
  const navbar = document.querySelector("#view [data-navbar]");
  navbar?.classList.toggle("is-scrolled", window.scrollY > 0);
}

let roomObserver = null;

/** Compact nav bar: stuck once the title sentinel scrolls under it (§4.4). */
function wireHeader(view) {
  headerObserver?.disconnect();
  headerObserver = null;
  const navbar = view.querySelector("[data-navbar]");
  view.classList.toggle("detail", Boolean(navbar?.classList.contains("detail")));
  if (view.id === "view") {
    markScrolled();
    roomObserver?.disconnect();
    roomObserver = null;
    view.style.removeProperty("--title-room");
  }
  const sentinel = view.querySelector(".title-sentinel");
  if (!navbar || !sentinel || !("IntersectionObserver" in window)) return;
  const height = Math.round(navbar.getBoundingClientRect().height) || 44;
  headerObserver = new IntersectionObserver(
    ([entry]) => navbar.classList.toggle("is-stuck", !entry.isIntersecting && entry.boundingClientRect.top < height),
    { rootMargin: `-${height}px 0px 0px 0px`, threshold: [0, 1] },
  );
  headerObserver.observe(sentinel);
  if (view.id !== "view") return;
  // PH-13: a short page scrolls its large title away like a long one – it gets just enough room at its end
  // (#view::after) for the sentinel to pass under the bar; a page that does not scroll at all gets none.
  const room = () => {
    if (!sentinel.isConnected) return;
    const before = window.scrollY;
    view.style.removeProperty("--title-room");
    const max = document.documentElement.scrollHeight - window.innerHeight;
    const need = Math.ceil(sentinel.getBoundingClientRect().top + window.scrollY - height) + 1;
    if (max > 0 && max < need) view.style.setProperty("--title-room", `${need - max}px`);
    if (window.scrollY !== before) window.scrollTo(window.scrollX, before);
  };
  room();
  if ("ResizeObserver" in window) {
    roomObserver = new ResizeObserver(room);
    roomObserver.observe(view);
  }
}

/** Legacy pages (no pageHeader yet) still get the gear, or „Fertig" in the settings modal. */
function legacyShim(view, route, module) {
  if (module?.shell === 2 || view.querySelector(".titlebar")) return;
  view.classList.add("wide");  // old layouts were built for 1120 px
  const head = view.querySelector(".page-head");
  if (!head || route.parent) return;
  let markup;
  if (route.modal) markup = html`<button type="button" class="done-btn" data-close-modal>Fertig</button>`;
  else if (TAB_KEYS.includes(route.tab)) markup = html`<a class="nav-btn gear ${shellState.attention ? "has-dot" : ""}" href="#/einstellungen" data-gear aria-label="Einstellungen">${icon("gear")}<span class="dot" aria-hidden="true"></span></a>`;
  else return;
  const box = document.createElement("div");
  mount(box, markup);
  const actions = head.querySelector(":scope > .actions");
  if (actions && !route.modal) {
    actions.append(...box.childNodes);
    return;
  }
  box.className = "title-actions";
  head.append(box);
}

/** Title of the tab and the browser history: „Verträge – Kassensturz" (W10). */
function syncTitle(view) {
  const h1 = view.querySelector("h1");
  const text = (h1?.textContent || "").replace(/\s+/g, " ").trim();
  document.title = text ? `${text} – Kassensturz` : "Kassensturz";
}

/**
 * After a real navigation the focus goes to the new page (W10): its title (tabindex=-1), or ‹ back on a
 * detail page, unless the control that started it is still there (tab bar, sidebar keep the focus).
 */
function focusNewPage(view, opener) {
  if (opener && opener !== document.body && opener.isConnected && !opener.closest?.(".page")) return;
  const active = document.activeElement;
  if (active && active !== document.body && active.isConnected && !active.closest?.(".page.is-pending")) {
    // Something took the focus in the meantime (a sheet the page opened, a field): leave it.
    if (!view.contains(active) || active.matches("input, textarea, select")) return;
  }
  const target = view.querySelector(".navbar.detail .back-btn") || view.querySelector("h1");
  if (!target) return;
  if (target.tagName === "H1" && !target.hasAttribute("tabindex")) target.setAttribute("tabindex", "-1");
  target.focus({ preventScroll: true });
}

async function renderRoute({ keepScroll = false, refresh = false, focus = null } = {}) {
  if (mode !== "shell") return;
  const host = document.getElementById("main");
  const old = document.getElementById("view");
  if (!host || !old) return;
  const prev = current;
  const opener = document.activeElement;
  const focusAgain = refresh ? focus || focusKey(opener) : null;
  // The first page after start, login or unlock is no navigation of the person: the focus stays where the
  // browser put it (a deep link from a Mitteilung must not open with a focus ring on ‹ back).
  const initial = firstRender;
  const route = resolveRoute();
  const token = ++renderToken;
  const pathChanged = !prev || route.path !== prev.path;
  const dir = refresh ? null : direction(prev, route);
  if (pathChanged) {
    closeAllSheets(); // keeps a sheet that must be answered (the welcome sheet)
    closeMenus();
    if (!refresh) noteNavigation();
    if (prev && !prev.parent) scrollMemory.set(prev.path, window.scrollY);
  }
  const enteringModal = route.modal || route.tab === "einstellungen";
  const fromOutside = enteringModal && prev && prev.tab !== "einstellungen";
  if (fromOutside) modalReturn = prev.hash || "#/start";
  document.documentElement.dataset.presentation = route.tab === "einstellungen" ? "modal" : "";
  if (route.tab && TAB_KEYS.includes(route.tab)) tabMemory[route.tab] = `#/${route.full}`;
  current = route;
  markNav(route);

  const scrollY = window.scrollY;
  // A tab tap back to a root page, or a pop (‹ back, browser back) to a page whose place was kept:
  // the place comes back once the page has drawn its content, not at swap time (it would clamp).
  // The page sees `route.restore` ({y, rows, skip}) and may set `skip` when it cannot draw the same
  // content again (Buchungen: the rows it had loaded).
  const restoreInfo = !keepScroll && !refresh && !route.parent && (restoreScrollNext || dir === "pop") && scrollMemory.has(route.path)
    ? { y: scrollMemory.get(route.path) || 0, rows: Number(pageMemory.get(route.path)?.rows) || 0, skip: false, done: false }
    : null;
  restoreScrollNext = false;
  route.restore = restoreInfo;
  const view = document.createElement("div");
  view.className = "page is-pending";
  old.after(view);
  const record = { view, cleanup: null, settled: false, swapped: false, retired: false, dead: false };
  let announced = false;
  const placeScroll = () => {
    if (!record.swapped || !record.settled || token !== renderToken) return;
    if (!announced) {
      // Title and focus once the page is both on screen and drawn (W10).
      announced = true;
      syncTitle(view);
      fitMetas(view);
      fitSettingRows(view);
      fitAmounts(view);
      normalizeHeadings(view);
      if (refresh) refocus(view, focusAgain);
      else if (!initial) focusNewPage(view, opener);
      markScrolled();
    }
    if (!restoreInfo || restoreInfo.done) return;
    restoreInfo.done = true;
    if (!restoreInfo.skip) window.scrollTo(0, restoreInfo.y);
  };

  let revealed = false;
  /** Put the new view on screen; the previous page's cleanup runs once its view is gone. */
  const swap = () => {
    if (record.swapped || record.dead) return;
    // A newer navigation (or a wipe) won while this swap waited for its view transition.
    if (token !== renderToken || !view.isConnected) {
      discard(record);
      return;
    }
    record.swapped = true;
    const previous = shown;
    shown = record;
    document.querySelectorAll("#main > .page:not(.is-pending)").forEach((el) => el !== view && el.remove());
    view.classList.remove("is-pending");
    view.id = "view";
    if (previous !== record) retire(previous);
    if (fromOutside && !wide()) view.classList.add("modal-enter");
    window.scrollTo(0, keepScroll ? scrollY : 0);
    placeScroll();
  };
  const reveal = () => {
    if (revealed || token !== renderToken) return;
    revealed = true;
    const animate = dir && !refresh && !fromOutside && !firstRender && typeof document.startViewTransition === "function" && !reducedMotion();
    if (!animate) {
      swap();
      return;
    }
    const mark = ++navMark;
    const root = document.documentElement;
    root.dataset.nav = dir;
    let transition = null;
    try {
      transition = document.startViewTransition(swap);
    } catch {
      transition = null;
    }
    if (!transition) {
      swap();
      if (navMark === mark) delete root.dataset.nav;
      return;
    }
    // The browser calls swap() even for a skipped transition; call it again (a no-op) in case it did not.
    Promise.resolve(transition.ready).catch(() => {});
    Promise.resolve(transition.updateCallbackDone).catch(() => {}).then(() => swap());
    Promise.resolve(transition.finished).catch(() => {}).then(() => {
      if (navMark === mark) delete root.dataset.nav;
    });
  };
  const staleTimer = refresh ? setTimeout(() => old.classList.add("is-stale"), 150) : null;
  // After 300 ms the new view goes on screen even if the page is still loading; an empty view shows a
  // spinner instead of nothing (W05), which the page's own content replaces.
  const revealTimer = refresh ? null : setTimeout(() => {
    if (token !== renderToken) return;
    if (!record.settled && !view.firstElementChild) {
      mount(view, html`<div class="view-loading" data-view-loading><span class="spinner" role="img" aria-label="Wird geladen"></span></div>`);
    }
    reveal();
  }, 300);
  const finish = () => {
    clearTimeout(staleTimer);
    clearTimeout(revealTimer);
    view.querySelector(":scope > [data-view-loading]")?.remove();
  };
  /** A newer navigation won: this page leaves now (or when its successor is swapped in, if on screen). */
  const superseded = (result) => {
    finish();
    settle(record, result);
    if (!record.swapped) discard(record);
  };

  if (!route.module) {
    finish();
    notFound(view);
    settle(record, null);
    reveal();
    placeScroll();
    firstRender = false;
    return;
  }
  let module;
  try {
    module = await importPage(route.module);
  } catch (error) {
    if (token !== renderToken) return superseded(null);
    console.warn(error);
    if (error?.ksOffline) offlineView(view, route);
    else await importFailed(view, route);
    if (token !== renderToken) return superseded(null);
    finish();
    settle(record, null);
    wireHeader(view);
    reveal();
    placeScroll();
    firstRender = false;
    return;
  }
  if (token !== renderToken) return superseded(null);
  loadCss(module, route.module);
  let result = null;
  try {
    result = await module.render(view, pageRoute(route, module), app);
  } catch (error) {
    if (token !== renderToken) return superseded(null);
    console.error(error);
    errorView(view, route, error);
  }
  if (token !== renderToken) return superseded(result);
  finish();
  settle(record, result);
  legacyShim(view, route, module);
  wireHeader(view);
  reveal();
  placeScroll(); // the view was put on screen by the 300 ms timer before its content was there
  firstRender = false;
  // A page that finished rendering after the swap may need the header wired again.
  requestAnimationFrame(() => token === renderToken && wireHeader(view));
}

// ---------------------------------------------------------------------------- global behaviour

function onShellClick(event) {
  if (event.defaultPrevented || event.button > 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const target = event.target instanceof Element ? event.target : null;
  if (!target) return;
  if (target.closest("[data-shell-reload]")) {
    location.reload();
    return;
  }
  if (mode !== "shell") return;
  const retry = target.closest("[data-shell-retry]");
  if (retry) {
    busy(retry, () => app.refresh());
    return;
  }
  const nav = target.closest("[data-nav]");
  if (nav) {
    event.preventDefault();
    const tab = nav.dataset.nav;
    if (current && current.tab === tab) {
      if (current.parent) app.navigate(`#/${tab}`);
      else window.scrollTo({ top: 0, behavior: reducedMotion() ? "auto" : "smooth" });
    } else {
      restoreScrollNext = true;
      app.navigate(tab === "einstellungen" ? "#/einstellungen" : tabMemory[tab] || `#/${tab}`);
    }
    return;
  }
  if (target.closest("[data-back]")) {
    event.preventDefault();
    app.back();
    return;
  }
  if (target.closest("[data-close-modal]")) {
    event.preventDefault();
    app.closeModal();
    return;
  }
  const sync = target.closest("[data-sync]");
  if (sync) busy(sync, syncAll);
}

function onHashChange() {
  if (mode !== "shell") return; // the lock and login screens keep the address for later
  // A new history entry has no state yet: remember where it came from (for the back button).
  if (!history.state || typeof history.state.idx !== "number") {
    history.replaceState({ idx: ++navIdx, from: current?.full ?? null }, "", location.href);
  } else {
    navIdx = Math.max(navIdx, history.state.idx);
  }
  renderRoute();
}

const TYPING = "input:not([type=checkbox]):not([type=radio]):not([type=button]):not([type=submit]):not([type=range]), textarea, select, [contenteditable]:not([contenteditable=false])";

/**
 * The on-screen keyboard (W07): open only while a field has the focus, the page is not pinch-zoomed
 * (scale < 1.05) and the visual viewport lost more than a quarter of the height. Publishes --kb (the
 * keyboard's height) on <html>, so open sheets keep their foot button above it.
 */
function watchKeyboard() {
  const vv = window.visualViewport;
  if (!vv) return;
  const root = document.documentElement;
  const update = () => {
    const active = document.activeElement;
    const typing = Boolean(active && active !== document.body && active.matches?.(TYPING));
    const open = typing && vv.scale < 1.05 && vv.height < window.innerHeight * 0.75;
    if (open) {
      root.dataset.keyboard = "open";
      root.style.setProperty("--kb", `${Math.max(0, Math.round(window.innerHeight - vv.height - vv.offsetTop))}px`);
    } else {
      delete root.dataset.keyboard;
      root.style.removeProperty("--kb");
    }
  };
  vv.addEventListener("resize", update);
  vv.addEventListener("scroll", update);
  document.addEventListener("focusin", update);
  document.addEventListener("focusout", () => setTimeout(update, 0));
}

/** {demo, test_instance, has_data, intro_seen, demo_allowed, today} from GET /api/onboarding (never from /api/auth/state). */
async function loadState() {
  const state = await api.get("/api/onboarding", { passive: true });
  if (state && typeof state === "object") {
    shellState.intro_seen = state.intro_seen !== false;
    shellState.demo = Boolean(state.demo);
    shellState.has_data = Boolean(state.has_data);
    if (typeof state.test_instance === "boolean") shellState.test_instance = state.test_instance;
    // OWN-01: may this installation offer the sample data (false on the owner's Mac)? null = an older server.
    shellState.demo_allowed = typeof state.demo_allowed === "boolean" ? state.demo_allowed : null;
    // QA-19: the Mac's day, so „Heute" on every screen is the same day as the Mac's numbers.
    shellState.today = typeof state.today === "string" ? state.today : "";
    setToday(shellState.today);
  }
  renderTrust();
  return state;
}

async function maybeWelcome() {
  if (mode !== "shell" || !welcomeDue()) return;
  // Shown again (it was swept away by an idle lock before it was answered): the demo choice only
  // marks it seen and keeps the page the person is on.
  const again = welcomeShown;
  welcomeShown = true;
  const choice = await showWelcome();
  if (mode !== "shell") return;
  if (choice === "connect") app.navigate("#/konten/verbinden");
  else if (choice === "demo") {
    if (again || current?.path === "start") app.refresh();
    else app.navigate("#/start");
  }
}

// ---------------------------------------------------------------------------- notices that heal themselves (QA-18)

// An in-page „Keine Verbindung …" notice (or the shell's own offline notice) tries again by itself: when the
// device is back online, when the app comes back to the front, and every 30 s while it shows – like the
// full-screen „Mac nicht erreichbar". It taps the page's own „Erneut versuchen" (a script click is no activity
// of the owner, so it never keeps the session awake), and never while a sheet is open.
const NOTICE_RETRY_MS = 30000;
// Every page's load error is errorCard() from lib/dom.js (FR4-10): one [data-retry] everywhere.
const RETRY_BUTTONS = "[data-retry], [data-shell-retry]";

function retryOfflineNotice() {
  if (mode !== "shell" || document.visibilityState === "hidden") return;
  if (document.documentElement.classList.contains("has-sheet")) return;
  const view = document.getElementById("view");
  if (!view || view.classList.contains("is-pending")) return;
  const offline = (view.textContent || "").includes(OFFLINE_TEXT) || Boolean(view.querySelector("[data-shell-retry]"));
  if (!offline) return;
  const button = [...view.querySelectorAll(RETRY_BUTTONS)]
    .find((b) => b.getAttribute("aria-busy") !== "true" && !b.disabled && b.getClientRects().length > 0);
  button?.click();
}

// ---------------------------------------------------------------------------- wiping

let retryTimer = null;

/** Empty the screen and forget everything in memory (runs on every "wipe" from lib/api.js). */
function wipeDom() {
  clearTimeout(retryTimer);
  retryTimer = null;
  renderToken += 1;
  const leaving = shown;
  shown = null;
  headerObserver?.disconnect();
  headerObserver = null;
  try {
    // Every sheet, also the welcome; silently: a focused field that goes away must not save anything.
    closeAllSheets({ all: true, silent: true });
    closeMenus();
  } catch {
    /* the elements go below anyway */
  }
  document.querySelectorAll(".overlay, .action-overlay, .popover, .toast-host, .tooltip").forEach((el) => el.remove());
  const root = document.documentElement;
  root.classList.remove("has-sheet");
  root.dataset.presentation = "";
  delete root.dataset.nav;
  document.getElementById("app")?.replaceChildren();
  // Nothing readable survives the wipe (security-model §3.7, RT3-03): no page title in the tab or the app switcher.
  document.title = "Kassensturz";
  retire(leaving); // the page's own cleanup (timers, observers, window listeners), once its view is gone
  current = null;
  firstRender = true;
  modalReturn = "#/start";
  restoreScrollNext = false;
  for (const key of Object.keys(tabMemory)) delete tabMemory[key];
  scrollMemory.clear();
  pageMemory.clear();
  invalidateCaches();
  shellState.attention = 0;
  window.scrollTo(0, 0);
  ensureToastHost();
}

// ---------------------------------------------------------------------------- idle lock (§3.7)

const IDLE_CHECK_MS = 5000;
let idleMinutes = 5;

function setIdleMinutes(value) {
  const n = Number(value);
  idleMinutes = Number.isInteger(n) && n >= 1 && n <= 15 ? n : 5;
}

function idleExpired() {
  return Date.now() - idleSince() >= idleMinutes * 60000;
}

/** Wipe first, then the lock screen (the order matters: nothing readable survives). */
function lockNow(message = "") {
  endEpoch();
  showLock(message);
}

function checkIdle() {
  if (mode !== "shell" || !idleExpired()) return;
  // The client's own idle timer: lock the server session at the same moment (api-contract §1.5 step 3).
  // lockSession() only starts a request and returns at once; the wipe below never waits for it.
  lockSession();
  lockNow();
}

// ---------------------------------------------------------------------------- privacy cover (§3.12, V11)

// The cover exists from the start (hidden) and is shown by a class on <html>: nothing has to be built
// in the moment the system takes the app-switcher picture (W08). Shown on hidden, pagehide and blur;
// hidden again on focus or visible, after the idle check (which wipes first). Never wipes on blur.

function createCover() {
  if (document.querySelector("body > .privacy-cover")) return;
  const cover = document.createElement("div");
  cover.className = "privacy-cover";
  cover.setAttribute("aria-hidden", "true");
  mount(cover, LOGO);
  document.body.append(cover);
}

function showCover() {
  document.documentElement.classList.add("is-covered");
}

function hideCover() {
  document.documentElement.classList.remove("is-covered");
}

function onVisible() {
  checkIdle(); // wipes before the cover goes away
  hideCover();
  checkForUpdate();
  retryOfflineNotice();
}

function onFocus() {
  if (document.visibilityState === "hidden") return;
  checkIdle();
  hideCover();
}

// ---------------------------------------------------------------------------- update check (W05)

const BUILD = document.querySelector('meta[name="ks-build"]')?.getAttribute("content") || "";
const UPDATE_EVERY_MS = 5 * 60000;
// The build this page was reloaded for (kept in history.state across the reload): a start page that
// still came from a cache must not reload again and again.
const reloadedFor = typeof history.state?.ksReloadedFor === "string" ? history.state.ksReloadedFor : "";
let lastUpdateCheck = 0;
let updateOffered = false;

function reloadForBuild(latest) {
  if (latest === reloadedFor) return false;
  try {
    history.replaceState({ ...(history.state || {}), ksReloadedFor: latest }, "", location.href);
  } catch {
    /* the reload happens all the same */
  }
  location.reload();
  return true;
}

/**
 * Is a newer version on the Mac? Returns true when it reloaded (or offered to). On the lock and login
 * screens (and right after the idle wipe) it reloads at once; inside the app it shows a toast with
 * „Neu laden", or reloads when `reloadInShell` (a page module could not be loaded).
 */
async function checkForUpdate({ force = false, reloadInShell = false } = {}) {
  if (!BUILD || BUILD === "__KS_BUILD__") return false; // a copy without build ids (development)
  const now = Date.now();
  if (!force && now - lastUpdateCheck < UPDATE_EVERY_MS) return false;
  lastUpdateCheck = now;
  const latest = await latestBuild();
  if (!latest || latest === BUILD || latest === "__KS_BUILD__") return false;
  if (mode !== "shell" || reloadInShell) return reloadForBuild(latest);
  if (!updateOffered) {
    updateOffered = true;
    toast("Kassensturz wurde aktualisiert", { action: { label: "Neu laden", onClick: () => location.reload() }, timeout: 20000 });
  }
  return true;
}

// ---------------------------------------------------------------------------- screens

// The test copy's login notice (W25): one sentence for both timers; which password to type depends on
// whether the server shows the public demo password or the owner chose one (KASSENSTURZ_INITIAL_PASSWORD).
const TEST_NOTE = "Mit Beispieldaten zum Ausprobieren. Bankverbindungen sind hier aus. Nach 5 Minuten ohne Eingabe sperrt sie sich, nach 15 Minuten ohne Nutzung wird alles zurückgesetzt.";
const TEST_OWN_PASSWORD = "Das Passwort für diese Testversion hast du beim Einrichten festgelegt. Nimm hier nie dein echtes Kassensturz-Passwort.";
const TEST_DEMO_PASSWORD = "Nimm hier nie dein echtes Kassensturz-Passwort.";
const WRONG_PASSWORD = "Das Passwort stimmt nicht.";

function friendlyError(error) {
  if (error instanceof ApiError) return error.message === "Falsches Passwort." ? WRONG_PASSWORD : error.message;
  return "Das hat nicht geklappt. Bitte versuch es noch einmal.";
}

const usernameField = () => html`<input class="sr-only" type="text" name="username" autocomplete="username" value="kassensturz" tabindex="-1" aria-hidden="true">`;

function passwordRow({ id, label = "Passwort", autocomplete = "current-password", name = "password", describedBy = "" }) {
  return html`<div class="form-row pw-row">
    <label for="${id}">${label}</label>
    <input id="${id}" type="password" name="${name}" autocomplete="${autocomplete}" required autocapitalize="off" autocorrect="off" spellcheck="false" enterkeyhint="go" ${describedBy ? html`aria-describedby="${describedBy}"` : ""}>
    <button type="button" class="pw-eye" data-eye aria-label="Passwort anzeigen" aria-pressed="false">${icon("eye")}</button>
  </div>`;
}

const formError = (id = "") => html`<p class="form-error auth-error" data-error role="alert" ${id ? html`id="${id}"` : ""} hidden>${icon("exclamation-circle")}<span data-error-text></span></p>`;

function setFormError(form, text) {
  const box = form.querySelector("[data-error]");
  if (!box) return;
  box.querySelector("[data-error-text]").textContent = text || "";
  box.hidden = !text;
  form.querySelectorAll("input[type=password], input[type=text]:not([name=username])").forEach((input) => {
    if (text) input.setAttribute("aria-invalid", "true");
    else input.removeAttribute("aria-invalid");
  });
}

/** Eye toggles in a container: show or hide the password next to them. */
function wireEyes(root) {
  root.addEventListener("click", (event) => {
    const eye = event.target instanceof Element ? event.target.closest("[data-eye]") : null;
    if (!eye) return;
    const input = eye.parentElement?.querySelector("input");
    if (!input) return;
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    // The name stays „Passwort anzeigen"; aria-pressed says whether it is shown (a toggle button).
    eye.setAttribute("aria-pressed", show ? "true" : "false");
    mount(eye, icon(show ? "eye-off" : "eye"));
    input.focus({ preventScroll: true });
  });
}

function screen(markup, name) {
  const root = document.getElementById("app");
  mount(root, html`<main class="auth" data-screen="${name}">${markup}</main>`);
  window.scrollTo(0, 0);
  return root.firstElementChild;
}

function focusPassword(root) {
  const input = root.querySelector("input[type=password]");
  if (input) setTimeout(() => input.isConnected && input.focus({ preventScroll: true }), 50);
}

const AUTOFILL_MIN = 12;

/**
 * Face ID / password autofill (SW-08): a password that arrives in one piece – the field jumps from empty to at
 * least 12 characters in one input event that is not typing (autofill: insertReplacementText or none, paste:
 * insertFromPaste), or the :-webkit-autofill animation starts – submits the login or unlock form once by itself,
 * so Face ID needs no extra tap. Typed passwords keep „Anmelden"/„Entsperren". After a failed attempt nothing is
 * sent by itself again until the field was emptied. The security model is unchanged: the autofill itself stays
 * behind Face ID on the phone.
 */
function autoSubmitOnAutofill(form) {
  const input = form.elements.password;
  if (!input) return;
  let armed = true;
  let before = input.value;
  const fire = () => {
    if (!armed || input.value.length < AUTOFILL_MIN || form.dataset.sending === "1") return;
    armed = false;
    if (typeof form.requestSubmit === "function") form.requestSubmit();
    else form.dispatchEvent(new Event("submit", { cancelable: true }));
  };
  input.addEventListener("input", (event) => {
    const was = before;
    before = input.value;
    if (!input.value) {
      armed = true; // emptied: the next autofill may send again
      return;
    }
    if (was === "" && event.inputType !== "insertText") fire();
  });
  input.addEventListener("animationstart", (event) => {
    if (event.animationName !== "ks-autofill") return;
    before = input.value;
    fire();
  });
}

/** Login (and, in dev mode only, the first password). Test copies show their notice and demo password. */
function showAuth({ setup = false, testInstance = false, demoPassword = null } = {}) {
  mode = "auth";
  document.title = "Kassensturz";
  const demo = typeof demoPassword === "string" && demoPassword ? demoPassword : "";
  const note = testInstance ? html`<div class="callout warn auth-note">${icon("alert")}<div><div class="title">Testversion</div>
    <div class="text">${TEST_NOTE}</div>
    <div class="text">${demo ? TEST_DEMO_PASSWORD : TEST_OWN_PASSWORD}</div>
    ${demo ? html`<div class="demo-pass"><span>Passwort der Testversion:<br><strong>${demo}</strong></span><button type="button" class="btn small" data-fill-demo>Einsetzen</button></div>` : ""}
    </div></div>` : "";
  const root = screen(html`<div class="card auth-card">
      <div class="brand">${LOGO}<h1>Kassensturz</h1></div>
      <p class="auth-sub">${setup ? "Willkommen! Lege ein Passwort fest." : "Melde dich an, um deine Finanzen zu sehen."}</p>
      ${note}
      <form data-auth method="post" action="/" novalidate>
        ${usernameField()}
        <div class="form-group">
          ${passwordRow({ id: "auth-pw", autocomplete: setup ? "new-password" : "current-password", describedBy: "auth-error" })}
          ${setup ? passwordRow({ id: "auth-repeat", label: "Wiederholen", autocomplete: "new-password", name: "repeat", describedBy: "auth-error" }) : ""}
        </div>
        ${setup ? html`<p class="auth-hint" data-hint>Mindestens 12 Zeichen</p>` : ""}
        ${formError("auth-error")}
        <button type="submit" class="btn primary block">${setup ? "Weiter" : "Anmelden"}</button>
      </form>
      ${testInstance ? "" : html`<p class="auth-foot">${icon("lock", { size: 14 })}<span>${setup
        ? "Damit werden auch deine Bank-Zugänge verschlüsselt. Ohne das Passwort musst du sie neu einrichten."
        : "Deine Bank-Zugänge sind mit diesem Passwort verschlüsselt. Nach 5 Minuten ohne Eingabe sperrt sich Kassensturz."}</span></p>`}
    </div>`, setup ? "setup" : "login");
  const form = root.querySelector("[data-auth]");
  wireEyes(form);
  root.querySelector("[data-fill-demo]")?.addEventListener("click", () => {
    form.elements.password.value = demo;
    form.elements.password.focus({ preventScroll: true });
  });
  if (setup) {
    const hint = root.querySelector("[data-hint]");
    form.elements.password.addEventListener("input", () => {
      const ok = form.elements.password.value.length >= 12;
      hint.classList.toggle("ok", ok);
      hint.textContent = ok ? "✓ Mindestens 12 Zeichen" : "Mindestens 12 Zeichen";
    });
  }
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (form.dataset.sending === "1") return; // one request at a time (a tap during an autofill submit)
    const password = form.elements.password.value;
    if (!password) return setFormError(form, "Bitte gib dein Passwort ein.");
    if (setup && password !== form.elements.repeat.value) return setFormError(form, "Die Passwörter stimmen nicht überein.");
    setFormError(form, "");
    form.dataset.sending = "1";
    await busy(form.querySelector("button[type=submit]"), async () => {
      try {
        await api.post(setup ? "/api/auth/setup" : "/api/auth/login", { password }, { stepUp: false });
      } catch (error) {
        if (mode !== "auth") return;
        setFormError(form, friendlyError(error));
        form.elements.password.select();
        return;
      }
      form.reset();
      enterShell();
    }).finally(() => {
      delete form.dataset.sending;
    });
  });
  if (!setup) autoSubmitOnAutofill(form); // the login only, never the password setup or change
  focusPassword(root);
}

/** The lock screen: nothing of the app is left in the DOM; the password (Face ID) opens it again. */
function showLock(message = "") {
  mode = "lock";
  setSessionActive(false);
  document.title = "Kassensturz"; // RT3-03: no page title survives the lock
  const root = screen(html`<div class="card auth-card">
      <div class="brand">${LOGO}<h1>Kassensturz</h1></div>
      <div class="lock-badge">${icon("lock", { size: 16 })}<span>Gesperrt</span></div>
      <p class="auth-sub">${message || `Nach ${idleMinutes} ${idleMinutes === 1 ? "Minute" : "Minuten"} ohne Eingabe sperrt sich Kassensturz. Gib dein Passwort ein, um weiterzumachen.`}</p>
      <form data-auth data-unlock method="post" action="/" novalidate>
        ${usernameField()}
        <div class="form-group">${passwordRow({ id: "lock-pw", describedBy: "auth-error" })}</div>
        ${formError("auth-error")}
        <button type="submit" class="btn primary block">Entsperren</button>
      </form>
      <button type="button" class="btn plain lock-logout" data-logout>Abmelden</button>
    </div>`, "lock");
  const form = root.querySelector("[data-unlock]");
  wireEyes(form);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (form.dataset.sending === "1") return; // one request at a time (a tap during an autofill submit)
    const password = form.elements.password.value;
    if (!password) return setFormError(form, "Bitte gib dein Passwort ein.");
    setFormError(form, "");
    form.dataset.sending = "1";
    await busy(form.querySelector("button[type=submit]"), async () => {
      try {
        await api.post("/api/auth/unlock", { password }, { stepUp: false });
      } catch (error) {
        if (mode !== "lock") return;
        setFormError(form, friendlyError(error));
        form.elements.password.select();
        return;
      }
      form.reset();
      enterShell();
      checkForUpdate({ force: true });
    }).finally(() => {
      delete form.dataset.sending;
    });
  });
  autoSubmitOnAutofill(form);
  root.querySelector("[data-logout]").addEventListener("click", (event) => busy(event.currentTarget, () => logout()));
  focusPassword(root);
}

// Blocked reasons (api-contract §1.4) plus the network gate and an unreachable Mac.
const SELF_CHECK_IDS = new Set(["mode", "sandbox", "filevault", "bind", "tailscale", "devices", "serve", "tailnet_lock", "connectors", "vault", "eb_app"]);
const BLOCKED = {
  migration: {
    icon: "shield", tone: "warning", title: "Umstellung am Mac nötig",
    text: "Kassensturz zeigt erst wieder Daten, wenn die Umstellung auf die neue, sichere Version fertig ist.",
    fix: "Die Umstellung machst du einmal am Mac. Aus Sicherheitsgründen geht das nur dort.", command: "kassensturz setup",
  },
  remote_lock: {
    icon: "lock", tone: "critical", title: "Notfall-Sperre ist aktiv",
    text: "Alle Anmeldungen sind beendet. Kassensturz zeigt auf keinem Gerät Daten.",
    fix: "Aufheben kannst du sie nur am Mac – so kann sie niemand mit einem fremden Handy lösen.", command: "kassensturz entsperren",
  },
  password_change: {
    icon: "lock", tone: "warning", title: "Neues Passwort nötig",
    text: "Dein Kassensturz-Passwort ist zu schwach. Bis du es am Mac änderst, zeigt Kassensturz keine Daten.",
    fix: "Das neue Passwort legst du am Mac fest. Aus Sicherheitsgründen geht das nur dort.", command: "kassensturz passwort",
  },
  serve_unverified: {
    icon: "refresh", tone: "neutral", title: "Verbindung wird geprüft",
    text: "Kassensturz prüft gerade, ob es nur über deine Tailscale-Freigabe erreichbar ist. Das dauert meist nur eine Minute.",
    fix: "Dauert es länger, prüfe, ob dein Mac läuft und Tailscale dort an ist. Sobald die Prüfung klappt, geht es von allein weiter.",
    retryMs: 15000,
  },
  unreachable: {
    icon: "phone", tone: "warning", title: "Von diesem Gerät nicht erreichbar",
    text: "Kassensturz ist von diesem Gerät aus nicht erreichbar.",
    fix: "Ein neues Gerät lässt du am Mac zu. Aus Sicherheitsgründen geht das nur dort.", command: "kassensturz geraete hinzufuegen",
  },
  offline: {
    icon: "exclamation-circle", tone: "neutral", title: "Mac nicht erreichbar",
    text: "Kassensturz antwortet gerade nicht. Ist dein MacBook aufgeklappt, am Strom und wach, und ist Tailscale auf diesem Gerät an?",
    button: "Erneut versuchen", retryMs: 30000,
  },
  self_check: {
    icon: "shield", tone: "critical", title: "Am Mac ist etwas zu erledigen",
    text: "Kassensturz zeigt keine Daten, bis das Problem am Mac behoben ist.",
    fix: "Was los ist und wie du es behebst, zeigt dir der Mac.", command: "kassensturz check",
  },
  unknown: {
    icon: "shield", tone: "critical", title: "Kassensturz ist gesperrt",
    text: "Kassensturz zeigt gerade keine Daten.",
    fix: "Was los ist und wie du es behebst, zeigt dir der Mac.", command: "kassensturz check",
  },
};

// Notfall-Sperre steps (api-contract §3.1): [text, ok] per value; null = show nothing. One table for the
// shell's result screen and the Einstellungen › Sicherheit page (frozen: no page can change it).
const freezeSteps = (table) => Object.freeze(Object.fromEntries(Object.entries(table).map(([key, values]) => [
  key, Object.freeze(Object.fromEntries(Object.entries(values).map(([value, entry]) => [value, entry ? Object.freeze(entry) : null]))),
])));
export const EMERGENCY_STEPS = freezeSteps({
  bank: { revoked: ["Bankfreigabe beendet", true], no_session: ["Es bestand keine Bankfreigabe", true], none: null, not_revoked: ["Bankfreigabe konnte nicht beendet werden", false] },
  sessions: { ended: ["Alle Anmeldungen beendet", true], failed: ["Anmeldungen ließen sich nicht beenden", false] },
  push: { removed: ["Alle Geräte für Mitteilungen entfernt", true], failed: ["Geräte für Mitteilungen ließen sich nicht entfernen", false] },
  wallet: { rotated: ["Apple-Pay-Link beendet (der alte funktioniert nicht mehr)", true], failed: ["Apple-Pay-Link ließ sich nicht beenden", false] },
  vault: { locked: ["Tresor gesperrt", true] },
  keychain: { deleted: ["Schlüssel aus dem Schlüsselbund gelöscht", true], absent: ["Kein Schlüssel im Schlüsselbund", true], unavailable: null, failed: ["Schlüssel ließ sich nicht löschen", false] },
  remote_lock: { set: ["Kassensturz auf allen Geräten gesperrt", true], failed: ["Die Sperre ließ sich nicht setzen", false] },
});
export const EMERGENCY_STEP_ORDER = Object.freeze(["bank", "sessions", "push", "wallet", "vault", "keychain", "remote_lock"]);

/**
 * The steps of a Notfall-Sperre result, in display order: [{key, text, ok}]. Unknown keys or values and
 * steps that show nothing (null) are left out, so only our own fixed texts ever reach the screen.
 */
export function emergencyStepItems(steps) {
  const given = steps && typeof steps === "object" ? steps : {};
  return EMERGENCY_STEP_ORDER.flatMap((key) => {
    const value = given[key];
    const table = EMERGENCY_STEPS[key];
    const entry = typeof value === "string" && Object.prototype.hasOwnProperty.call(table, value) ? table[value] : null;
    return entry ? [{ key, text: entry[0], ok: entry[1] === true }] : [];
  });
}

let lastEmergency = null; // the result of a Notfall-Sperre from this device, in memory only

function emergencySteps(result) {
  const rows = emergencyStepItems(result?.steps).map(({ text, ok }) => html`<li class="item gate-step"><span class="gate-step-icon ${ok ? "good" : "bad"}">${icon(ok ? "check" : "exclamation", { size: 16, stroke: 2.4 })}</span><span class="body"><span class="title">${text}</span></span></li>`);
  return html`<ul class="group gate-steps" aria-label="Ergebnis der Notfall-Sperre">${rows}</ul>`;
}

function bankForm() {
  return html`<div class="gate-bank">
    <p class="gate-bank-text">Gib dein Passwort ein, dann beendet Kassensturz die Bankfreigabe jetzt. Oder lösche die Application im Control Panel von Enable Banking.</p>
    <form data-bank method="post" action="/" novalidate>
      ${usernameField()}
      <div class="form-group">${passwordRow({ id: "bank-pw" })}</div>
      ${formError()}
      <p class="gate-bank-result" data-bank-result role="status" hidden></p>
      <button type="submit" class="btn primary block">Bankfreigabe beenden</button>
    </form>
  </div>`;
}

function wireBankForm(root) {
  const form = root.querySelector("[data-bank]");
  if (!form) return;
  wireEyes(form);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const password = form.elements.password.value;
    if (!password) return setFormError(form, "Bitte gib dein Passwort ein.");
    setFormError(form, "");
    await busy(form.querySelector("button[type=submit]"), async () => {
      let answer;
      try {
        answer = await api.post("/api/emergency/bank", { password }, { stepUp: false });
      } catch (error) {
        setFormError(form, friendlyError(error));
        return;
      }
      form.reset();
      if (lastEmergency) {
        lastEmergency = { ...lastEmergency, bank_pending: false, steps: { ...(lastEmergency.steps || {}), bank: answer?.bank || "revoked" } };
      }
      const result = form.querySelector("[data-bank-result]");
      result.textContent = typeof answer?.detail === "string" && answer.detail ? answer.detail : "Bankfreigabe beendet.";
      result.hidden = false;
      form.querySelector(".form-group").hidden = true;
      form.querySelector("button[type=submit]").hidden = true;
    });
  });
}

function lastContactText() {
  const at = lastContact();
  if (!at) return "";
  const today = new Date();
  const sameDay = at.toDateString() === today.toDateString();
  const time = timeHM(at.toISOString());
  if (sameDay) return `Letzter Kontakt: heute, ${time} Uhr.`;
  const day = new Intl.DateTimeFormat("de-DE", { day: "numeric", month: "short" }).format(at);
  return `Letzter Kontakt: ${day}, ${time} Uhr.`;
}

/**
 * „Tailnet Lock: Tailnet Lock ist aus. …" → „Tailnet Lock ist aus. …" (OWN-18): the check's name in front is
 * dropped when the sentence itself starts with it.
 */
export function withoutRepeatedName(text) {
  const value = typeof text === "string" ? text.trim() : "";
  const match = /^([^:]{2,60}):\s+([\s\S]+)$/.exec(value);
  if (!match) return value;
  const name = match[1].trim().toLocaleLowerCase("de-DE");
  return match[2].toLocaleLowerCase("de-DE").startsWith(name) ? match[2] : value;
}

/** Full-screen explanation for every reason Kassensturz shows no data (api-contract §1.4). */
function showBlocked({ reason = "unknown", detail = "", emergency = null } = {}) {
  mode = "blocked";
  setSessionActive(false);
  document.title = "Kassensturz"; // RT3-03
  if (emergency) lastEmergency = emergency;
  const key = BLOCKED[reason] ? reason : SELF_CHECK_IDS.has(reason) ? "self_check" : "unknown";
  const spec = BLOCKED[key];
  let text = spec.text;
  let fix = spec.fix || "";
  let command = spec.command || "";
  const serverText = typeof detail === "string" ? detail.trim() : "";
  // Fixed screens use their own complete texts; a self-check names its finding and its fix.
  if (serverText && (key === "self_check" || key === "unknown")) {
    // Self-check details read „<Titel>: <was los ist> Lösung: <was zu tun ist>" (our own fixed texts).
    const [what, how] = serverText.split(/\s*Lösung:\s*/);
    text = withoutRepeatedName(what) || spec.text;
    if (how) {
      fix = how;
      command = "";
    }
  }
  const result = reason === "remote_lock" ? lastEmergency : null;
  const bankPending = Boolean(result && result.bank_pending);
  const note = key === "offline" ? lastContactText() : "";
  const root = screen(html`<div class="card auth-card gate">
      <span class="gate-icon ${spec.tone}" aria-hidden="true">${icon(spec.icon)}</span>
      <h1 class="gate-title">${spec.title}</h1>
      <p class="gate-text">${text}</p>
      ${result ? emergencySteps(result) : ""}
      ${bankPending ? bankForm() : ""}
      ${fix ? html`<div class="gate-fix"><span class="gate-fix-label">So geht es weiter</span><span class="gate-fix-text">${fix}</span>${command ? commandBlock(command, { lead: "" }) : ""}</div>` : ""}
      <button type="button" class="btn ${bankPending ? "plain" : "primary block"}" data-gate-retry>${spec.button || "Erneut prüfen"}</button>
      ${note ? html`<p class="gate-note">${note}</p>` : ""}
    </div>`, `blocked-${key}`);
  root.dataset.reason = reason;
  root.querySelector("[data-gate-retry]").addEventListener("click", (event) => busy(event.currentTarget, () => start()));
  wireBankForm(root);
  clearTimeout(retryTimer);
  if (spec.retryMs) {
    retryTimer = setTimeout(() => {
      if (mode === "blocked" && document.visibilityState === "visible") start();
    }, spec.retryMs);
  }
}

// ---------------------------------------------------------------------------- password sheet (step-up, vault)

/** Registered with lib/api.js: the one sheet that asks for the password. Resolves true when confirmed. */
function passwordSheet({ kind = "step_up", text = "" } = {}) {
  if (mode !== "shell") return Promise.resolve(false);
  const vault = kind === "vault";
  const title = vault ? "Passwort nötig" : "Mit Passwort bestätigen";
  // Callers name the action („Einen neuen Apple-Pay-Link bestätigst du mit deinem Passwort."); no „ich" (W47).
  const lead = text || (vault
    ? "Um deine Bank-Zugänge zu entschlüsseln, gib einmal dein Passwort ein."
    : "Bestätige das mit deinem Passwort.");
  const formId = `pw-sheet-${Date.now()}`;
  const s = sheet(title, html`<p class="sheet-lead-text">${lead}</p>
    <form id="${formId}" data-confirm method="post" action="/" novalidate>
      ${usernameField()}
      <div class="form-group">${passwordRow({ id: `${formId}-pw`, describedBy: `${formId}-error` })}</div>
      ${formError(`${formId}-error`)}
    </form>`, {
    detent: "medium",
    foot: html`<button type="submit" form="${formId}" class="btn primary block">${vault ? "Entsperren" : "Bestätigen"}</button>`,
    className: "pw-sheet",
  });
  const form = s.element.querySelector("[data-confirm]");
  const input = form.elements.password;
  input.setAttribute("autofocus", "");
  wireEyes(form);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const password = input.value;
    if (!password) return setFormError(form, "Bitte gib dein Passwort ein.");
    setFormError(form, "");
    await busy(s.element.querySelector(".sheet-foot .btn.primary"), async () => {
      try {
        await api.post("/api/auth/confirm", { password }, { stepUp: false });
      } catch (error) {
        setFormError(form, friendlyError(error));
        input.select();
        return;
      }
      input.value = "";
      s.close(true);
    });
  });
  return s.done.then((value) => value === true);
}

// ---------------------------------------------------------------------------- service worker (§3.11, §3.12)

const SW_URL = "/sw.js";
const HASH_RULE = /^#\/[A-Za-z0-9/_?=&.%-]*$/;

/** Unregister every service worker that is not exactly ours, then (re)register ours. */
async function setUpServiceWorker() {
  if (!("serviceWorker" in navigator) || !window.isSecureContext) return;
  const own = `${location.origin}${SW_URL}`;
  try {
    const registrations = await navigator.serviceWorker.getRegistrations();
    await Promise.all(registrations.map((registration) => {
      const worker = registration.active || registration.waiting || registration.installing;
      const ours = registration.scope === `${location.origin}/` && worker && worker.scriptURL === own;
      return ours ? null : registration.unregister();
    }));
    await navigator.serviceWorker.register(SW_URL, { scope: "/", updateViaCache: "none" });
  } catch {
    /* no service worker: the app works without it */
  }
}

/** A notification tap for a window the service worker could not navigate itself. */
function onWorkerMessage(event) {
  const data = event.data;
  if (!data || data.type !== "kassensturz-open" || typeof data.hash !== "string") return;
  if (!event.source || event.source.scriptURL !== `${location.origin}${SW_URL}`) return;
  if (!HASH_RULE.test(data.hash)) return;
  if (mode === "shell") app.navigate(data.hash);
  else history.replaceState(history.state, "", data.hash); // shown after login or unlock
}

// ---------------------------------------------------------------------------- start

/** Deep links after login: only a known route; anything else goes to the Übersicht. */
function acceptDeepLink() {
  if (!/^#\/[^\s]*$/.test(location.hash) && location.hash !== "") {
    history.replaceState(null, "", "#/start");
    return;
  }
  const route = resolveRoute();
  if (!route.module) history.replaceState(null, "", "#/start");
}

async function enterShell() {
  endEpoch(); // nothing from before the login survives
  mode = "shell";
  setSessionActive(true);
  acceptDeepLink();
  shell();
  try {
    await loadState();
  } catch {
    /* the pages load their own data and show their own errors */
  }
  if (mode !== "shell") return;
  api.get("/api/settings", { passive: true }).then((settings) => setIdleMinutes(settings?.idle_lock_minutes), () => {});
  history.replaceState({ idx: 0, from: null }, "", location.href);
  navIdx = 0;
  await renderRoute();
  if (mode !== "shell") return;
  maybeWelcome();
  checkPushSubscription().then((result) => {
    // A subscription that did not survive the new login: the Übersicht and Mitteilungen offer
    // „Wieder einschalten" (W06). Nothing is rebound on the server.
    if (result !== "removed" || typeof Notification === "undefined" || Notification.permission !== "granted") return;
    markPushRemoved();
    if (mode === "shell" && ["start", "einstellungen/mitteilungen"].includes(current?.path)) app.refresh();
  }, () => {});
}

async function start() {
  clearTimeout(retryTimer);
  checkForUpdate({ force: true });
  let state;
  try {
    state = await api.get("/api/auth/state", { passive: true });
  } catch (error) {
    endEpoch();
    showBlocked({ reason: "offline" });
    return;
  }
  if (!state || typeof state !== "object") {
    endEpoch();
    showBlocked({ reason: "offline" });
    return;
  }
  shellState.test_instance = Boolean(state.test_instance);
  if (state.test_instance) document.documentElement.dataset.testInstance = "1";
  if (state.blocked) {
    // The reason's German text comes with any data request: 503/423 {blocked, detail}.
    endEpoch();
    showBlocked({ reason: String(state.blocked) });
    api.get("/api/onboarding", { passive: true, outsideSession: true }).then(() => start(), () => {});
    return;
  }
  if (!state.setup) {
    endEpoch();
    showAuth({ setup: true, testInstance: state.test_instance });
    return;
  }
  if (!state.logged_in) {
    endEpoch();
    showAuth({ testInstance: state.test_instance, demoPassword: state.demo_password });
    return;
  }
  if (state.locked) {
    endEpoch();
    showLock();
    return;
  }
  enterShell();
}

// Events from lib/api.js: the server's answers decide which screen shows.
onApi("wipe", wipeDom);
onApi("login", () => {
  endEpoch();
  start();
});
onApi("locked", ({ detail } = {}) => {
  // Already on an intact lock screen (e.g. a late answer): leave the person's typing alone.
  if (mode === "lock" && !detail && document.querySelector("[data-screen=lock]")) return;
  lockNow(detail || "");
});
onApi("blocked", (info) => {
  endEpoch();
  showBlocked(info || {});
});
onApi("settings", ({ idle_lock_minutes: minutes } = {}) => setIdleMinutes(minutes));
setPasswordPrompt(passwordSheet);

window.addEventListener("hashchange", onHashChange);
document.addEventListener("click", onShellClick);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") showCover();
  else onVisible();
});
window.addEventListener("pagehide", showCover);
window.addEventListener("pageshow", onVisible);
window.addEventListener("blur", showCover);
window.addEventListener("focus", onFocus);
window.addEventListener("scroll", markScrolled, { passive: true });
window.addEventListener("online", retryOfflineNotice);
setInterval(checkIdle, IDLE_CHECK_MS);
setInterval(retryOfflineNotice, NOTICE_RETRY_MS);
// Amounts fit their box again when the window changes its width (QA-05).
let fitTimer = 0;
window.addEventListener("resize", () => {
  clearTimeout(fitTimer);
  fitTimer = setTimeout(() => mode === "shell" && fitAmounts(document.getElementById("view")), 150);
});
watchKeyboard();
navigator.serviceWorker?.addEventListener("message", onWorkerMessage);

try {
  const saved = localStorage.getItem("ks-theme");
  if (saved === "light" || saved === "dark") document.documentElement.dataset.theme = saved;
} catch {
  /* storage unavailable */
}
syncThemeColor();
new MutationObserver(syncThemeColor).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

// Large text (W13): at 1rem ≥ about 27 px (160 % and more) (Dynamic Type, browser zoom) <html> gets .large-text and rows stack.
// A 1rem probe tells when the size changes, also when a style sheet changes it later.
function watchTextSize() {
  const probe = document.createElement("span");
  probe.setAttribute("aria-hidden", "true");
  probe.style.cssText = "position:absolute;visibility:hidden;pointer-events:none;width:1rem;height:0;overflow:hidden;left:0;top:0";
  document.body.append(probe);
  const update = () => {
    document.documentElement.classList.toggle("large-text", probe.getBoundingClientRect().width >= 26.5);
    fitSettingRows(document.body);  // PH-10: a new text size decides anew which values go under their title
  };
  update();
  if ("ResizeObserver" in window) new ResizeObserver(update).observe(probe);
  else window.addEventListener("resize", update);
}

createCover();
watchTextSize();
setUpServiceWorker();
start();
