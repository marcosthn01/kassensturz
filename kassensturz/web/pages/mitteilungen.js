// Einstellungen › Mitteilungen `#/einstellungen/mitteilungen` (design-spec §5.13; security-model §3.11, §3.21;
// api-contract §3.16, §3.17, §4).
//
// - This device: the switch calls enablePush()/disablePush() directly from the tap (permission first;
//   adding a device needs step-up, which lib/api.js asks for and retries once; a cancelled step-up
//   removes the new browser subscription again).
// - The 16 switchable kinds as switches, one PATCH {push_types: {kind: bool}} per tap. The security
//   kinds (bank consent, unknown creditor, failed logins …) cannot be switched off; the page says so.
// - „Beträge in Mitteilungen zeigen" defaults to off; switching it on needs step-up. Only devices
//   confirmed here (step-up) ever get an amount. The service worker shows only its own fixed texts.
// - Kontowecker for all Alltagskonten.

import { api } from "../lib/api.js";
import { $, actionSheet, amountInput, busy, chips, group, hold, html, icon, iconTile, mount, on, row, sheet, showError, switchRow, tag, toast } from "../lib/dom.js";
import { agoShort, eurWhole, parseEuro } from "../lib/format.js";
import { showHomeScreenHelp } from "../lib/onboarding.js";
import {
  confirmPushDevice, disablePush, enablePush, PUSH_HELP, PUSH_REENABLE_TEXT, pushDevices, pushNeedsReenable, pushStatus, removePushDevice, sendTestPush,
} from "../lib/push.js";
import { block, foot, head, header } from "./mehr.js";

export const css = "mehr";
export const shell = 2;

const MAX_CENTS = 100_000_000_00;
const DEVICE_ID = /^[0-9a-f]{12}$/;
const list = (value) => (Array.isArray(value) ? value : []);
const text = (value) => (typeof value === "string" ? value : "");
const count = (n) => Number(n).toLocaleString("de-DE");
let seq = 0;

// The 16 switchable kinds in the order and grouping of design-spec §5.13 / api-contract §4.
const KINDS = [
  ["Kontostand & Gehalt", [
    ["salary", "Gehalt ist da", "Sobald dein Gehalt eingegangen ist."],
    ["salary_missing", "Gehalt fehlt noch", "Wenn dein Gehalt später kommt als sonst."],
    ["forecast", "Es wird knapp", "Wenn das Geld bis zum Gehalt nicht reicht."],
    ["overdrawn", "Konto im Minus", "Wenn ein Alltagskonto ins Minus rutscht."],
    ["low_balance", "Kontowecker", "Wenn ein Konto unter deine Grenze fällt."],
    ["unusual", "Größere Ausgabe", "Bei einer Ausgabe, die deutlich größer ist als üblich."],
    ["duplicate", "Doppelt abgebucht", "Wenn derselbe Betrag zweimal abgebucht wurde."],
    ["refund", "Geld zurück", "Wenn eine Erstattung eingeht."],
  ]],
  ["Verträge", [
    ["contract_new", "Neuer Vertrag", "Wenn Kassensturz eine neue regelmäßige Zahlung erkennt."],
    ["price", "Teurer geworden", "Wenn ein Vertrag mehr kostet als bisher."],
    ["overdue", "Nicht abgebucht", "Wenn eine erwartete Zahlung ausbleibt."],
    ["notice", "Kündigungsfrist", "Kurz bevor du spätestens kündigen musst."],
  ]],
  ["Rückblicke & Ziele", [
    ["review", "Monatsrückblick", "Zu Beginn jedes Gehaltsmonats."],
    ["weekend", "Fürs Wochenende", "Freitags: wie viel fürs Wochenende frei ist."],
    ["budget", "Budgets", "Wenn ein Budget überschritten ist."],
    ["goal", "Sparziel erreicht", "Wenn du ein Sparziel erreicht hast."],
  ]],
];
const KIND_SET = new Set(KINDS.flatMap(([, rows]) => rows.map(([kind]) => kind)));
// The security kinds: always on, because they protect (security-model §3.11). Shown, never switchable (W21);
// each says in one line when it comes (D11), like the switchable kinds above them.
const ALWAYS_ON = [
  ["Bankfreigabe läuft ab", "Bevor dein Lesezugang bei der Bank endet."],
  ["Unbekannte Lastschrift", "Jemand bucht zum ersten Mal per Lastschrift bei dir ab."],
  ["Mini-Überweisung mit Text", "Jemand schickt dir Cent-Beträge mit einer Nachricht."],
  ["Viele Fehlversuche bei der Anmeldung", "Jemand hat oft ein falsches Passwort eingegeben."],
  ["Sicherheitsprüfung braucht dich", "Die Selbstprüfung auf deinem Mac hat etwas gefunden."],
  ["Neues Gerät für Mitteilungen", "Ein weiteres Gerät bekommt ab jetzt Mitteilungen."],
];
const HOSTS = [[/(^|\.)push\.apple\.com$/, "Apple"], [/(^|\.)googleapis\.com$/, "Google"], [/(^|\.)mozilla\.com$/, "Mozilla"], [/(^|\.)windows\.com$/, "Microsoft"]];
const hostName = (host) => HOSTS.find(([re]) => re.test(text(host)))?.[1] || "";
const isIOS = () => /iphone|ipad/i.test(navigator.userAgent || "") || (/Macintosh/.test(navigator.userAgent || "") && navigator.maxTouchPoints > 1);

export async function render(view, route, app) {
  view.classList.add("ms-page");
  const [settings, server, status] = await Promise.all([
    api.get("/api/settings"),
    pushDevices().catch(() => null),
    pushStatus().catch(() => "unsupported"),
  ]);
  const state = {
    status,
    server,
    types: settings?.push_types && typeof settings.push_types === "object" ? { ...settings.push_types } : {},
    amounts: settings?.push_details === true,
    lowBalance: Number.isInteger(settings?.low_balance_cents) && settings.low_balance_cents > 0 ? settings.low_balance_cents : null,
  };

  // Header once (the shell watches its sentinel); the device part repaints after changes.
  mount(view, html`
    ${header(route, "Mitteilungen", "Kassensturz sagt dir Bescheid, wenn etwas Wichtiges passiert – auf dem Sperrbildschirm nur mit festen Texten.")}
    <div data-ms-device></div>
    <div class="ms-kinds" data-ms-kinds>
      <p class="section-foot ms-kinds-note" data-ms-kinds-note hidden>Gilt, sobald Mitteilungen auf diesem Gerät an sind.</p>
      ${KINDS.map(([title, rows], index) => block(title, rows.map(([kind, label, sample]) => kindRow(kind, label, sample, state.types[kind] === true)),
        index === KINDS.length - 1 ? { footer: "Gilt für alle Geräte, auf denen Mitteilungen an sind." } : {}))}
      ${block("Immer an", ALWAYS_ON.map(([label, sample]) => html`<div class="item no-lead ms-always"><span class="body"><span class="title">${label}</span><span class="meta wrap ms-sample-line">${sample}</span></span>
        <span class="value ms-always-on">Immer an</span></div>`),
        { footer: "Diese Mitteilungen schützen dich. Deshalb lassen sie sich nicht ausschalten.", cls: "ms-always-block" })}
    </div>
    <div data-ms-alarm></div>
    <div data-ms-privacy></div>
    ${foot("Höchstens 3 Mitteilungen auf einmal. Alle Hinweise siehst du auch in der Übersicht.", "ms-footer-left")}`);

  const deviceSlot = $("[data-ms-device]", view);
  const kindsBox = $("[data-ms-kinds]", view);
  const alarmSlot = $("[data-ms-alarm]", view);
  const privacySlot = $("[data-ms-privacy]", view);

  const paintDevice = () => {
    const available = state.server ? state.server.available === true : true;
    const canSwitch = available && (state.status === "on" || state.status === "off");
    let help;
    if (!available) help = "Mitteilungen gehen mit diesem Kassensturz nicht.";
    else if (state.status === "on") help = "Dieses Gerät bekommt Mitteilungen. Sie zeigen nur feste Texte wie „Neuer Hinweis“ – nie Namen oder Buchungstexte.";
    else if (state.status === "off") help = "Einschalten bestätigst du mit deinem Passwort. Du kannst sie jederzeit wieder ausschalten.";
    else help = PUSH_HELP[state.status] || PUSH_HELP.unsupported;
    const rows = [switchRow({ name: "ms-push", label: "Mitteilungen auf diesem Gerät", checked: state.status === "on", disabled: !canSwitch })];
    if (state.status === "needs-install") rows.push(row({ lead: iconTile("share"), title: "So geht’s", action: "ms-homescreen", kind: "setting" }));
    if (state.status === "on") rows.push(row({ title: "Probe-Mitteilung senden", action: "ms-test", kind: "setting", cls: "ms-tint" }));
    // After a new login the old subscription went away: the same sentence as on the Übersicht (W06).
    const again = pushNeedsReenable() && state.status !== "on"
      ? html`<p class="callout ms-push-again" role="status">${icon("bell")}<span>${PUSH_REENABLE_TEXT}. Schalte sie hier wieder ein.</span></p>` : "";
    mount(deviceSlot, html`<div class="ms-block">${head("Dieses Gerät")}${again}${group(rows, { footer: help })}
      ${isIOS() || state.status === "needs-install" ? foot("Tipp fürs iPhone: Einstellungen › Mitteilungen › Kassensturz › Vorschauen zeigen: „Wenn entsperrt“. Dann sieht auf dem gesperrten Bildschirm niemand etwas.", "ms-foot-more") : ""}</div>`);
    paintKinds();
  };

  // While this device gets no Mitteilungen, the kinds are shown dimmed and cannot be switched (W38, like iOS).
  const paintKinds = () => {
    const off = state.status !== "on";
    kindsBox.classList.toggle("is-off", off);
    $("[data-ms-kinds-note]", kindsBox).hidden = !off;
    kindsBox.querySelectorAll("input[data-kind]").forEach((input) => {
      input.disabled = off;
      input.closest(".item")?.setAttribute("aria-disabled", off ? "true" : "false");
    });
  };

  const paintAlarm = () => mount(alarmSlot, block("Kontowecker", [
    // No icon tile: no other row on this page has one (D11).
    row({ title: "Warnen unter", value: state.lowBalance ? eurWhole(state.lowBalance) : "Aus", action: "ms-alarm", kind: "setting" }),
  ], { footer: "Gilt für alle Alltagskonten. Einzelne Konten stellst du im Konto ein." }));

  const paintPrivacy = () => {
    const devices = list(state.server?.devices).filter((d) => d && DEVICE_ID.test(String(d.id)));
    const deviceRows = devices.map((d) => {
      const via = hostName(d.host);
      const meta = [d.current === true ? "Dieses Gerät" : "", d.created ? `angemeldet ${agoShort(d.created)}` : "", via ? `über ${via}` : ""].filter(Boolean).join(" · ");
      return row({
        title: text(d.label) || "Gerät",
        meta,
        end: d.confirmed === true ? tag("good", "bestätigt") : tag("neutral", "unbestätigt", "clock"),
        action: "ms-device",
        data: { id: d.id },
        cls: "ms-device",
      });
    });
    mount(privacySlot, html`
      ${block("Beträge", [switchRow({ name: "ms-amounts", label: "Beträge in Mitteilungen zeigen", checked: state.amounts })],
        { footer: "Aus: Mitteilungen nennen nie einen Betrag. An: nur auf Geräten, die du unten bestätigt hast. Einschalten bestätigst du mit deinem Passwort." })}
      ${block("Geräte für Mitteilungen", deviceRows.length ? deviceRows : [html`<div class="item no-lead"><span class="body"><span class="meta">Noch kein Gerät angemeldet.</span></span></div>`],
        { footer: "Ein neues Gerät zeigt keine Beträge, bis du es hier bestätigst. Kommt ein Gerät dazu, bekommen alle anderen die Mitteilung „Neues Gerät für Mitteilungen angemeldet“." })}`);
  };

  const reloadDevices = async () => {
    const [next, nextStatus] = await Promise.all([pushDevices().catch(() => state.server), pushStatus().catch(() => state.status)]);
    state.server = next;
    state.status = nextStatus;
    if (!view.isConnected) return;
    paintDevice();
    paintPrivacy();
  };

  paintDevice();
  paintAlarm();
  paintPrivacy();

  // This device: enablePush() must be the first thing the tap does (permission prompt).
  on(view, "change", "input[name=ms-push]", (_event, input) => {
    const wanted = input.checked;
    const work = wanted ? enablePush() : disablePush();
    hold(input);
    work.then(() => {
      toast(wanted ? "Mitteilungen sind auf diesem Gerät an." : "Mitteilungen sind auf diesem Gerät aus.");
    }, (error) => {
      if (!error?.cancelled) showError(error);
    }).finally(async () => {
      const focused = document.activeElement === input;
      await reloadDevices();
      // The device block is drawn again: the focus goes back to its switch (W10).
      if (focused || document.activeElement === document.body) $("input[name=ms-push]", view)?.focus({ preventScroll: true });
    });
  });
  on(view, "click", "[data-action=ms-homescreen]", () => showHomeScreenHelp());
  on(view, "click", "[data-action=ms-test]", (_event, button) => busy(button, async () => {
    try {
      const result = await sendTestPush();
      const sent = Number(result?.sent) || 0;
      toast(sent > 1 ? `Probe-Mitteilung an ${count(sent)} Geräte gesendet.` : "Probe-Mitteilung gesendet.");
    } catch (error) {
      if (!error?.cancelled) showError(error);
    }
  }));

  // One kind per tap; the server merges.
  on(view, "change", "input[data-kind]", async (_event, input) => {
    const kind = input.dataset.kind;
    if (!KIND_SET.has(kind)) return;
    const value = input.checked;
    const release = hold(input);
    try {
      await api.patch("/api/settings", { push_types: { [kind]: value } });
      state.types[kind] = value;
    } catch (error) {
      input.checked = !value;
      if (!error?.cancelled) showError(error);
    } finally {
      release();
      input.disabled = state.status !== "on";
    }
  });

  // Amounts: on needs step-up (lib/api.js asks); off never does.
  on(view, "change", "input[name=ms-amounts]", async (_event, input) => {
    const value = input.checked;
    const release = hold(input);
    try {
      await api.patch("/api/settings", { push_details: value }, { confirmText: "Beträge auf dem Sperrbildschirm bestätigst du mit deinem Passwort." });
      state.amounts = value;
      toast(value ? "Bestätigte Geräte zeigen jetzt Beträge." : "Mitteilungen zeigen keine Beträge mehr.");
    } catch (error) {
      input.checked = !value;
      if (!error?.cancelled) showError(error);
    } finally {
      release();
    }
  });

  on(view, "click", "[data-action=ms-device]", async (_event, button) => {
    const device = list(state.server?.devices).find((d) => String(d?.id) === button.dataset.id);
    if (!device || !DEVICE_ID.test(String(device.id))) return;
    const actions = [];
    if (device.confirmed !== true) actions.push({ label: "Bestätigen", value: "confirm", bold: true });
    actions.push({ label: "Entfernen", value: "remove", danger: true });
    const answer = await actionSheet({
      title: text(device.label) || "Gerät",
      message: device.confirmed === true
        ? "Dieses Gerät darf Beträge zeigen, wenn du sie eingeschaltet hast."
        : "Bestätigen heißt: Dieses Gerät darf Beträge zeigen, wenn du sie eingeschaltet hast. Du bestätigst mit deinem Passwort.",
      actions,
    });
    if (answer === "confirm") {
      try {
        await confirmPushDevice(device.id);
        toast("Gerät bestätigt.");
      } catch (error) {
        if (!error?.cancelled) showError(error);
      }
    } else if (answer === "remove") {
      try {
        if (device.current === true) await disablePush(); // server and this browser
        else await removePushDevice(device.id);
        toast("Gerät entfernt.");
      } catch (error) {
        if (!error?.cancelled) showError(error);
      }
    } else return;
    reloadDevices();
  });

  on(view, "click", "[data-action=ms-alarm]", () => alarmSheet(state.lowBalance, async (value) => {
    try {
      await api.patch("/api/settings", { low_balance_cents: value });
    } catch (error) {
      if (!error?.cancelled) showError(error);
      return false;
    }
    state.lowBalance = value;
    if (view.isConnected) {
      paintAlarm();
      $("[data-action=ms-alarm]", view)?.focus({ preventScroll: true });
    }
    toast(value ? `Kontowecker: unter ${eurWhole(value)}.` : "Kontowecker aus.");
    return true;
  }));
  return null;
}

function kindRow(kind, label, sample, checked) {
  return html`<label class="item switch-row no-lead ms-kind"><span class="body"><span class="title">${label}</span><span class="meta wrap ms-sample-line">${sample}</span></span>
    <input type="checkbox" role="switch" class="switch" data-kind="${kind}" ${checked ? "checked" : ""}></label>`;
}

/** Kontowecker for all Alltagskonten: amount, presets, switch. onSave(cents | null) → Promise<boolean>. */
function alarmSheet(current, onSave) {
  const uid = ++seq;
  const presets = [10000, 20000, 50000];
  const s = sheet("Kontowecker", html`<form class="ms-form" data-ms-alarm novalidate>
      ${group([switchRow({ name: "on", label: "Kontowecker an", checked: Boolean(current) })])}
      <div class="ms-alarm-fields" data-fields ${current ? "" : "hidden"}>
        <p class="ms-label ms-center" aria-hidden="true">Warnen unter</p>
        <div class="ms-amount">${amountInput("amount", current, { label: "Warnen unter", placeholder: "0 €" })}</div>
        <p class="field-error ms-center" id="ms-alarm-err-${uid}" data-err hidden>${icon("exclamation-circle", { size: 13 })}<span>Bitte einen Betrag über 0 € eingeben, z. B. 200.</span></p>
        <div class="ms-presets">${chips(presets.map((value) => ({ value, label: eurWhole(value), active: current === value })), { name: `ms-preset-${uid}`, radio: true, label: "Vorschläge" })}</div>
      </div>
      <p class="section-foot">Kassensturz sagt dir Bescheid, sobald eines deiner Alltagskonten darunter fällt.</p>
    </form>`, {
    detent: "auto",
    lead: { label: "Abbrechen" },
    trail: { label: "Sichern", strong: true, action: () => save() },
  });
  const form = $("[data-ms-alarm]", s.element);
  const toggle = $("input[name=on]", form);
  const fields = $("[data-fields]", form);
  const input = $("input[name=amount]", form);
  const err = $("[data-err]", form);
  const chipBox = $(`[data-chips="ms-preset-${uid}"]`, form);
  const saveButton = $("[data-sheet-trail]", s.element);
  input.setAttribute("aria-describedby", `ms-alarm-err-${uid}`);
  let saving = false;

  const format = (cents) => {
    input.value = (Math.abs(cents) / 100).toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  };
  const cents = () => {
    const value = parseEuro(input.value);
    return value && value > 0 && value <= MAX_CENTS ? value : null;
  };
  const showErr = (show) => {
    err.hidden = !show;
    if (show) input.setAttribute("aria-invalid", "true");
    else input.removeAttribute("aria-invalid");
  };
  // A radio group without a checked chip must still be reachable with Tab.
  const syncChips = () => {
    const value = parseEuro(input.value);
    const radios = [...chipBox.querySelectorAll('[role="radio"]')];
    radios.forEach((chip) => {
      const active = Number(chip.dataset.value) === value;
      chip.setAttribute("aria-checked", active ? "true" : "false");
      chip.tabIndex = active ? 0 : -1;
    });
    if (!radios.some((chip) => chip.tabIndex === 0) && radios[0]) radios[0].tabIndex = 0;
  };
  syncChips();
  form.addEventListener("submit", (event) => event.preventDefault());
  toggle.addEventListener("change", () => {
    fields.hidden = !toggle.checked;
    if (!toggle.checked) showErr(false);
    s.markDirty();
  });
  input.addEventListener("input", () => {
    if (cents()) showErr(false);
    syncChips();
  });
  input.addEventListener("blur", () => {
    const value = parseEuro(input.value);
    if (value !== null && input.value.trim()) format(value);
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      save();
    }
  });
  chipBox.addEventListener("change", (event) => {
    const value = Number(event.detail?.value);
    if (!presets.includes(value)) return;
    format(value);
    showErr(false);
    s.markDirty();
  });

  async function save() {
    if (saving) return;
    let value = null;
    if (toggle.checked) {
      value = cents();
      if (!value) {
        showErr(true);
        input.focus();
        return;
      }
    }
    if (value === (current || null)) {
      s.markClean();
      s.close();
      return;
    }
    saving = true;
    const ok = await busy(saveButton, () => onSave(value));
    saving = false;
    if (ok) {
      s.markClean();
      s.close();
    }
  }
}
