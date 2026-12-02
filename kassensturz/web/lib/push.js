// Push notifications on this device (api-contract §3.17, security-model §3.11).
// - Permission is asked only from a button (enablePush must run inside a tap handler).
// - enablePush() always removes an old subscription first; adding a device needs step-up, which
//   lib/api.js asks for by itself (and retries once). Cancelled → the new browser subscription is
//   removed again, so nothing half-finished stays behind.
// - checkPushSubscription() runs on every app start after login/unlock: a subscription the server
//   does not know for this session, or one made for another public key, is unsubscribed.
// - The service worker shows only its own fixed texts (sw.js), never text from a push.

import { api, ApiError } from "./api.js";

const SW_PATH = "/sw.js";
const DEVICE_ID = /^[0-9a-f]{12}$/;

// W06: the subscription of this device did not survive a new login (checkPushSubscription removed it)
// while the browser still allows Mitteilungen. In memory only (no storage): the Übersicht and the
// Mitteilungen page offer „Wieder einschalten" until it is on again or the page reloads.
let removedAfterLogin = false;

/** app.js: checkPushSubscription() answered "removed" and the permission is still "granted". */
export function markPushRemoved() {
  removedAfterLogin = true;
}

/** Whether to show „Mitteilungen sind nach der neuen Anmeldung aus" with „Wieder einschalten". */
export function pushNeedsReenable() {
  return removedAfterLogin && typeof Notification !== "undefined" && Notification.permission === "granted";
}

export const PUSH_REENABLE_TEXT = "Mitteilungen sind nach der neuen Anmeldung aus";

/** iPhone, iPad (also with a Mac user agent) or the home-screen app: the settings live in iOS. */
export function isIOS() {
  if (typeof navigator === "undefined") return false;
  const ua = navigator.userAgent || "";
  if (/iphone|ipad|ipod/i.test(ua)) return true;
  if (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1) return true;
  const standalone = typeof window !== "undefined" && window.matchMedia?.("(display-mode: standalone)").matches;
  return Boolean(standalone && navigator.standalone === true);
}

function keyBytes(base64url) {
  const text = String(base64url || "");
  const padded = text.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (text.length % 4)) % 4);
  return Uint8Array.from(atob(padded), (c) => c.charCodeAt(0));
}

function sameKey(buffer, base64url) {
  if (!buffer || !base64url) return false;
  let expected;
  try {
    expected = keyBytes(base64url);
  } catch {
    return false;
  }
  const actual = new Uint8Array(buffer instanceof ArrayBuffer ? buffer : buffer.buffer || buffer);
  if (actual.length !== expected.length) return false;
  return actual.every((byte, i) => byte === expected[i]);
}

function supported() {
  return typeof navigator !== "undefined" && "serviceWorker" in navigator && typeof window !== "undefined" && "PushManager" in window && window.isSecureContext;
}

/** Our own service worker registration (scope "/", script "/sw.js"), registering it if needed. */
async function ownRegistration() {
  const origin = location.origin;
  const existing = await navigator.serviceWorker.getRegistration("/");
  const script = existing && (existing.active || existing.waiting || existing.installing)?.scriptURL;
  if (existing && existing.scope === `${origin}/` && script === `${origin}${SW_PATH}`) return existing;
  await navigator.serviceWorker.register(SW_PATH, { scope: "/", updateViaCache: "none" });
  return navigator.serviceWorker.ready;
}

/** "unsupported" | "needs-install" | "denied" | "off" | "on" */
export async function pushStatus() {
  const standaloneNeeded = /iphone|ipad/i.test(navigator.userAgent) && !window.matchMedia("(display-mode: standalone)").matches;
  if (!supported()) return standaloneNeeded || !window.isSecureContext ? "needs-install" : "unsupported";
  if (typeof Notification !== "undefined" && Notification.permission === "denied") return "denied";
  const registration = await navigator.serviceWorker.getRegistration("/");
  const subscription = registration && (await registration.pushManager.getSubscription());
  return subscription ? "on" : "off";
}

/** Browser errors come in English; say in German what went wrong. API errors are German already. */
function germanError(error) {
  if (error instanceof ApiError) return error;
  const text = String(error?.message || error || "");
  if (/permission|denied|not allowed|NotAllowed/i.test(text)) return new Error("Der Browser hat Mitteilungen nicht zugelassen. Prüfe die Mitteilungs-Einstellungen für diese Seite.");
  if (/push service|registration failed|AbortError|network/i.test(text)) return new Error("Der Push-Dienst des Browsers ist gerade nicht erreichbar. Bitte später noch einmal versuchen.");
  if (/applicationServerKey|InvalidAccessError/i.test(text)) return new Error("Der Schlüssel für Mitteilungen passt nicht. Bitte Mitteilungen aus- und wieder einschalten.");
  return /[äöüß]|Bitte|nicht/.test(text) ? new Error(text) : new Error("Mitteilungen ließen sich nicht einschalten.");
}

function deviceLabel() {
  const ua = navigator.userAgent || "";
  if (/iphone/i.test(ua)) return "iPhone";
  if (/ipad/i.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) return "iPad";
  if (/android/i.test(ua)) return "Android";
  if (/Macintosh/.test(ua)) return "Mac";
  return "Browser";
}

/**
 * Switch Mitteilungen on for this device. Call it directly from a tap. Throws an Error with a
 * German message (or an ApiError; `cancelled` when the person closed the password sheet).
 */
export async function enablePush() {
  try {
    if (!supported()) throw new Error("Dieses Gerät kann hier keine Mitteilungen empfangen.");
    const permission = Notification.permission === "granted" ? "granted" : await Notification.requestPermission();
    if (permission !== "granted") throw new Error("Mitteilungen wurden nicht erlaubt.");
    const state = await api.get("/api/push");
    if (!state?.available) throw new Error("Mitteilungen gehen mit diesem Kassensturz nicht.");
    if (!state.public_key) throw new Error("Bitte melde dich einmal neu an, dann lassen sich Mitteilungen einschalten.");
    const registration = await ownRegistration();
    const old = await registration.pushManager.getSubscription();
    if (old) {
      await api.post("/api/push/unsubscribe", { endpoint: old.endpoint }).catch(() => {});
      await old.unsubscribe().catch(() => {});
    }
    const subscription = await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(state.public_key) });
    try {
      await api.post("/api/push/subscribe", { subscription: subscription.toJSON(), label: deviceLabel() },
        { confirmText: "Neue Geräte für Mitteilungen bestätigst du mit deinem Passwort." });
    } catch (error) {
      await subscription.unsubscribe().catch(() => {});
      throw error;
    }
    removedAfterLogin = false;
  } catch (error) {
    throw germanError(error);
  }
}

/** Switch Mitteilungen off for this device (server and browser). */
export async function disablePush() {
  if (!supported()) return;
  const registration = await navigator.serviceWorker.getRegistration("/");
  const subscription = registration && (await registration.pushManager.getSubscription());
  if (subscription) {
    await api.post("/api/push/unsubscribe", { endpoint: subscription.endpoint }).catch(() => {});
    await subscription.unsubscribe();
  }
}

/**
 * On every app start after login or unlock (app.js calls it): drop a stale subscription. Returns
 * "none" | "ok" | "removed" | "unknown" (server not reachable: nothing changed).
 */
export async function checkPushSubscription() {
  if (!supported()) return "none";
  const registration = await navigator.serviceWorker.getRegistration("/");
  const subscription = registration && (await registration.pushManager.getSubscription());
  if (!subscription) return "none";
  let answer;
  try {
    answer = await api.post("/api/push/check", { endpoint: subscription.endpoint }, { passive: true, stepUp: false });
  } catch {
    return "unknown";
  }
  const key = subscription.options && subscription.options.applicationServerKey;
  if (answer && answer.known === true && sameKey(key, answer.public_key)) return "ok";
  if (answer && answer.known === true) await api.post("/api/push/unsubscribe", { endpoint: subscription.endpoint }, { passive: true }).catch(() => {});
  await subscription.unsubscribe().catch(() => {});
  return "removed";
}

/** GET /api/push: {available, public_key, amounts, devices: [{id, label, created, host, confirmed, current}]}. */
export function pushDevices() {
  return api.get("/api/push");
}

/** „Bestätigen": this device may show amounts. Step-up is asked for by lib/api.js. */
export function confirmPushDevice(id) {
  if (!DEVICE_ID.test(String(id))) return Promise.reject(new ApiError("Gerät nicht gefunden.", 404, {}));
  return api.post(`/api/push/devices/${id}/confirm`, {}, { confirmText: "Beträge zeigst du nur auf Geräten, die du mit deinem Passwort bestätigst." });
}

/** „Entfernen" (no step-up). */
export function removePushDevice(id) {
  if (!DEVICE_ID.test(String(id))) return Promise.reject(new ApiError("Gerät nicht gefunden.", 404, {}));
  return api.del(`/api/push/devices/${id}`);
}

/** „Probe-Mitteilung senden" → {sent}. */
export function sendTestPush() {
  return api.post("/api/push/test");
}

const DENIED_IOS = "Mitteilungen sind für Kassensturz ausgeschaltet. Erlauben kannst du sie in den iPhone-Einstellungen: Mitteilungen › Kassensturz › Mitteilungen erlauben.";
const DENIED_BROWSER = "Mitteilungen sind für diese Seite blockiert. Du kannst sie in den Browser-Einstellungen wieder erlauben.";

/** The three steps in the iPhone settings (the „So geht’s" sheet of the Übersicht). */
export const IOS_ALLOW_STEPS = Object.freeze(["Öffne die Einstellungen deines iPhones.", "Tippe auf Mitteilungen und dann auf Kassensturz.", "Schalte „Mitteilungen erlauben“ ein."]);

export const PUSH_HELP = {
  "needs-install": "Auf dem iPhone gehen Mitteilungen nur, wenn Kassensturz zum Home-Bildschirm hinzugefügt ist und von dort geöffnet wird.",
  unsupported: "Dieser Browser kann keine Mitteilungen empfangen.",
  /** On iOS the switch lives in the iPhone settings, elsewhere in the browser's (W06). */
  get denied() {
    return isIOS() ? DENIED_IOS : DENIED_BROWSER;
  },
};
