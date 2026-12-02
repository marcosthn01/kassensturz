// API client of the web app: the one place that talks to the server (docs/api-contract.md §1).
//
// What it guarantees for every page (security-model §3.6–§3.12):
// - Changing requests carry the CSRF header `X-Kassensturz: 1`.
// - `X-Kassensturz-Activity: 1` (the server's idle timer) goes out only when a real, trusted input
//   (pointer, touch, key, wheel) happened in the last ACTIVITY_WINDOW_MS, never on /api/jobs*,
//   /api/auth/state, /api/health, /api/push/check or a request marked {passive: true}. Polling,
//   timers and auto-refresh therefore can never keep a session alive.
// - 401 {login} → "login", 401 {locked} → "locked", 503/423 {blocked} and an empty 403 (network
//   gate) → "blocked": the shell wipes the screen and shows the right full-screen state. The
//   request that got such an answer never settles, so no page code runs on a wiped screen.
// - 403 {step_up} and 423 {locked} (vault): the shared password sheet asks once, then the
//   original request is retried exactly once.
// - Logout, logout everywhere, ending this browser's own session and the Notfall-Sperre wipe the
//   device: DOM, in-memory data, Cache Storage, local and session storage, the push
//   subscription and the service worker (§3.12). The server also sends Clear-Site-Data.
//
// - Every request has a time limit (timeoutFor): a Mac that does not answer turns into the usual
//   offline ApiError, so „Mac nicht erreichbar" shows within about ten seconds instead of never.
//
// No DOM building here: app.js registers the password sheet with setPasswordPrompt() and
// listens to the events. Pages use `api`, `qs`, `confirmPassword` and the protective helpers
// at the end of this file (docs/ui-guide.md §4a).

export const ACTIVITY_WINDOW_MS = 2500;
const PING_EVERY_MS = 60000;
const PING_PATH = "/api/onboarding";
const PASSIVE_PATH = /^\/api\/(?:jobs(?:[/?]|$)|auth\/state(?:\?|$)|health(?:\?|$)|push\/check(?:\?|$))/;
const INPUT_EVENTS = ["pointerdown", "keydown", "touchstart", "wheel"];
const STEP_TIMEOUT_MS = 3000;

// Time limits per request (W05): passive reads (/api/auth/state, polling) 8 s, everything else 20 s,
// uploads (a FormData body) and syncs 120 s. A timeout is the same ApiError as a network error.
export const TIMEOUTS = Object.freeze({ passive: 8000, normal: 20000, long: 120000 });
const LONG_PATH = /^\/api\/(?:sync-all|connections\/[^/?#]+\/sync)(?:[?#]|$)/;

export const OFFLINE_TEXT = "Keine Verbindung zu Kassensturz. Ist dein Mac an und Tailscale verbunden?";
const CANCELLED_TEXT = "Abgebrochen. Es wurde nichts geändert.";

export class ApiError extends Error {
  constructor(message, status, data, flags = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.data = data && typeof data === "object" ? data : {};
    this.offline = Boolean(flags.offline);
    this.cancelled = Boolean(flags.cancelled);
    this.stepUp = Boolean(this.data.step_up);
  }
}

// ---------------------------------------------------------------------------- events

const listeners = { login: [], locked: [], blocked: [], wipe: [], settings: [] };

/**
 * Subscribe to a shell event; returns the unsubscribe function.
 *   "wipe"     – the screen and every in-memory datum must go (idle lock, login, blocked, logout).
 *                Page modules that keep data outside render() clear it here.
 *   "login" | "locked" | "blocked" | "settings" – used by app.js.
 * "unauthorized" is the old name of "login".
 */
export function onApi(event, fn) {
  const name = event === "unauthorized" ? "login" : event;
  if (!listeners[name] || typeof fn !== "function") return () => {};
  listeners[name].push(fn);
  return () => {
    const list = listeners[name];
    const index = list.indexOf(fn);
    if (index >= 0) list.splice(index, 1);
  };
}

function emit(name, payload) {
  for (const fn of [...listeners[name]]) {
    try {
      fn(payload);
    } catch (error) {
      console.error(error);
    }
  }
}

// ---------------------------------------------------------------------------- session epoch

let epochNo = 0;
const inFlight = new Set();
const never = () => new Promise(() => {});

/** The current epoch; it changes whenever the screen is wiped. */
export function epoch() {
  return epochNo;
}

/**
 * End the current epoch (app.js, before a lock, login, blocked or logout screen): abort every
 * request in flight (their promises never settle) and tell the "wipe" listeners. Idempotent
 * enough to call twice.
 */
export function endEpoch() {
  epochNo += 1;
  sessionActive = false;
  for (const controller of inFlight) {
    try {
      controller.abort();
    } catch {
      /* already done */
    }
  }
  inFlight.clear();
  emit("wipe");
}

// ---------------------------------------------------------------------------- real user input

let lastInput = 0;
let idleBase = 0;
let lastActivitySent = 0;
let sessionActive = false;
let pingBusy = false;

function noteInput(event) {
  if (!event || event.isTrusted !== true) return; // script-made events are not a person
  lastInput = Date.now();
  if (sessionActive && !pingBusy && lastInput - lastActivitySent > PING_EVERY_MS) {
    // The person reads or scrolls without causing requests: tell the server once a minute that
    // someone is there, so its idle lock follows real input (never a timer).
    pingBusy = true;
    request("GET", PING_PATH, undefined, {})
      .catch(() => {})
      .finally(() => {
        pingBusy = false;
      });
  }
}

if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
  for (const type of INPUT_EVENTS) window.addEventListener(type, noteInput, { capture: true, passive: true });
}

/** Timestamp (ms) the client idle lock counts from: the last real input, or the last login/unlock. */
export function idleSince() {
  return Math.max(lastInput, idleBase);
}

/** app.js: the session is open (after login or unlock) or closed (lock screen, login, blocked). */
export function setSessionActive(active) {
  sessionActive = Boolean(active);
  if (sessionActive) idleBase = Date.now();
}

function isPassivePath(path) {
  return PASSIVE_PATH.test(path);
}

/** Whether a request to `path` would carry the activity header right now (exported for tests). */
export function activityFor(path, { passive = false } = {}) {
  if (passive || isPassivePath(path)) return false;
  return lastInput > 0 && Date.now() - lastInput <= ACTIVITY_WINDOW_MS;
}

let lastContactAt = null;

/** Date of the last answer from the server in this app session (in memory only), or null. */
export function lastContact() {
  return lastContactAt;
}

// ---------------------------------------------------------------------------- password prompt

let passwordPrompt = null;
let promptOpen = null;

/** app.js registers the shared password sheet: fn({kind: "step_up"|"vault", text}) → Promise<boolean>. */
export function setPasswordPrompt(fn) {
  passwordPrompt = typeof fn === "function" ? fn : null;
}

/**
 * The shared confirm-with-password sheet (step-up). Resolves true when the password was confirmed
 * (POST /api/auth/confirm), false when the person cancelled. Concurrent calls share one sheet.
 *   confirmPassword({text}) – text: optional sentence that says what is being confirmed.
 * Pages rarely need it: every request that answers 403 {step_up} asks by itself and is retried once.
 */
export function confirmPassword({ text = "", kind = "step_up" } = {}) {
  if (!passwordPrompt) return Promise.resolve(false);
  if (!promptOpen) {
    promptOpen = Promise.resolve()
      .then(() => passwordPrompt({ kind: kind === "vault" ? "vault" : "step_up", text: String(text || "") }))
      .then((ok) => ok === true, () => false)
      .finally(() => {
        promptOpen = null;
      });
  }
  return promptOpen;
}

// ---------------------------------------------------------------------------- requests

const WIPE_AFTER = [
  ["POST", /^\/api\/auth\/logout$/],
  ["POST", /^\/api\/logout-everywhere$/],
];
const OWN_SESSION_END = /^\/api\/sessions\/[^/?#]+$/;

function parse(text) {
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return undefined; // not JSON: never show a foreign body as a message
  }
}

/** Milliseconds a request may take before it counts as „Mac nicht erreichbar" (exported for tests). */
export function timeoutFor(method, path, body, options = {}) {
  const own = Number(options.timeout);
  if (Number.isFinite(own) && own > 0) return own;
  if ((typeof FormData !== "undefined" && body instanceof FormData) || LONG_PATH.test(String(path))) return TIMEOUTS.long;
  if (method === "GET" && (options.passive || isPassivePath(String(path)))) return TIMEOUTS.passive;
  return TIMEOUTS.normal;
}

// Without an open session (lock screen, login, blocked screen, during a wipe) only these may go out:
// login, unlock, confirm and state (`/api/auth/*`), the Notfall-Sperre and its bank step, and logging
// out everywhere. Everything else is answered by never(): a change handler that fires while the idle
// lock wipes an open sheet can no longer save anything (api-contract §1.5).
const WITHOUT_SESSION = /^\/api\/(?:auth\/[^?#]*|emergency(?:\/[^?#]*)?|logout-everywhere)(?:[?#]|$)/;

async function request(method, path, body, options = {}) {
  if (!sessionActive && !options.outsideSession && !WITHOUT_SESSION.test(String(path))) return never();
  const myEpoch = epochNo;
  const headers = {};
  if (method !== "GET" && method !== "HEAD") headers["X-Kassensturz"] = "1";
  if (activityFor(path, options)) {
    headers["X-Kassensturz-Activity"] = "1";
    lastActivitySent = Date.now();
  }
  let payload;
  if (typeof FormData !== "undefined" && body instanceof FormData) payload = body;
  else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  // One controller per request: endEpoch() aborts it (a wipe), and so does the time limit. The timer
  // aborts the same signal, which works where AbortSignal.any/timeout do not exist (older Safari).
  const controller = typeof AbortController === "function" ? new AbortController() : null;
  if (controller) inFlight.add(controller);
  const limit = controller ? setTimeout(() => controller.abort(), timeoutFor(method, path, body, options)) : null;
  let response;
  let text;
  try {
    response = await fetch(path, {
      method, headers, body: payload, credentials: "same-origin", cache: "no-store", signal: controller?.signal,
    });
    text = await response.text();
  } catch {
    if (myEpoch !== epochNo) return never();
    throw new ApiError(OFFLINE_TEXT, 0, null, { offline: true });
  } finally {
    clearTimeout(limit);
    if (controller) inFlight.delete(controller);
  }
  if (myEpoch !== epochNo) return never();
  lastContactAt = new Date();
  const data = parse(text);
  const status = response.status;

  if (response.ok) return afterSuccess(method, path, body, data);

  const info = data && typeof data === "object" ? data : {};
  if (options.events === false) {
    // The caller (logout) handles every answer itself.
    throw new ApiError(typeof info.detail === "string" && info.detail ? info.detail : `Fehler ${status}`, status, info);
  }
  // Blocked mode (503, 423 remote_lock) and the network gate (403 with an empty body).
  if ((status === 503 || status === 423) && typeof info.blocked === "string") {
    emit("blocked", { reason: info.blocked, detail: typeof info.detail === "string" ? info.detail : "" });
    return never();
  }
  if (status === 403 && text === "") {
    emit("blocked", { reason: "unreachable", detail: "" });
    return never();
  }
  if (status === 401 && info.login === true) {
    emit("login", { detail: info.detail });
    return never();
  }
  if (status === 401 && info.locked === true) {
    emit("locked", { detail: "" });
    return never();
  }
  const retryable = !options.retried && options.stepUp !== false;
  if (status === 403 && info.step_up === true && retryable) {
    const ok = await confirmPassword({ text: options.confirmText });
    if (myEpoch !== epochNo) return never();
    if (!ok) throw new ApiError(CANCELLED_TEXT, 403, info, { cancelled: true });
    return request(method, path, body, { ...options, retried: true });
  }
  if (status === 423 && info.locked === true && retryable) {
    const ok = await confirmPassword({ kind: "vault" });
    if (myEpoch !== epochNo) return never();
    if (!ok) throw new ApiError(CANCELLED_TEXT, 423, info, { cancelled: true });
    return request(method, path, body, { ...options, retried: true });
  }
  const message = typeof info.detail === "string" && info.detail
    ? info.detail
    : `Kassensturz hat unerwartet geantwortet (Fehler ${status}).`;
  throw new ApiError(message, status, info);
}

async function afterSuccess(method, path, body, data) {
  const bare = path.split("?")[0];
  if (WIPE_AFTER.some(([m, re]) => m === method && re.test(bare))
    || (method === "DELETE" && OWN_SESSION_END.test(bare) && data && data.current === true)) {
    await wipeDevice();
    return never();
  }
  if (method === "POST" && bare === "/api/emergency") {
    await wipeDevice({ reload: false });
    emit("blocked", { reason: "remote_lock", detail: data && typeof data.detail === "string" ? data.detail : "", emergency: data || {} });
    return never();
  }
  if (method === "PATCH" && bare === "/api/settings" && body && typeof body === "object" && "idle_lock_minutes" in body) {
    emit("settings", { idle_lock_minutes: body.idle_lock_minutes });
  }
  return data;
}

/**
 * `api.get(path, options)`, `api.post(path, body, options)`, `api.patch`, `api.put`, `api.del(path, options)`,
 * `api.upload(path, formData, options)` → Promise of the parsed JSON (or null).
 * options: {passive: true} for anything the person did not start (refresh timers, prefetch);
 *          {timeout: ms} instead of the usual time limit (timeoutFor);
 *          {stepUp: false} to get the 403 {step_up} / 423 {locked} as an ApiError instead of the sheet;
 *          {confirmText} the sentence the step-up sheet shows;
 *          {outsideSession: true} only for the shell's own reads while no session is open (the
 *          blocked screen asks for its reason): without it nothing but /api/auth/*, /api/emergency*
 *          and /api/logout-everywhere goes out while the session is locked, logged out or wiped.
 * Errors: ApiError {message (German), status, data, offline, cancelled, stepUp}.
 */
export const api = {
  get: (path, options) => request("GET", path, undefined, options),
  post: (path, body = {}, options) => request("POST", path, body, options),
  patch: (path, body = {}, options) => request("PATCH", path, body, options),
  put: (path, body = {}, options) => request("PUT", path, body, options),
  del: (path, options) => request("DELETE", path, undefined, options),
  upload: (path, formData, options) => request("POST", path, formData, options),
};

/** Build a query string, skipping empty values. */
export function qs(params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") search.set(key, value);
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

// ---------------------------------------------------------------------------- update check (W05)

const BUILD_META = /<meta name="ks-build" content="([^"<>]{1,80})">/;

/**
 * The build id the server's start page names right now, or null when it cannot be read. The request
 * uses `cache: "no-store"`, so neither the HTTP cache nor the service worker answers it. It carries no
 * session data: the start page is the same for everyone (the shell compares it with its own meta).
 */
export async function latestBuild({ timeout = TIMEOUTS.passive } = {}) {
  if (typeof fetch !== "function") return null;
  const controller = typeof AbortController === "function" ? new AbortController() : null;
  const limit = controller ? setTimeout(() => controller.abort(), timeout) : null;
  try {
    const response = await fetch("/", { cache: "no-store", credentials: "same-origin", signal: controller?.signal });
    if (!response.ok) return null;
    const match = BUILD_META.exec(await response.text());
    return match ? match[1] : null;
  } catch {
    return null;
  } finally {
    clearTimeout(limit);
  }
}

// ---------------------------------------------------------------------------- wiping the device

function settle(promise) {
  return Promise.race([
    Promise.resolve().then(() => promise).catch(() => {}),
    new Promise((resolve) => setTimeout(resolve, STEP_TIMEOUT_MS)),
  ]);
}

async function unsubscribePush() {
  const container = typeof navigator !== "undefined" ? navigator.serviceWorker : null;
  if (!container || typeof container.getRegistrations !== "function") return;
  const registrations = await container.getRegistrations();
  for (const registration of registrations) {
    const subscription = await registration.pushManager?.getSubscription?.();
    if (subscription) await subscription.unsubscribe();
  }
}

async function deleteCaches() {
  if (typeof caches === "undefined") return;
  const keys = await caches.keys();
  await Promise.all(keys.map((key) => caches.delete(key)));
}

async function unregisterWorkers() {
  const container = typeof navigator !== "undefined" ? navigator.serviceWorker : null;
  if (!container || typeof container.getRegistrations !== "function") return;
  const registrations = await container.getRegistrations();
  await Promise.all(registrations.map((registration) => registration.unregister()));
}

/**
 * Wipe everything Kassensturz has on this device (security-model §3.12): the screen and in-memory
 * data first, then the browser's push subscription, Cache Storage, localStorage, sessionStorage and
 * the service worker; then reload to the start page (reload: false keeps the page, used after the
 * Notfall-Sperre to show its result). Never throws; every step has a time limit.
 */
export async function wipeDevice({ reload = true } = {}) {
  endEpoch();
  await settle(unsubscribePush());
  await settle(deleteCaches());
  try {
    localStorage.clear();
  } catch {
    /* unavailable */
  }
  try {
    sessionStorage.clear();
  } catch {
    /* unavailable */
  }
  await settle(unregisterWorkers());
  if (reload && typeof location !== "undefined") location.replace("/");
}

// ---------------------------------------------------------------------------- protective actions

/**
 * Lock this browser's session on the server right now (POST /api/auth/lock, api-contract §1.5 step 3).
 * app.js calls it when its own idle timer wipes the screen, just before the wipe. Passive and best
 * effort: no activity header, no body, never in the in-flight set (so the wipe's endEpoch() cannot
 * abort it before it leaves), and the answer is ignored – no event, no screen, nothing to await.
 * It never throws and returns nothing, so it can never delay or block the wipe; without an answer the
 * server still locks on its own timer.
 */
export function lockSession() {
  try {
    if (typeof fetch !== "function") return;
    fetch("/api/auth/lock", {
      method: "POST", headers: { "X-Kassensturz": "1" }, credentials: "same-origin", cache: "no-store", keepalive: true,
    }).then(() => {}, () => {});
  } catch {
    /* best effort: the wipe goes on regardless */
  }
}

/**
 * „Abmelden": ends this session on the server, then wipes the device and reloads. If the Mac
 * cannot be reached, the device is wiped anyway and the lock screen says so (the session cookie
 * can only be removed by the server). Never needs step-up. Resolves only if nothing happened.
 */
export async function logout() {
  try {
    await api.post("/api/auth/logout", {}, { stepUp: false, events: false });
  } catch (error) {
    // Session already ended, blocked mode, any other answer: this device is wiped all the same.
    if (error instanceof ApiError && error.status === 0) {
      await wipeDevice({ reload: false });
      emit("locked", { detail: "Abmelden hat nicht geklappt, weil Kassensturz gerade nicht erreichbar ist. Diese Anzeige ist gelöscht und gesperrt – melde dich ab, sobald dein Mac wieder erreichbar ist." });
      return never();
    }
    await wipeDevice();
  }
  return never();
}

/** „Überall abmelden": every session and push device ends; rotateWallet (default true) renews the Apple-Pay link. */
export function logoutEverywhere({ rotateWallet = true } = {}) {
  return api.post("/api/logout-everywhere", { rotate_wallet: Boolean(rotateWallet) }, { stepUp: false });
}

/** „Abmelden" for one session of the session list; ending this browser's own session wipes the device. */
export function endSession(id) {
  if (!/^[0-9a-f]{16}$/.test(String(id))) return Promise.reject(new ApiError("Sitzung nicht gefunden.", 404, {}));
  return api.del(`/api/sessions/${id}`, { stepUp: false });
}

/**
 * Notfall-Sperre (POST /api/emergency, no step-up). On success the device is wiped and the shell
 * shows the full-screen result with every step (and the bank password form if the bank step
 * failed); the returned promise never settles. Errors reject as usual.
 */
export function emergencyLock() {
  return api.post("/api/emergency", {}, { stepUp: false });
}
