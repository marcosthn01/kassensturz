// App shell: login, navigation, hash router. Pages live in pages/<name>.js and export
//   render(view, route, app) -> optional cleanup function
//   css (optional, true) -> pages/<name>.css is loaded once.

import { api, onApi } from "./lib/api.js";
import { $, busy, html, icon, LOGO, mount, sheet, showError, toast } from "./lib/dom.js";
import { invalidateCaches } from "./lib/shared.js";

const NAV = [
  { route: "start", label: "Start", icon: "start", tab: true },
  { route: "buchungen", label: "Buchungen", icon: "list", tab: true },
  { route: "analyse", label: "Analyse", icon: "chart", tab: true },
  { route: "vertraege", label: "Verträge", icon: "contract", tab: true },
  { route: "budgets", label: "Budgets", icon: "budget" },
  { route: "vermoegen", label: "Vermögen", icon: "wealth" },
  { route: "mehr", label: "Mehr", icon: "more", tab: true, sideLabel: "Mehr", sideIcon: "settings" },
];

// route -> page module (sub-routes of "mehr" live in two modules)
const PAGES = {
  start: "start",
  buchungen: "buchungen",
  analyse: "analyse",
  vertraege: "vertraege",
  budgets: "budgets",
  vermoegen: "vermoegen",
  mehr: "mehr",
  "mehr/verbindungen": "verbindungen",
  "mehr/applepay": "verbindungen",
};

const loadedCss = new Set();
let cleanup = null;
let lastPath = null;
let renderToken = 0;

function parseRoute() {
  const hash = location.hash.replace(/^#\/?/, "") || "start";
  const [path, query = ""] = hash.split("?");
  const parts = path.split("/").filter(Boolean);
  const name = parts[0] || "start";
  return { name, parts, path: parts.join("/"), query: Object.fromEntries(new URLSearchParams(query)), hash: location.hash };
}

function pageFor(route) {
  const two = route.parts.slice(0, 2).join("/");
  return PAGES[two] || PAGES[route.name] || null;
}

export const app = {
  navigate(hash, { replace = false } = {}) {
    const target = hash.startsWith("#") ? hash : `#/${hash.replace(/^\//, "")}`;
    if (replace) {
      history.replaceState(null, "", target);
      renderRoute();
    } else if (location.hash === target) {
      renderRoute();
    } else {
      location.hash = target;
    }
  },
  /** Re-render the current page (after data changed). */
  refresh() {
    invalidateCaches();
    renderRoute({ keepScroll: true });
  },
  /** Update the query string of the current page without adding history entries. */
  setQuery(query) {
    const route = parseRoute();
    const search = new URLSearchParams();
    for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== "") search.set(k, v);
    const text = search.toString();
    history.replaceState(null, "", `#/${route.path}${text ? `?${text}` : ""}`);
  },
};
window.kassensturz = app;

function shell() {
  const side = NAV.map(
    (n) => html`<a class="nav-link" data-nav="${n.route}" href="#/${n.route}">${icon(n.sideIcon || n.icon)}<span>${n.sideLabel || n.label}</span></a>`,
  );
  const tabs = NAV.filter((n) => n.tab).map(
    (n) => html`<a data-nav="${n.route}" href="#/${n.route}">${icon(n.icon)}<span>${n.label}</span></a>`,
  );
  mount(document.getElementById("app"), html`
    <div class="shell">
      <nav class="sidebar" aria-label="Hauptnavigation">
        <div class="brand">${LOGO}<span>Kassensturz</span></div>
        ${side}
        <div class="foot"><button class="btn ghost small" data-theme-toggle>${icon("moon")} Darstellung</button></div>
      </nav>
      <main class="main"><div class="page" id="view"></div></main>
      <nav class="tabbar" aria-label="Navigation">${tabs}</nav>
    </div>`);
  $("[data-theme-toggle]").addEventListener("click", toggleTheme);
}

function toggleTheme() {
  const root = document.documentElement;
  const dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
  root.dataset.theme = dark ? "light" : "dark";
  try {
    localStorage.setItem("ks-theme", root.dataset.theme);
  } catch {
    /* storage unavailable */
  }
  app.refresh();
}

function markNav(route) {
  const active = NAV.some((n) => n.route === route.name) ? route.name : "mehr";
  document.querySelectorAll("[data-nav]").forEach((a) => a.classList.toggle("active", a.dataset.nav === active));
}

async function renderRoute({ keepScroll = false } = {}) {
  const route = parseRoute();
  const old = document.getElementById("view");
  if (!old) return;
  // A fresh element per render, so event listeners of the previous page cannot pile up.
  const view = document.createElement("div");
  view.className = old.className;
  view.id = "view";
  const token = ++renderToken;
  const page = pageFor(route);
  if (route.path !== lastPath) {
    // Leaving a page closes its sheets; a refresh of the same page keeps e.g. an open error dialog.
    document.querySelectorAll(".overlay").forEach((overlay) => overlay.remove());
    document.body.style.overflow = "";
  }
  lastPath = route.path;
  markNav(route);
  if (typeof cleanup === "function") {
    try {
      cleanup();
    } catch {
      /* ignore */
    }
  }
  cleanup = null;
  const scroll = window.scrollY;
  if (!page) {
    old.replaceWith(view);
    mount(view, html`<div class="empty"><h3>Seite nicht gefunden</h3><p><a href="#/start">Zur Übersicht</a></p></div>`);
    return;
  }
  try {
    const module = await import(`./pages/${page}.js`);
    if (module.css && !loadedCss.has(page)) {
      const link = document.createElement("link");
      link.rel = "stylesheet";
      link.href = `pages/${page}.css`;
      document.head.append(link);
      loadedCss.add(page);
    }
    if (token !== renderToken) return;
    document.getElementById("view").replaceWith(view);
    const result = await module.render(view, route, app);
    if (token !== renderToken) return;
    cleanup = result || null;
    if (keepScroll) window.scrollTo(0, scroll);
    else window.scrollTo(0, 0);
  } catch (error) {
    if (token !== renderToken) return;
    console.error(error);
    if (error?.status === 401) return;
    if (!view.isConnected) document.getElementById("view").replaceWith(view);
    mount(view, html`<div class="card mt-3"><div class="callout alert">${icon("alert")}<div><div class="title">Diese Seite konnte nicht geladen werden</div>
      <div class="text">${error?.message || String(error)}</div></div></div><div class="mt-2"><button class="btn" onclick="location.reload()">${icon("refresh")} Neu laden</button></div></div>`);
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
    mount(document.getElementById("app"), html`<div class="auth"><div class="card"><div class="brand">${LOGO}<span>Kassensturz</span></div>
      <div class="callout alert">${icon("alert")}<div><div class="title">Server nicht erreichbar</div><div class="text">${error.message} Läuft Kassensturz noch?</div></div></div>
      <button class="btn block mt-2" onclick="location.reload()">Erneut versuchen</button></div></div>`);
    return;
  }
  if (state.test_instance) document.documentElement.dataset.testInstance = "1";
  if (!state.setup) return authScreen(true, state.test_instance);
  if (!state.logged_in) return authScreen(false, state.test_instance);
  shell();
  renderRoute();
}

onApi("unauthorized", () => authScreen(false));
onApi("locked", (message) => unlockDialog(message));
window.addEventListener("hashchange", () => renderRoute());

try {
  const saved = localStorage.getItem("ks-theme");
  if (saved) document.documentElement.dataset.theme = saved;
} catch {
  /* storage unavailable */
}

if ("serviceWorker" in navigator && location.protocol !== "file:") {
  navigator.serviceWorker.register("sw.js").catch(() => {});
}

start();
