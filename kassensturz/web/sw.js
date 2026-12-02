// Kassensturz service worker (security-model §3.11, §3.12; api-contract §4).
// - Caches only the fixed list of shell files below (code, styles, icons), network first, so the
//   app starts and can say „Mac nicht erreichbar". Never /api/, never a page with data. Every shell
//   file and the start page are fetched with `cache: "no-cache"` (the browser revalidates, so a new
//   version arrives on the next start); when the Mac takes longer than NETWORK_WAIT_MS the cached copy
//   answers and the cache is still updated once the network answers. Never cache first: a cached
//   shell next to newer page modules could mix two versions.
// - CACHE carries the build id: the server writes it in place of __KS_BUILD__ (here and in the
//   <meta name="ks-build"> of index.html), so every new version installs a new worker and a new cache.
// - A request made with `cache: "no-store"` (the shell's update check) goes to the network untouched.
// - Push: shows only its own fixed German texts, chosen by `kind`. `title` and `body` in a payload
//   are ignored; an amount is shown only as an integer number of cents this file formats itself.
// - A tap on a notification opens Kassensturz itself and nothing else (safeTarget).
// Node tests load this file in a sandbox and read the exported functions (tests/web/sw.test.js).
"use strict";

const CACHE = "kassensturz-shell-__KS_BUILD__";
const NETWORK_WAIT_MS = 3500;
// A request the Mac never answers is given up after this long, so hanging connections do not pile up
// (a browser opens only a few per host) and the worker is not kept alive for minutes.
const NETWORK_GIVE_UP_MS = 15000;
const SHELL = Object.freeze([
  "/", "/styles.css", "/app.js", "/manifest.webmanifest",
  "/lib/api.js", "/lib/charts.js", "/lib/dom.js", "/lib/format.js", "/lib/jobs.js",
  "/lib/onboarding.js", "/lib/push.js", "/lib/shared.js",
  "/icon.svg", "/icon-180.png", "/icon-192.png", "/icon-512.png",
]);

const TITLE = "Kassensturz";
const FALLBACK_KIND = "insight";
// One fixed text per push kind (api-contract §4; security-model §3.11). Unknown or missing → „Neuer Hinweis".
const TEXTS = Object.freeze({
  salary: "Dein Gehalt ist da",
  salary_missing: "Dein Gehalt ist noch nicht da",
  forecast: "Es wird knapp bis zum Gehalt",
  overdrawn: "Ein Konto ist im Minus",
  low_balance: "Kontowecker: Kontostand unter deiner Grenze",
  unusual: "Größere Ausgabe",
  duplicate: "Doppelt abgebucht?",
  refund: "Geld zurück",
  contract_new: "Neuer Vertrag erkannt",
  price: "Ein Vertrag wird teurer",
  overdue: "Eine erwartete Zahlung fehlt",
  notice: "Eine Kündigungsfrist läuft ab",
  review: "Dein Monatsrückblick ist da",
  budget: "Ein Budget ist überschritten",
  goal: "Sparziel erreicht",
  weekend: "Deine Wochenend-Übersicht ist da",
  consent_expiry: "Bankfreigabe bald erneuern",
  new_creditor: "Neue Lastschrift von einem unbekannten Gläubiger",
  mini_transfer: "Mini-Überweisung mit Text – Vorsicht",
  test: "So sehen Mitteilungen aus",
  failed_logins: "Ungewöhnlich viele Fehlversuche bei der Anmeldung",
  security_check: "Sicherheitsprüfung braucht dich",
  new_push_device: "Neues Gerät für Mitteilungen angemeldet",
  start_failure: "Kassensturz konnte nicht starten",
  insight: "Neuer Hinweis",
});

const DEFAULT_TARGET = "/#/start";
// The same rule the server applies to the payload's url (api-contract §4).
const TARGET = /^\/#\/[A-Za-z0-9/_?=&.%-]*$/;
const MAX_CENTS = 100000000000; // 1 billion euros: anything larger is not an amount we show

function hasOwn(object, key) {
  return Object.prototype.hasOwnProperty.call(object, key);
}

/** „49,99 €", „1.234,50 €", „−20,00 €" (U+2212) from integer cents; null for anything else. */
function formatAmount(cents) {
  if (typeof cents !== "number" || !Number.isSafeInteger(cents) || Math.abs(cents) >= MAX_CENTS) return null;
  const negative = cents < 0;
  const abs = Math.abs(cents);
  const euros = String(Math.floor(abs / 100)).replace(/\B(?=(\d{3})+(?!\d))/g, ".");
  const rest = String(abs % 100).padStart(2, "0");
  return `${negative ? "−" : ""}${euros},${rest} €`;
}

/** {title, body, kind} for a push payload. Only `kind` and `amount_cents` are read. */
function notificationFor(payload) {
  const data = payload && typeof payload === "object" && !Array.isArray(payload) ? payload : {};
  const kind = typeof data.kind === "string" && hasOwn(TEXTS, data.kind) ? data.kind : FALLBACK_KIND;
  const amount = formatAmount(data.amount_cents);
  const body = amount ? `${TEXTS[kind]}: ${amount}` : TEXTS[kind];
  return { title: TITLE, body, kind };
}

/**
 * Where a notification tap may go: `url` must look like "/#/…" and resolve to this origin with
 * path "/" and no query; anything else opens "/#/start". Returns an absolute URL.
 */
function safeTarget(url, origin) {
  let home;
  try {
    home = new URL(String(origin));
  } catch {
    return DEFAULT_TARGET;
  }
  const fallback = new URL(DEFAULT_TARGET, home.origin).href;
  if (typeof url !== "string" || url.length > 512 || !TARGET.test(url)) return fallback;
  let target;
  try {
    target = new URL(url, home.origin);
  } catch {
    return fallback;
  }
  if (target.origin !== home.origin || target.pathname !== "/" || target.search !== "" || target.username || target.password) return fallback;
  return target.href;
}

/** True when a GET for this URL may be answered from (and stored in) the shell cache. */
function cacheable(url, origin) {
  let parsed;
  let home;
  try {
    parsed = new URL(String(url));
    home = new URL(String(origin));
  } catch {
    return false;
  }
  if (parsed.origin !== home.origin || parsed.search !== "" || parsed.username || parsed.password) return false;
  if (parsed.pathname.startsWith("/api/")) return false;
  return SHELL.includes(parsed.pathname);
}

async function precache() {
  const cache = await caches.open(CACHE);
  await Promise.all(SHELL.map(async (path) => {
    try {
      const response = await fetch(path, { cache: "no-cache", credentials: "same-origin" });
      if (response.ok && response.type === "basic" && !response.redirected) await cache.put(path, response);
    } catch {
      /* offline during install: filled on the next start */
    }
  }));
}

/** The cached copy of a shell path, or undefined. */
function fromCache(path) {
  return caches.open(CACHE).then((cache) => cache.match(path)).catch(() => undefined);
}

/**
 * Network first with a time limit: the network (revalidated, `no-cache`) answers if it does so within
 * NETWORK_WAIT_MS; after that the cached copy answers (if there is one) while the network keeps going
 * and still updates the cache. A network error answers from the cache, or fails without one.
 */
function networkFirst(event, path) {
  let store = Promise.resolve();
  const url = new URL(path, self.location.origin).href;
  const controller = typeof AbortController === "function" ? new AbortController() : null;
  const giveUp = controller ? setTimeout(() => controller.abort(), NETWORK_GIVE_UP_MS) : null;
  const network = fetch(new Request(url, { cache: "no-cache", credentials: "same-origin", signal: controller?.signal })).then((response) => {
    clearTimeout(giveUp);
    if (response.ok && response.type === "basic" && !response.redirected) {
      const copy = response.clone();
      store = caches.open(CACHE).then((cache) => cache.put(path, copy)).catch(() => {});
    }
    return response;
  });
  // Registered now, while the event is still being handled: the worker stays alive until the cache is written.
  event.waitUntil(network.then(() => store, () => clearTimeout(giveUp)));
  const WAITED = {};
  let timer = null;
  const wait = new Promise((resolve) => {
    timer = setTimeout(() => resolve(WAITED), NETWORK_WAIT_MS);
  });
  return Promise.race([network.catch(() => WAITED), wait]).then(async (first) => {
    clearTimeout(timer);
    if (first !== WAITED) return first;
    const hit = await fromCache(path);
    return hit || network; // nothing cached: keep waiting for the network (or its error)
  });
}

async function openTarget(target) {
  const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  for (const client of windows) {
    let sameOrigin = false;
    try {
      sameOrigin = new URL(client.url).origin === self.location.origin;
    } catch {
      sameOrigin = false;
    }
    if (!sameOrigin) continue;
    try {
      await client.focus();
    } catch {
      /* focus is best effort */
    }
    try {
      if (typeof client.navigate === "function") {
        await client.navigate(target);
        return;
      }
    } catch {
      /* an uncontrolled window: let the page navigate itself */
    }
    client.postMessage({ type: "kassensturz-open", hash: new URL(target).hash });
    return;
  }
  if (self.clients.openWindow) await self.clients.openWindow(target);
}

if (typeof ServiceWorkerGlobalScope !== "undefined" && self instanceof ServiceWorkerGlobalScope) {
  self.addEventListener("install", (event) => {
    event.waitUntil(precache().then(() => self.skipWaiting()));
  });

  self.addEventListener("activate", (event) => {
    event.waitUntil(
      caches.keys()
        .then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))
        .then(() => self.clients.claim()),
    );
  });

  self.addEventListener("fetch", (event) => {
    const request = event.request;
    if (request.method !== "GET") return;
    if (request.cache === "no-store") return; // the update check reads the real start page
    if (!cacheable(request.url, self.location.origin)) return; // /api/ and everything else: the network only
    event.respondWith(networkFirst(event, new URL(request.url).pathname));
  });

  self.addEventListener("push", (event) => {
    let payload = null;
    try {
      payload = event.data ? event.data.json() : null;
    } catch {
      payload = null; // never fall back to the payload's text
    }
    const note = notificationFor(payload);
    const url = safeTarget(payload && typeof payload === "object" ? payload.url : null, self.location.origin);
    event.waitUntil(self.registration.showNotification(note.title, {
      body: note.body, icon: "/icon-192.png", badge: "/icon-192.png", lang: "de", data: { url },
    }));
  });

  self.addEventListener("notificationclick", (event) => {
    event.notification.close();
    const data = event.notification.data;
    const target = safeTarget(data && typeof data === "object" ? data.url : null, self.location.origin);
    event.waitUntil(openTarget(target));
  });
}

if (typeof module === "object" && module && module.exports) {
  module.exports = { CACHE, SHELL, TITLE, TEXTS, NETWORK_WAIT_MS, NETWORK_GIVE_UP_MS, formatAmount, notificationFor, safeTarget, cacheable };
}
