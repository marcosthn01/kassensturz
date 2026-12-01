// App shell: login, navigation, hash router. Pages live in pages/<name>.js and export
//   render(view, route, app) -> optional cleanup function
//   css (optional): true -> pages/<module>.css, "start" -> pages/start.css (loaded once)
//   shell (optional): 2 -> the module is written for the new route shape (no legacy rewrites).
// Navigation follows design-spec §2: five tabs, per-tab stacks, back button, Einstellungen as a
// modal page below 1000 px, redirects for old links. No inline handlers (CSP, security-model §3.8).

import { api, onApi } from "./lib/api.js";
import {
  $, busy, closeAllSheets, closeMenus, emptyState, html, icon, LOGO, mount, noteNavigation, segmented, sheet, shellState, showError, toast,
} from "./lib/dom.js";
import { followJob } from "./lib/jobs.js";
import { showWelcome, welcomeDue } from "./lib/onboarding.js";
import { invalidateCaches } from "./lib/shared.js";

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

const loadedCss = new Set();
let cleanup = null;
let current = null;
let renderToken = 0;
let navIdx = 0;
let modalReturn = "#/start";
let restoreScrollNext = false;
let headerObserver = null;
let firstRender = true;
const tabMemory = {};
const scrollMemory = new Map();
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
    invalidateCaches();
    await loadState().catch(() => {});
    return renderRoute({ keepScroll: true, refresh: true });
  },
  /** Update the query string of the current page without adding history entries. */
  setQuery(query) {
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
};
window.kassensturz = app;

// ---------------------------------------------------------------------------- shell markup

function tabIcon(name) {
  return html`${icon(name, { cls: "ti-line" })}${icon(name, { filled: true, cls: "ti-fill" })}`;
}

function themeValue() {
  const theme = document.documentElement.dataset.theme;
  return theme === "light" || theme === "dark" ? theme : "auto";
}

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
          ${segmented({ name: "theme", label: "Darstellung", value: themeValue(), options: [{ value: "auto", label: "Automatisch" }, { value: "light", label: "Hell" }, { value: "dark", label: "Dunkel" }] })}
          <div class="trust-line side-trust" data-trust></div>
        </div>
      </nav>
      <main class="main" id="main"><div class="page" id="view"></div></main>
      <nav class="tabbar" aria-label="Bereiche"><span class="tab-lens" aria-hidden="true"></span>${tabs}</nav>
    </div>`);
  $("[data-seg=theme]").addEventListener("change", (event) => setTheme(event.detail.value));
  renderTrust();
}

function renderTrust(syncing = false) {
  const box = $("[data-trust]");
  if (!box) return;
  if (shellState.demo) mount(box, html`<span>Beispieldaten</span>`);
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

function setTheme(value) {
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
  const seg = $("[data-seg=theme]");
  if (seg) {
    const index = ["auto", "light", "dark"].indexOf(themeValue());
    seg.style.setProperty("--i", index);
    seg.querySelectorAll("button").forEach((b, i) => {
      b.setAttribute("aria-selected", i === index ? "true" : "false");
      b.tabIndex = i === index ? 0 : -1;
    });
  }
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
    tab: route.tab, params: route.params, parent: route.parent,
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

function runCleanup() {
  if (typeof cleanup === "function") {
    try {
      cleanup();
    } catch {
      /* ignore */
    }
  }
  cleanup = null;
}

function notFound(view, { missing = false } = {}) {
  mount(view, emptyState({
    icon: "search",
    title: "Seite nicht gefunden",
    text: missing ? "Diese Seite gibt es in dieser Version noch nicht." : "Diese Adresse gibt es in Kassensturz nicht.",
    action: { label: "Zur Übersicht", href: "#/start" },
  }));
}

function errorView(view, error) {
  mount(view, html`<div class="card mt-3"><div class="callout alert">${icon("exclamation-circle")}<div><div class="title">Diese Seite konnte nicht geladen werden</div>
    <div class="text">${error?.message || String(error)}</div></div></div><div class="mt-2"><button type="button" class="btn" data-shell-reload>${icon("refresh")} Neu laden</button></div></div>`);
}

/** Compact nav bar: stuck once the title sentinel scrolls under it (§4.4). */
function wireHeader(view) {
  headerObserver?.disconnect();
  headerObserver = null;
  const navbar = view.querySelector("[data-navbar]");
  view.classList.toggle("detail", Boolean(navbar?.classList.contains("detail")));
  const sentinel = view.querySelector(".title-sentinel");
  if (!navbar || !sentinel || !("IntersectionObserver" in window)) return;
  const height = Math.round(navbar.getBoundingClientRect().height) || 44;
  headerObserver = new IntersectionObserver(
    ([entry]) => navbar.classList.toggle("is-stuck", !entry.isIntersecting && entry.boundingClientRect.top < height),
    { rootMargin: `-${height}px 0px 0px 0px`, threshold: [0, 1] },
  );
  headerObserver.observe(sentinel);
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
  const actions = head.querySelector(":scope > .actions");
  if (actions && !route.modal) {
    actions.insertAdjacentHTML("beforeend", String(markup));
    return;
  }
  const box = document.createElement("div");
  box.className = "title-actions";
  box.innerHTML = String(markup);
  head.append(box);
}

async function renderRoute({ keepScroll = false, refresh = false } = {}) {
  const host = document.getElementById("main");
  const old = document.getElementById("view");
  if (!host || !old) return;
  const prev = current;
  const route = resolveRoute();
  const token = ++renderToken;
  const pathChanged = !prev || route.path !== prev.path;
  const dir = refresh ? null : direction(prev, route);
  if (pathChanged) {
    closeAllSheets();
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
  const restore = restoreScrollNext && !route.parent;
  restoreScrollNext = false;
  const view = document.createElement("div");
  view.className = "page is-pending";
  old.after(view);

  let revealed = false;
  const reveal = () => {
    if (revealed) return;
    revealed = true;
    const swap = () => {
      runCleanup();
      document.querySelectorAll("#main > .page:not(.is-pending)").forEach((el) => el !== view && el.remove());
      view.classList.remove("is-pending");
      view.id = "view";
      if (fromOutside && !wide()) view.classList.add("modal-enter");
      const y = keepScroll ? scrollY : restore ? scrollMemory.get(route.path) || 0 : 0;
      window.scrollTo(0, y);
    };
    const animate = dir && !refresh && !fromOutside && !firstRender && typeof document.startViewTransition === "function" && !reducedMotion();
    if (animate) {
      document.documentElement.dataset.nav = dir;
      const transition = document.startViewTransition(swap);
      transition.finished.finally(() => delete document.documentElement.dataset.nav).catch(() => {});
    } else swap();
  };
  const staleTimer = refresh ? setTimeout(() => old.classList.add("is-stale"), 150) : null;
  const revealTimer = refresh ? null : setTimeout(() => token === renderToken && reveal(), 300);
  const finish = () => {
    clearTimeout(staleTimer);
    clearTimeout(revealTimer);
  };

  if (!route.module) {
    finish();
    notFound(view);
    reveal();
    firstRender = false;
    return;
  }
  let module;
  try {
    module = await import(`./pages/${route.module}.js`);
  } catch (error) {
    finish();
    if (token !== renderToken) return view.remove();
    console.warn(error);
    notFound(view, { missing: true });
    reveal();
    firstRender = false;
    return;
  }
  if (token !== renderToken) {
    finish();
    if (!revealed) view.remove();
    return;
  }
  loadCss(module, route.module);
  let result = null;
  try {
    result = await module.render(view, pageRoute(route, module), app);
  } catch (error) {
    if (token !== renderToken) {
      finish();
      if (!revealed) view.remove();
      return;
    }
    console.error(error);
    if (error?.status === 401) {
      finish();
      return;
    }
    errorView(view, error);
  }
  finish();
  if (token !== renderToken) {
    if (!revealed) view.remove();
    if (typeof result === "function") result();
    return;
  }
  legacyShim(view, route, module);
  wireHeader(view);
  reveal();
  cleanup = typeof result === "function" ? result : null;
  firstRender = false;
  // A page that finished rendering after the swap may need the header wired again.
  requestAnimationFrame(() => token === renderToken && wireHeader(view));
}

// ---------------------------------------------------------------------------- global behaviour

function onShellClick(event) {
  if (event.defaultPrevented || event.button > 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const target = event.target instanceof Element ? event.target : null;
  if (!target) return;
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
  if (target.closest("[data-shell-reload]")) {
    location.reload();
    return;
  }
  const sync = target.closest("[data-sync]");
  if (sync) busy(sync, syncAll);
}

function onHashChange() {
  // A new history entry has no state yet: remember where it came from (for the back button).
  if (!history.state || typeof history.state.idx !== "number") {
    history.replaceState({ idx: ++navIdx, from: current?.full ?? null }, "", location.href);
  } else {
    navIdx = Math.max(navIdx, history.state.idx);
  }
  renderRoute();
}

function watchKeyboard() {
  const vv = window.visualViewport;
  if (!vv) return;
  const update = () => {
    const open = vv.height < window.innerHeight * 0.75;
    if (open) document.documentElement.dataset.keyboard = "open";
    else delete document.documentElement.dataset.keyboard;
  };
  vv.addEventListener("resize", update);
}

/** {demo, test_instance, has_data, intro_seen} from /api/auth/state (older servers: from the accounts). */
async function loadState(given) {
  const state = given || (await api.get("/api/auth/state"));
  shellState.test_instance = Boolean(state.test_instance);
  shellState.intro_seen = state.intro_seen === undefined ? true : Boolean(state.intro_seen);
  if (state.demo === undefined || state.has_data === undefined) {
    try {
      const list = await api.get("/api/accounts");
      shellState.demo = list.some((a) => a.demo);
      shellState.has_data = list.length > 0;
    } catch {
      /* keep the last known values */
    }
  } else {
    shellState.demo = Boolean(state.demo);
    shellState.has_data = Boolean(state.has_data);
  }
  renderTrust();
  return state;
}

async function maybeWelcome() {
  if (!welcomeDue()) return;
  const choice = await showWelcome();
  if (choice === "connect") app.navigate("#/konten/verbinden");
  else if (choice === "demo") {
    if (current?.path === "start") app.refresh();
    else app.navigate("#/start");
  }
}

// ---------------------------------------------------------------------------- auth

const testNote = () => html`<div class="callout warn mt-2">${icon("alert")}<div><div class="title">Testversion im Internet</div>
  <div class="text">Mit Beispieldaten zum Ausprobieren. Nach etwa 15 Minuten ohne Nutzung schläft der Server ein und alles wird zurückgesetzt. Bank-Verbindungen sind hier aus: Deine echten Konten verbindest du in Kassensturz auf deinem Rechner.</div></div></div>`;

function authScreen(setup, testInstance = false) {
  mount(document.getElementById("app"), html`
    <div class="auth"><div class="card">
      <div class="brand">${LOGO}<span>Kassensturz</span></div>
      ${setup
        ? html`<h2 style="text-align:center">Willkommen!</h2>
          <p class="muted" style="text-align:center">Lege ein Passwort fest. Damit werden auch deine Bank-Zugangsdaten verschlüsselt. Ohne das Passwort kommt niemand an deine Daten.</p>`
        : html`<p class="muted" style="text-align:center">Bitte melde dich an.</p>`}
      ${testInstance ? testNote() : ""}
      <form data-auth class="mt-2">
        <label class="field"><span>Passwort</span><input class="input" type="password" name="password" autocomplete="${setup ? "new-password" : "current-password"}" required minlength="${setup ? 8 : 1}"></label>
        ${setup ? html`<label class="field"><span>Passwort wiederholen</span><input class="input" type="password" name="repeat" autocomplete="new-password" required></label>
          <p class="small faint">Mindestens 8 Zeichen. Gut merken: Ohne Passwort müssen Bank-Zugänge neu eingerichtet werden.</p>` : ""}
        <p class="small neg hidden" data-error></p>
        <button class="btn primary block">${setup ? "Passwort festlegen" : "Anmelden"}</button>
      </form>
    </div></div>`);
  const form = $("[data-auth]");
  form.password.focus();
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const error = $("[data-error]");
    error.classList.add("hidden");
    if (setup && form.password.value !== form.repeat.value) {
      error.textContent = "Die Passwörter stimmen nicht überein.";
      error.classList.remove("hidden");
      return;
    }
    await busy(form.querySelector("button"), async () => {
      try {
        await api.post(setup ? "/api/auth/setup" : "/api/auth/login", { password: form.password.value });
        start();
      } catch (e) {
        error.textContent = e.message;
        error.classList.remove("hidden");
      }
    });
  });
}

let unlockOpen = false;
function unlockDialog(message) {
  if (unlockOpen) return;
  unlockOpen = true;
  const s = sheet("Passwort nötig", html`
    <p class="muted">${message || "Zum Entschlüsseln der Bank-Zugangsdaten brauche ich einmal dein Passwort."}</p>
    <form data-unlock><label class="field"><span>Passwort</span><input class="input" type="password" name="password" autocomplete="current-password" required></label>
    <div class="sheet-actions"><button type="button" class="btn" data-close>Abbrechen</button><button class="btn primary">Entsperren</button></div></form>`,
  { onClose: () => (unlockOpen = false) });
  $("[data-unlock]", s.element).addEventListener("submit", async (event) => {
    event.preventDefault();
    await busy(event.submitter, async () => {
      try {
        await api.post("/api/auth/login", { password: event.target.password.value });
        s.close();
        toast("Entsperrt. Bitte die Aktion noch einmal ausführen.");
      } catch (e) {
        showError(e);
      }
    });
  });
}

async function start() {
  let state;
  try {
    state = await api.get("/api/auth/state");
  } catch (error) {
    mount(document.getElementById("app"), html`<div class="auth">${emptyState({
      icon: "exclamation-circle",
      title: "Server nicht erreichbar",
      text: "Läuft Kassensturz noch? Prüfe auch die Verbindung zu deinem Server.",
      action: html`<button type="button" class="btn primary" data-shell-reload>Erneut versuchen</button>`,
    })}</div>`);
    return;
  }
  if (state.test_instance) document.documentElement.dataset.testInstance = "1";
  if (!state.setup) return authScreen(true, state.test_instance);
  if (!state.logged_in) return authScreen(false, state.test_instance);
  shell();
  await loadState(state).catch(() => {});
  if (!history.state || typeof history.state.idx !== "number") history.replaceState({ idx: 0, from: null }, "", location.href);
  else navIdx = history.state.idx;
  await renderRoute();
  maybeWelcome();
}

onApi("unauthorized", () => authScreen(false));
onApi("locked", (message) => unlockDialog(message));
window.addEventListener("hashchange", onHashChange);
document.addEventListener("click", onShellClick);
watchKeyboard();

try {
  const saved = localStorage.getItem("ks-theme");
  if (saved === "light" || saved === "dark") document.documentElement.dataset.theme = saved;
} catch {
  /* storage unavailable */
}
syncThemeColor();
new MutationObserver(syncThemeColor).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });

if ("serviceWorker" in navigator && location.protocol !== "file:") {
  navigator.serviceWorker.register("sw.js").catch(() => {});
}

start();
