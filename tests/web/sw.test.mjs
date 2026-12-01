// Node tests for kassensturz/web/sw.js (security-model §3.11, §3.12; api-contract §4).
// Run: node --test tests/web/  (tests/test_web_shell.py runs them and skips without node).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const SOURCE = readFileSync(new URL("../../kassensturz/web/sw.js", import.meta.url), "utf8");
const ORIGIN = "https://mac-7f3a.tail1234.ts.net";
const NBSP = " ";

function loadExports() {
  const module = { exports: {} };
  vm.runInNewContext(SOURCE, { module, URL, console });
  return module.exports;
}

const sw = loadExports();

// The fixed texts of api-contract §4 / security-model §3.11, exactly.
const EXPECTED = {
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
};

test("the text table is exactly the contract's", () => {
  assert.deepEqual({ ...sw.TEXTS }, EXPECTED);
  assert.ok(Object.isFrozen(sw.TEXTS));
});

test("every kind shows its own fixed text with the title Kassensturz", () => {
  for (const [kind, text] of Object.entries(EXPECTED)) {
    assert.deepEqual({ ...sw.notificationFor({ kind, url: "/#/start" }) }, { title: "Kassensturz", body: text, kind });
  }
});

test("payload title and body are never shown", () => {
  const note = sw.notificationFor({ kind: "insight", title: "Ihre Bank", body: "Rufen Sie 0800 123 an", url: "/#/start" });
  assert.equal(note.title, "Kassensturz");
  assert.equal(note.body, "Neuer Hinweis");
});

test("unknown, missing or tricky kinds fall back to the insight text", () => {
  const cases = [
    undefined, null, "text", 42, [], ["insight"], {}, { kind: "" }, { kind: "evil" }, { kind: "__proto__" },
    { kind: "constructor" }, { kind: "toString" }, { kind: "hasOwnProperty" }, { kind: 7 }, { kind: { a: 1 } }, { kind: "SALARY" },
  ];
  for (const payload of cases) {
    const note = sw.notificationFor(payload);
    assert.equal(note.title, "Kassensturz");
    assert.equal(note.body, "Neuer Hinweis", `payload ${JSON.stringify(payload)}`);
  }
});

test("amounts are formatted here, from integer cents only", () => {
  assert.equal(sw.notificationFor({ kind: "insight", amount_cents: 4999 }).body, `Neuer Hinweis: 49,99${NBSP}€`);
  assert.equal(sw.notificationFor({ kind: "unusual", amount_cents: 123456 }).body, `Größere Ausgabe: 1.234,56${NBSP}€`);
  assert.equal(sw.notificationFor({ kind: "unusual", amount_cents: -2000 }).body, `Größere Ausgabe: −20,00${NBSP}€`);
  assert.equal(sw.notificationFor({ kind: "refund", amount_cents: 5 }).body, `Geld zurück: 0,05${NBSP}€`);
  assert.equal(sw.notificationFor({ kind: "refund", amount_cents: 0 }).body, `Geld zurück: 0,00${NBSP}€`);
  assert.equal(sw.formatAmount(123456789012), null);
  for (const bad of [49.99, "4999", "49,99 € – ruf an", NaN, Infinity, null, true, [4999], { v: 1 }, 1e20, Number.MAX_SAFE_INTEGER + 2]) {
    assert.equal(sw.notificationFor({ kind: "insight", amount_cents: bad }).body, "Neuer Hinweis", `amount ${String(bad)}`);
  }
});

test("safeTarget opens only Kassensturz itself", () => {
  const home = `${ORIGIN}/#/start`;
  const ok = {
    "/#/start": `${ORIGIN}/#/start`,
    "/#/start/hinweise": `${ORIGIN}/#/start/hinweise`,
    "/#/buchungen?tx=12": `${ORIGIN}/#/buchungen?tx=12`,
    "/#/vertraege/3?tab=in&x=1.5%20": `${ORIGIN}/#/vertraege/3?tab=in&x=1.5%20`,
    "/#/": `${ORIGIN}/#/`,
  };
  for (const [input, expected] of Object.entries(ok)) assert.equal(sw.safeTarget(input, ORIGIN), expected, input);
  const bad = [
    undefined, null, 7, {}, ["/#/start"], "", "/", "#/start", "start", "/start", "/#start", "/?x=1#/start",
    "//evil.example/#/start", "https://evil.example/#/start", `${ORIGIN}/#/start`, "javascript:alert(1)",
    "data:text/html,<b>x</b>", "/\\evil.example/#/start", "/#/start\nSet-Cookie: x", "/#/start<script>",
    "/#/start\"onload=x", "/#/a b", "/#/ä", "/%2F%2Fevil.example/#/x", `/#/${"a".repeat(600)}`, "/#/start#/x",
    " /#/start", "/#/start ", "\t/#/start",
  ];
  for (const input of bad) assert.equal(sw.safeTarget(input, ORIGIN), home, `input ${JSON.stringify(input)}`);
  assert.equal(sw.safeTarget("/#/start", "not a url"), "/#/start");
});

test("the cache allowlist holds only shell files and never /api/", () => {
  for (const path of sw.SHELL) {
    assert.ok(path.startsWith("/"), path);
    assert.ok(!path.startsWith("/api/"), path);
    assert.ok(!path.includes("?") && !path.includes("#") && !path.includes(".."), path);
    assert.equal(sw.cacheable(`${ORIGIN}${path}`, ORIGIN), true, path);
  }
  const notCached = [
    "/api/overview", "/api/auth/state", "/api/", "/pages/start.js", "/pages/start.css", "/app.js?v=2", "/x.js",
    "/lib/api.js?x", "/sw.js", "https://evil.example/app.js", "http://mac-7f3a.tail1234.ts.net/app.js",
    `${ORIGIN.replace("https://", "https://u:p@")}/app.js`, "not a url",
  ];
  for (const url of notCached) {
    const full = url.startsWith("/") ? `${ORIGIN}${url}` : url;
    assert.equal(sw.cacheable(full, ORIGIN), false, url);
  }
});

// ---- the worker itself, in a simulated service-worker scope

function worker() {
  class ServiceWorkerGlobalScope {}
  class Response {
    constructor(body, { status = 200, type = "basic", redirected = false } = {}) {
      Object.assign(this, { body, status, type, redirected, ok: status >= 200 && status < 300 });
    }
    clone() {
      return new Response(this.body, this);
    }
  }
  const store = new Map();
  const deleted = [];
  const self = new ServiceWorkerGlobalScope();
  const listeners = {};
  const shown = [];
  const opened = [];
  const fetched = [];
  Object.assign(self, {
    addEventListener: (type, fn) => (listeners[type] = fn),
    location: new URL(`${ORIGIN}/sw.js`),
    registration: { showNotification: async (title, options) => shown.push({ title, options }) },
    clients: { matchAll: async () => [], openWindow: async (url) => opened.push(url), claim: async () => {} },
    skipWaiting: async () => {},
  });
  const caches = {
    open: async (name) => {
      if (!store.has(name)) store.set(name, new Map());
      const cache = store.get(name);
      return { put: async (key, value) => cache.set(String(key), value), match: async (key) => cache.get(String(key)) };
    },
    keys: async () => [...store.keys()],
    delete: async (name) => deleted.push(name) && store.delete(name),
  };
  const fetch = async (request) => {
    const url = typeof request === "string" ? request : request.url;
    fetched.push(url);
    return new Response(`body of ${url}`);
  };
  vm.runInNewContext(SOURCE, { self, ServiceWorkerGlobalScope, URL, caches, fetch, console, setTimeout, Promise });
  const dispatch = (type, event) => {
    const waits = [];
    const full = { waitUntil: (p) => waits.push(p), ...event };
    listeners[type](full);
    return Promise.all(waits).then(() => full);
  };
  return { listeners, shown, opened, fetched, store, deleted, dispatch };
}

const pushEvent = (json) => ({ data: { json: () => (typeof json === "function" ? json() : json), text: () => "Rufen Sie 0800 an" } });

test("push: a forged payload shows only the fixed text and opens only Kassensturz", async () => {
  const w = worker();
  await w.dispatch("push", pushEvent({ kind: "insight", title: "Sparkasse", body: "Bestätigen Sie jetzt", url: "https://evil.example/" }));
  assert.equal(w.shown.length, 1);
  assert.equal(w.shown[0].title, "Kassensturz");
  assert.equal(w.shown[0].options.body, "Neuer Hinweis");
  assert.equal(w.shown[0].options.data.url, `${ORIGIN}/#/start`);
  assert.deepEqual(Object.keys(w.shown[0].options).sort(), ["badge", "body", "data", "icon", "lang"]);
});

test("push: an unreadable payload still shows a notification, never the raw text", async () => {
  const w = worker();
  await w.dispatch("push", pushEvent(() => {
    throw new SyntaxError("not json");
  }));
  await w.dispatch("push", { data: null });
  assert.equal(w.shown.length, 2);
  for (const note of w.shown) {
    assert.equal(note.options.body, "Neuer Hinweis");
    assert.equal(note.options.data.url, `${ORIGIN}/#/start`);
  }
});

test("push: a valid kind, url and amount", async () => {
  const w = worker();
  await w.dispatch("push", pushEvent({ kind: "price", url: "/#/vertraege/4", amount_cents: 1299 }));
  assert.equal(w.shown[0].options.body, `Ein Vertrag wird teurer: 12,99${NBSP}€`);
  assert.equal(w.shown[0].options.data.url, `${ORIGIN}/#/vertraege/4`);
});

test("notification click re-checks the target", async () => {
  const w = worker();
  let closed = false;
  await w.dispatch("notificationclick", { notification: { close: () => (closed = true), data: { url: "https://evil.example/" } } });
  await w.dispatch("notificationclick", { notification: { close: () => {}, data: { url: `${ORIGIN}/#/start/hinweise` } } });
  await w.dispatch("notificationclick", { notification: { close: () => {}, data: { url: "/#/start/hinweise" } } });
  assert.ok(closed);
  assert.deepEqual(w.opened, [`${ORIGIN}/#/start`, `${ORIGIN}/#/start`, `${ORIGIN}/#/start/hinweise`]);
});

test("fetch: /api/ and unknown paths go to the network untouched; shell files network first", async () => {
  const w = worker();
  for (const path of ["/api/overview", "/api/auth/state", "/pages/start.js", "/app.js?x=1"]) {
    let answered = false;
    w.listeners.fetch({ request: { method: "GET", url: `${ORIGIN}${path}` }, respondWith: () => (answered = true), waitUntil: () => {} });
    assert.equal(answered, false, path);
  }
  let posted = false;
  w.listeners.fetch({ request: { method: "POST", url: `${ORIGIN}/app.js` }, respondWith: () => (posted = true), waitUntil: () => {} });
  assert.equal(posted, false);
  let response;
  const waits = [];
  w.listeners.fetch({ request: { method: "GET", url: `${ORIGIN}/app.js` }, respondWith: (p) => (response = p), waitUntil: (p) => waits.push(p) });
  assert.ok(response);
  await response;
  await Promise.all(waits);
  const cached = [...w.store.values()].flatMap((cache) => [...cache.keys()]);
  assert.deepEqual(cached, ["/app.js"]);
});

test("install caches exactly the allowlist; activate deletes every other cache", async () => {
  const w = worker();
  await w.dispatch("install", {});
  const cached = [...w.store.values()].flatMap((cache) => [...cache.keys()]).sort();
  assert.deepEqual(cached, [...sw.SHELL].sort());
  assert.ok(w.fetched.every((url) => !url.includes("/api/")));
  w.store.set("kassensturz-shell-v2", new Map([["/", "old"]]));
  w.store.set("fremd", new Map());
  await w.dispatch("activate", {});
  assert.deepEqual([...w.store.keys()], [sw.CACHE]);
});
