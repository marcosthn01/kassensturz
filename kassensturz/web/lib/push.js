// Push notifications: subscribe this browser/phone to Kassensturz's notifications.

import { api } from "./api.js";

function keyBytes(base64url) {
  const padded = base64url.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - (base64url.length % 4)) % 4);
  return Uint8Array.from(atob(padded), (c) => c.charCodeAt(0));
}

/** "unsupported" | "needs-install" | "denied" | "off" | "on" */
export async function pushStatus() {
  const standaloneNeeded = /iphone|ipad/i.test(navigator.userAgent) && !window.matchMedia("(display-mode: standalone)").matches;
  if (!("serviceWorker" in navigator) || !("PushManager" in window) || !window.isSecureContext) {
    return standaloneNeeded || !window.isSecureContext ? "needs-install" : "unsupported";
  }
  if (Notification.permission === "denied") return "denied";
  const registration = await navigator.serviceWorker.getRegistration();
  const subscription = registration && (await registration.pushManager.getSubscription());
  return subscription ? "on" : "off";
}

/** Browser errors come in English; say in German what went wrong. */
function germanError(error) {
  const text = String(error?.message || error || "");
  if (/permission|denied|not allowed|NotAllowed/i.test(text)) return new Error("Der Browser hat Mitteilungen nicht zugelassen. Prüfe die Mitteilungs-Einstellungen für diese Seite.");
  if (/push service|registration failed|AbortError|network/i.test(text)) return new Error("Der Push-Dienst des Browsers ist gerade nicht erreichbar. Bitte später noch einmal versuchen.");
  if (/applicationServerKey|InvalidAccessError/i.test(text)) return new Error("Der Schlüssel für Mitteilungen passt nicht. Bitte Mitteilungen aus- und wieder einschalten.");
  return error instanceof Error && /[äöüß]|Bitte|nicht/.test(text) ? error : new Error("Mitteilungen ließen sich nicht einschalten.");
}

export async function enablePush() {
  try {
    await subscribeThisDevice();
  } catch (error) {
    throw germanError(error);
  }
}

async function subscribeThisDevice() {
  const state = await api.get("/api/push");
  if (!state.available) throw new Error("Auf dem Server fehlt das Paket für Mitteilungen (pywebpush).");
  const permission = await Notification.requestPermission();
  if (permission !== "granted") throw new Error("Mitteilungen wurden nicht erlaubt.");
  const registration = await navigator.serviceWorker.register("sw.js");
  await navigator.serviceWorker.ready;
  const subscription = await registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(state.public_key) });
  const label = /iphone/i.test(navigator.userAgent) ? "iPhone" : /android/i.test(navigator.userAgent) ? "Android" : "Browser";
  await api.post("/api/push/subscribe", { subscription: subscription.toJSON(), label });
}

export async function disablePush() {
  const registration = await navigator.serviceWorker.getRegistration();
  const subscription = registration && (await registration.pushManager.getSubscription());
  if (subscription) {
    await api.post("/api/push/unsubscribe", { endpoint: subscription.endpoint });
    await subscription.unsubscribe();
  }
}

export const PUSH_HELP = {
  "needs-install": "Auf dem iPhone gehen Mitteilungen nur, wenn Kassensturz über https geöffnet (z. B. Tailscale) und zum Home-Bildschirm hinzugefügt ist.",
  unsupported: "Dieser Browser kann keine Mitteilungen empfangen.",
  denied: "Mitteilungen sind für diese Seite blockiert. Du kannst sie in den Browser-Einstellungen wieder erlauben.",
};
