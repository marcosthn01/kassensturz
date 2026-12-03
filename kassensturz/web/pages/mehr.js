// Einstellungen `#/einstellungen` and its sub-pages (design-spec §2.6, §5.13; security-model §3.6–§3.18,
// §3.21; api-contract §3.1, §3.3, §3.13–§3.16, §3.19). Mitteilungen live in pages/mitteilungen.js,
// Apple Pay and the Bankverbindungen in pages/verbindungen.js.
//
// Read-only and fail-closed by construction:
// - No field for a password, PIN, key, IBAN or mail credential anywhere. Changing the password,
//   automatic unlocking, exports, backups, devices and lifting the Notfall-Sperre exist only as text
//   with the Terminal command („Am Mac im Terminal eingeben"), never as a button that runs anything.
// - No export, no backup download: only GET /api/backup/status (security-model §3.13).
// - The self-check is shown as the server reports it; anything that is not exactly „ok" counts as a
//   finding, and an unreadable report never reads „Alles in Ordnung". Nothing here dismisses it.
// - Third-party text (account names from the bank, rule texts from bookings, file names) is always
//   rendered escaped through html`` and only in its own row, never inside a sentence.
// - Step-up and the vault password are asked for by lib/api.js; protective actions (Abmelden,
//   Überall abmelden, Notfall-Sperre) use the helpers of lib/api.js, which wipe the device.

import { emergencyStepItems, setTheme, THEME_LABELS, themeValue } from "../app.js";
import { api, ApiError, emergencyLock, endSession, logout, logoutEverywhere, qs } from "../lib/api.js";
import {
  $, actionSheet, avatar, busy, CHEVRON, chips, copyText, disclosure, emptyState, GLYPH, group, hold, html, icon, iconTile, menu, mount, on,
  pageHeader, raw, row, segmented, sheet, showError, skeleton, statusDot, submitState, switchRow, tag, toast,
} from "../lib/dom.js";
import { ACCOUNT_TYPES, agoShort, centsToInput, dateShortDE, eur, isoDate, maskIban, parseEuro, timeHM } from "../lib/format.js";
import { showWelcome } from "../lib/onboarding.js";
import { pushStatus } from "../lib/push.js";
import { categories as loadCategories, commandBlock, invalidateCaches, macCommand, macHelpButton, pickCategory } from "../lib/shared.js";

export const css = "mehr";
export const shell = 2;

const ID = /^\d{1,9}$/;
const SESSION_ID = /^[0-9a-f]{16}$/;
const MAX_CENTS = 100_000_000_00;
const MAX_UPLOAD = 20 * 1024 * 1024;
const list = (value) => (Array.isArray(value) ? value : []);
const flag = (value) => value === true || value === 1;
const isCents = (value) => typeof value === "number" && Number.isFinite(value);
const text = (value) => (typeof value === "string" ? value : "");
const count = (n) => Number(n).toLocaleString("de-DE");
const plural = (n, one, many) => `${count(n)} ${n === 1 ? one : many}`;
let seq = 0;

const PAGES = {
  "": renderRoot,
  konten: renderKonten,
  kategorien: renderKategorien,
  import: renderImport,
  berechnung: renderBerechnung,
  angaben: renderAngaben,
  sicherheit: renderSicherheit,
  hilfe: renderHilfe,
};

export async function render(view, route, app) {
  const key = route.parts[0] === "einstellungen" ? route.parts[1] || "" : null;
  const page = key !== null && Object.prototype.hasOwnProperty.call(PAGES, key) ? PAGES[key] : null;
  view.classList.add("ms-page");
  if (!page) {
    mount(view, emptyState({ icon: "search", title: "Seite nicht gefunden", text: "Diese Einstellung gibt es nicht.", action: { label: "Zu den Einstellungen", href: "#/einstellungen" } }));
    return null;
  }
  mount(view, skeleton("list"));
  on(view, "click", "[data-ms-copy]", (_event, button) => copyText(button.dataset.msCopy || ""));
  try {
    return await page(view, route, app);
  } catch (error) {
    // QA-03: a section whose data did not load keeps its own header (‹ Einstellungen, or „Fertig" on the
    // root) and offers „Erneut versuchen" – never the shell's bare card without a way back.
    if (error?.cancelled || !view.isConnected) return null;
    console.warn(error);
    const reason = error instanceof ApiError && error.message ? error.message : "Bitte versuch es gleich noch einmal.";
    const title = SECTION_TITLES[key] || "Einstellungen";
    mount(view, html`${key ? header(route, title, "") : pageHeader({ title, modal: true })}
      <div class="card ms-error" role="alert"><p class="ms-error-title">${icon("exclamation-circle", { size: 20 })}<span>Diese Einstellungen konnten nicht geladen werden.</span></p>
        <p class="ms-error-text">${reason}</p>
        <button type="button" class="btn small" data-retry>${icon("refresh", { size: 16 })}Erneut versuchen</button></div>`);
    on(view, "click", "[data-retry]", (_event, button) => busy(button, () => app.refresh()));
    return null;
  }
}

const SECTION_TITLES = {
  "": "Einstellungen", konten: "Konten", kategorien: "Kategorien & Regeln", import: "Import & Export", berechnung: "Berechnung",
  angaben: "Angaben", sicherheit: "Sicherheit", hilfe: "So funktioniert Kassensturz",
};

// ---------------------------------------------------------------------------- shared pieces

function header(route, title, subtitle) {
  return pageHeader({ title, subtitle, back: route.parent || { label: "Einstellungen", href: "#/einstellungen" } });
}

function head(title) {
  return html`<h2 class="group-head"><span>${title}</span></h2>`;
}

/** One block: optional group head, the inset group, optional footer. */
function block(title, rows, { footer, cls = "" } = {}) {
  return html`<div class="ms-block ${cls}">${title ? head(title) : ""}${group(rows, { footer })}</div>`;
}

function foot(textValue, cls = "") {
  return html`<p class="section-foot ${cls}">${textValue}</p>`;
}

/** A row that opens a choice menu: value in --ink-2 and the up-down glyph (iOS menu row). */
function menuRow({ title, value, action, lead = null }) {
  return html`<button type="button" class="item setting ${lead ? "" : "no-lead"} ms-menu-row" data-action="${action}" aria-haspopup="menu" aria-expanded="false">
    ${lead || ""}<span class="body"><span class="title">${title}</span></span><span class="value">${value}</span>${icon("chevron-down", { size: 13, stroke: 2.4, cls: "ms-menu-chev" })}</button>`;
}

/** A Mac command inside a group: the shared block (lead decision 6); never a button that runs it. */
function cmdItem(command, lead, { help = true } = {}) {
  const markup = commandBlock(command, { lead, help });
  return markup ? html`<div class="item no-lead ms-cmd-item"><span class="body">${markup}</span></div>` : "";
}

/** Swap one row for a fresh one in place (no wrapper, so the group's separators stay) and keep the focus. */
function replaceRow(old, template) {
  const box = document.createElement("div");
  mount(box, template);
  const next = box.firstElementChild;
  if (!next || !old?.isConnected) return null;
  old.replaceWith(next);
  next.focus?.({ preventScroll: true });
  return next;
}

/** „1. Dez., 9:12 Uhr" (with the year when it is not this year) from a UTC timestamp. */
function whenText(isoUtc) {
  const textValue = String(isoUtc || "");
  const date = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(textValue) ? textValue : `${textValue}Z`);
  if (!textValue || Number.isNaN(date.getTime())) return "";
  return `${dateShortDE(isoDate(date))}, ${timeHM(date.toISOString())} Uhr`;
}

function errorText(error) {
  return error && typeof error.message === "string" && error.message ? error.message : "Das hat nicht geklappt. Bitte versuch es noch einmal.";
}

const ACCOUNT_GLYPH = { giro: "bank", credit: "card", savings: "piggy", depot: "trend", cash: "banknote", other: "wallet" };
const typeLabel = (type) => ACCOUNT_TYPES[type] || "Konto";

function periodValue(mode) {
  const m = String(mode || "");
  if (m === "calendar") return "Kalendermonat";
  const day = m.match(/^day:(\d{1,2})$/);
  if (day) return `Stichtag ${Number(day[1])}.`;
  return "Gehaltsmonat";
}

// Self-check (api-contract §3.19). Fail closed: an unknown status counts as „unknown", never as ok.
const CHECK_STATES = new Set(["ok", "warn", "fail", "unknown"]);
const validCheck = (c) => c && typeof c === "object" && typeof c.title === "string" && c.title;
const checkState = (c) => (CHECK_STATES.has(c.status) ? c.status : "unknown");

function checkSummary(status) {
  const checks = list(status?.checks).filter(validCheck);
  const fails = checks.filter((c) => checkState(c) === "fail");
  const looks = checks.filter((c) => checkState(c) === "warn" || checkState(c) === "unknown");
  const oks = checks.filter((c) => checkState(c) === "ok");
  return { checks, fails, looks, oks, readable: checks.length > 0 };
}

// ---------------------------------------------------------------------------- root

// The program version from GET /api/settings (read-only `version`, e.g. "1.0.0"); anything that does not
// look like a version is left out rather than shown.
const VERSION = /^\d{1,4}(?:\.\d{1,4}){0,3}(?:[-+][0-9A-Za-z.]{1,20})?$/;
const versionName = (settings) => (typeof settings?.version === "string" && VERSION.test(settings.version) ? `Kassensturz ${settings.version}` : "Kassensturz");

async function renderRoot(view, route, app) {
  const soft = () => null;
  const [accounts, connections, wallet, settings, security, push] = await Promise.all([
    api.get("/api/accounts").catch(soft),
    api.get("/api/connections").catch(soft),
    api.get("/api/wallet").catch(soft),
    api.get("/api/settings").catch(soft),
    api.get("/api/security/status").catch(soft),
    pushStatus().catch(() => "unsupported"),
  ]);
  const state = app.state || {};

  // Bankverbindungen: „{n} aktiv" or a tag when one needs the owner.
  let bankValue = "";
  let bankTag = "";
  if (Array.isArray(connections)) {
    const attention = connections.filter((c) => ["auth_needed", "error", "setup"].includes(c?.status_kind));
    if (attention.length) {
      const kinds = new Set(attention.map((c) => c.status_kind));
      const word = kinds.has("error") ? "Fehler" : kinds.has("auth_needed") ? "Freigabe nötig" : "Am Mac einrichten";
      bankTag = tag("warning", attention.length > 1 ? `${count(attention.length)} · ${word}` : word);
    } else bankValue = connections.length ? `${count(connections.length)} aktiv` : "Noch keine";
  }
  const accountValue = Array.isArray(accounts) ? count(accounts.filter((a) => !flag(a?.hidden)).length) : "";
  // OWN-02: without a link (a fresh install, or after it was revoked) Apple Pay is „Nicht eingerichtet".
  const walletValue = wallet && typeof wallet === "object" ? (wallet.has_link === true ? "An" : "Nicht eingerichtet") : "";
  const types = settings && settings.push_types && typeof settings.push_types === "object" ? Object.values(settings.push_types) : [];
  const pushValue = !settings ? "" : push === "on" ? `An · ${count(types.filter((v) => v === true).length)} von ${count(types.length)}` : "Aus";
  const owner = settings ? text(settings.owner_name) : "";

  let securityValue = "";
  let securityTag = "";
  if (security) {
    const s = checkSummary(security);
    if (!s.readable) securityTag = tag("warning", "unklar");
    else if (s.fails.length) securityTag = tag("critical", plural(s.fails.length, "Problem", "Probleme"));
    else if (s.looks.length) securityTag = tag("warning", `${count(s.looks.length)} zum Ansehen`);
    else securityValue = "In Ordnung";
  }

  mount(view, html`
    ${pageHeader({ title: "Einstellungen", modal: true, subtitle: "Was Kassensturz mitzählt, wann es sich meldet und wie es deine Daten schützt." })}
    ${block("Konten & Daten", [
      row({ lead: iconTile(GLYPH.connections), title: "Bankverbindungen", value: bankValue, end: bankTag || undefined, href: "#/konten/verbindungen", kind: "setting" }),
      row({ lead: iconTile("bank"), title: "Konten", value: accountValue, href: "#/einstellungen/konten", kind: "setting" }),
      row({ lead: iconTile(GLYPH.applePay), title: "Apple Pay", value: walletValue, href: "#/einstellungen/applepay", kind: "setting" }),
      row({ lead: iconTile("upload"), title: "Import & Export", href: "#/einstellungen/import", kind: "setting" }),
    ])}
    ${block("Auswertung", [
      row({ lead: iconTile("tag"), title: "Kategorien & Regeln", href: "#/einstellungen/kategorien", kind: "setting" }),
      row({ lead: iconTile("calendar"), title: "Berechnung", value: settings ? periodValue(settings.period_mode) : "", href: "#/einstellungen/berechnung", kind: "setting" }),
    ])}
    ${block("App", [
      row({ lead: iconTile("bell"), title: "Mitteilungen", value: pushValue, href: "#/einstellungen/mitteilungen", kind: "setting" }),
      menuRow({ lead: iconTile("sun"), title: "Darstellung", value: THEME_LABELS[themeValue()], action: "ms-theme" }),
      row({ lead: iconTile("shared"), title: "Angaben", value: owner, href: "#/einstellungen/angaben", kind: "setting" }),
    ])}
    ${block("", [
      row({ lead: iconTile("info"), title: "So funktioniert Kassensturz", href: "#/einstellungen/hilfe", kind: "setting" }),
    ])}
    ${block("", [
      row({ lead: iconTile("lock"), title: "Sicherheit", value: securityValue, end: securityTag || undefined, href: "#/einstellungen/sicherheit", kind: "setting" }),
    ], { footer: "Selbstprüfung, angemeldete Geräte und die Notfall-Sperre." })}
    <div class="ms-block">${group([
      state.demo ? row({ title: "Beispieldaten entfernen", action: "ms-demo-remove", kind: "danger", cls: "center" }) : "",
      row({ title: "Abmelden", action: "ms-logout", kind: "danger", cls: "center" }),
    ])}</div>
    ${foot(`${versionName(settings)} · Deine Daten liegen nur ${state.test_instance || security?.mode === "test-instance" ? "in dieser Testversion" : "auf deinem Mac"}. Die App lädt nichts von fremden Servern.`, "ms-footer ms-version")}`);

  // „Darstellung  Automatisch ⌄": one menu row like the sidebar's (W21).
  on(view, "click", "[data-action=ms-theme]", async (_event, button) => {
    const now = themeValue();
    const picked = await menu(button, Object.entries(THEME_LABELS).map(([value, label]) => ({ value, label, checked: value === now })), { label: "Darstellung" });
    if (picked === undefined || !view.isConnected) return;
    setTheme(picked);
    const value = button.querySelector(".value");
    if (value) value.textContent = THEME_LABELS[themeValue()];
  });

  on(view, "click", "[data-action=ms-logout]", async (_event, button) => {
    const ok = await actionSheet({
      title: "Abmelden?",
      message: "Kassensturz löscht dann alles, was es auf diesem Gerät gespeichert hat. Wieder hinein kommst du mit deinem Passwort.",
      actions: [{ label: "Abmelden", value: true, danger: true }],
    });
    if (ok !== true) return;
    button.disabled = true;
    await logout(); // wipes the device and reloads; settles only if nothing happened
    button.disabled = false;
  });

  on(view, "click", "[data-action=ms-demo-remove]", async (_event, button) => {
    const ok = await actionSheet({
      title: "Beispieldaten entfernen?",
      message: "Alle Beispielkonten, -buchungen, -budgets und das Beispiel-Sparziel werden gelöscht. Echte Daten bleiben, wie sie sind.",
      actions: [{ label: "Beispieldaten entfernen", value: true, danger: true }],
    });
    if (ok !== true) return;
    await busy(button, async () => {
      try {
        await api.post("/api/demo/remove");
      } catch (error) {
        if (!error?.cancelled) showError(error);
        return;
      }
      invalidateCaches();
      toast("Beispieldaten entfernt – ab jetzt siehst du deine echten Zahlen.");
      app.refresh();
    });
  });
  return null;
}

// ---------------------------------------------------------------------------- Konten

async function renderKonten(view, route, app) {
  const accounts = list(await api.get("/api/accounts")).filter((a) => a && ID.test(String(a.id)));
  const everyday = accounts.filter((a) => !flag(a.hidden) && flag(a.include_liquid));
  const reserves = accounts.filter((a) => !flag(a.hidden) && !flag(a.include_liquid));
  const hidden = accounts.filter((a) => flag(a.hidden));

  const accountRow = (a) => row({
    lead: iconTile(ACCOUNT_GLYPH[a.type] || "wallet"),
    title: text(a.name) || "Konto",
    // The group head says Alltagskonto / Rücklage; the meta only adds what the head does not.
    meta: [typeLabel(a.type), flag(a.shared) ? "Gemeinsam" : "", flag(a.hidden) ? "ausgeblendet" : ""].filter(Boolean).join(" · "),
    href: `#/konten/${Number(a.id)}`,
    kind: "setting",
    // A long bank name takes at most two lines (QA-17); the account page shows it whole.
    cls: "acct-row",
  });
  // D18: a full-width secondary button like every other one
  const addButton = html`<div class="ms-actions"><button type="button" class="btn block" data-action="ms-new-account">${icon("plus")}Konto von Hand anlegen</button></div>`;

  const visible = accounts.length - hidden.length;
  mount(view, html`
    ${header(route, "Konten", accounts.length
      ? `${plural(visible, "Konto", "Konten")}${hidden.length ? ` · ${count(hidden.length)} ausgeblendet` : ""}. Tippe ein Konto an, um es einzustellen.`
      : "Alle deine Konten – auch ausgeblendete und von Hand angelegte.")}
    ${accounts.length ? html`
      ${everyday.length ? block("Alltagskonten", everyday.map(accountRow), { footer: "Alltagskonten sind die Konten, von denen du im Alltag bezahlst. Sie zählen für „Noch frei“." }) : ""}
      ${reserves.length ? block("Rücklagen & Depots", reserves.map(accountRow), { footer: "Rücklagen und Depots zählen nur zum Vermögen." }) : ""}
      ${hidden.length ? block("Ausgeblendet", hidden.map(accountRow), { footer: "Ausgeblendete Konten zählen nirgends mit. Ihre Buchungen bleiben gespeichert." }) : ""}
      ${addButton}
      ${foot("Geld, das zwischen deinen Konten wandert, zählt weder als Ausgabe noch als Einnahme.", "ms-footer-left")}`
    : html`<div class="ms-block">${emptyState({ icon: "bank", title: "Noch keine Konten", text: "Verbinde deine Bank unter Konten oder lege hier ein Konto von Hand an, zum Beispiel für Bargeld.", action: { label: "Konto von Hand anlegen", action: "ms-new-account" } })}</div>`}`);

  on(view, "click", "[data-action=ms-new-account]", () => newAccountSheet(app));
  if (route.query?.new === "1") {
    app.setQuery({});
    setTimeout(() => view.isConnected && newAccountSheet(app), 0);
  }
  return null;
}

function newAccountSheet(app) {
  const uid = ++seq;
  const form = { type: "cash" };
  // Radio chips instead of a popover menu: the shared popover sits below open sheets (see the report).
  const s = sheet("Neues Konto", html`<form class="ms-form" data-ms-account novalidate>
      <div class="form-group">
        <div class="form-row"><label for="ms-acc-name-${uid}">Name</label><input id="ms-acc-name-${uid}" name="name" maxlength="60" placeholder="z. B. Bargeld" autocomplete="off" enterkeyhint="next"></div>
        <div class="form-row"><label for="ms-acc-balance-${uid}">Kontostand</label><input id="ms-acc-balance-${uid}" name="balance" inputmode="decimal" placeholder="0,00 €" autocomplete="off" enterkeyhint="done"></div>
      </div>
      <p class="field-error" id="ms-acc-err-${uid}" data-ms-err hidden>${icon("exclamation-circle", { size: 13 })}<span>Bitte einen Betrag wie 250 oder −120,50 eingeben.</span></p>
      <p class="section-foot">Für Geld ohne Bankverbindung, zum Beispiel Bargeld oder ein Sparbuch. Den Kontostand trägst du selbst ein; Schulden mit Minus.</p>
      ${head("Art")}
      <div class="ms-type-chips">${chips(Object.entries(ACCOUNT_TYPES).map(([value, label]) => ({ value, label, active: value === form.type })), { name: `ms-type-${uid}`, radio: true, label: "Art", wrap: true })}</div>
      <div class="group ms-sheet-group">${switchRow({ name: "shared", label: "Gemeinschaftskonto", help: "Ein Konto, das du mit deiner Partnerin oder deinem Partner teilst." })}</div>
    </form>`, {
    detent: "auto",
    lead: { label: "Abbrechen" },
    trail: { label: "Sichern", strong: true, action: () => save() },
  });
  const root = $("[data-ms-account]", s.element);
  const name = $("input[name=name]", root);
  const balance = $("input[name=balance]", root);
  const err = $("[data-ms-err]", root);
  const saveButton = $("[data-sheet-trail]", s.element);
  balance.setAttribute("aria-describedby", `ms-acc-err-${uid}`);
  let saving = false;

  const cents = () => {
    if (!balance.value.trim()) return 0;
    const value = parseEuro(balance.value);
    return value !== null && Math.abs(value) <= MAX_CENTS ? value : null;
  };
  const sync = () => {
    submitState(saveButton, { busy: saving, ready: Boolean(name.value.trim()) });
  };
  const showErr = (show) => {
    err.hidden = !show;
    if (show) balance.setAttribute("aria-invalid", "true");
    else balance.removeAttribute("aria-invalid");
  };
  root.addEventListener("submit", (event) => event.preventDefault());
  root.addEventListener("input", () => {
    if (!err.hidden && cents() !== null) showErr(false);
    sync();
  });
  balance.addEventListener("blur", () => showErr(cents() === null));
  root.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && event.target instanceof HTMLInputElement && event.target.type !== "checkbox") {
      event.preventDefault();
      if (event.target === name) balance.focus();
      else save();
    }
  });
  $(`[data-chips="ms-type-${uid}"]`, root)?.addEventListener("change", (event) => {
    const picked = String(event.detail?.value || "");
    if (!Object.prototype.hasOwnProperty.call(ACCOUNT_TYPES, picked)) return;
    form.type = picked;
    s.markDirty();
  });

  async function save() {
    if (saving) return;
    const label = name.value.trim();
    const value = cents();
    if (!label) return name.focus();
    if (value === null) {
      showErr(true);
      balance.focus();
      return;
    }
    saving = true;
    sync();
    try {
      await busy(saveButton, () => api.post("/api/accounts", {
        name: label.slice(0, 60), type: form.type, balance: centsToInput(value), shared: $("input[name=shared]", root).checked,
      }));
    } catch (error) {
      saving = false;
      if (s.element.isConnected) sync();
      if (!error?.cancelled) showError(error);
      return;
    }
    invalidateCaches();
    s.markClean();
    s.close();
    toast("Konto angelegt.");
    app.refresh();
  }
}

// ---------------------------------------------------------------------------- Kategorien & Regeln

async function renderKategorien(view, route, app) {
  let [groups, rules] = await Promise.all([loadCategories(true), api.get("/api/rules")]);
  groups = list(groups);
  rules = list(rules);
  let tab = route.query?.tab === "regeln" ? "regeln" : "kategorien";
  const open = new Set();
  const info = () => {
    const map = new Map();
    for (const g of groups) {
      map.set(g.id, { name: g.name, group: g });
      for (const c of list(g.children)) map.set(c.id, { name: c.name, group: g, category: c });
    }
    return map;
  };

  const catGroup = (g) => {
    const children = list(g.children);
    const own = children.filter((c) => !c.builtin).length;
    const rows = children.map((c) => (c.builtin
      ? row({ title: c.name, cls: "ms-sub" })
      : row({ title: c.name, value: "Eigene", action: "ms-cat-edit", data: { id: c.id }, kind: "setting", cls: "ms-sub", label: `${c.name} bearbeiten` })));
    rows.push(html`<button type="button" class="item no-lead ms-sub ms-add" data-action="ms-cat-add" data-id="${g.id}">${icon("plus", { size: 17, stroke: 2.2 })}<span class="body"><span class="title">Unterkategorie hinzufügen</span></span></button>`);
    return disclosure({
      title: g.name,
      lead: avatar(g.key, g.icon, { size: 29 }),
      meta: `${plural(children.length, "Unterkategorie", "Unterkategorien")}${own ? ` · ${count(own)} eigene` : ""}`,
      body: rows,
      open: open.has(g.id),
      id: `ms-cat-${g.id}`,
    });
  };

  const categoriesView = () => {
    const expense = groups.filter((g) => g.kind === "expense");
    const other = groups.filter((g) => g.kind !== "expense");
    return html`
      ${expense.length ? html`<div class="ms-block">${head("Ausgaben")}<div class="group ms-cats">${expense.map(catGroup)}</div></div>` : ""}
      ${other.length ? html`<div class="ms-block">${head("Einnahmen & Sparen")}<div class="group ms-cats">${other.map(catGroup)}</div></div>` : ""}
      ${foot("Eingebaute Kategorien sind fest. Eigene Unterkategorien kannst du umbenennen und löschen.", "ms-footer")}`;
  };

  const ruleLabel = (rule) => {
    if (rule.field === "merchant") return text(rule.merchant) || text(rule.pattern);
    if (rule.field === "iban") return maskIban(rule.pattern); // never a full IBAN on screen
    return `enthält „${text(rule.pattern)}“`;
  };
  const rulesView = () => {
    const map = info();
    if (!rules.length) {
      return html`<div class="ms-block">${emptyState({ icon: "tag", title: "Noch keine Regeln", text: "Eine Regel ordnet Buchungen mit einem bestimmten Text immer derselben Kategorie zu – auch künftige.", action: { label: "Regel hinzufügen", action: "ms-rule-add" } })}</div>
        ${foot("Änderst du bei einer Buchung die Kategorie für alle Buchungen eines Händlers, entsteht eine Regel von selbst.", "ms-footer")}`;
    }
    const rows = rules.map((rule) => {
      const target = map.get(rule.category_id);
      const parts = [`→ ${text(rule.category) || target?.name || "Kategorie gelöscht"}`, rule.field === "merchant" ? "Händler" : rule.field === "iban" ? "Konto" : "Text"];
      if (rule.amount_sign < 0) parts.push("nur Ausgaben");
      if (rule.amount_sign > 0) parts.push("nur Einnahmen");
      return row({ lead: avatar(target?.group?.key, target?.group?.icon, { size: 29 }), title: ruleLabel(rule), meta: parts.join(" · "), action: "ms-rule", data: { id: rule.id } });
    });
    rows.push(html`<button type="button" class="item no-lead ms-add" data-action="ms-rule-add">${icon("plus", { size: 17, stroke: 2.2 })}<span class="body"><span class="title">Regel hinzufügen</span></span></button>`);
    return html`${block("", rows, { footer: "Regeln ordnen Buchungen automatisch einer Kategorie zu – auch künftige. Änderst du bei einer Buchung die Kategorie für alle, entsteht eine Regel von selbst." })}`;
  };

  const customCount = () => groups.reduce((n, g) => n + list(g.children).filter((c) => !c.builtin).length, 0);
  const subtitle = () => `${plural(groups.length, "Hauptkategorie", "Hauptkategorien")}${customCount() ? ` · ${count(customCount())} eigene` : ""} · ${plural(rules.length, "Regel", "Regeln")}`;

  mount(view, html`
    ${header(route, "Kategorien & Regeln", subtitle())}
    <div class="ms-tabs">${segmented({ fit: true, name: "ms-kr", label: "Ansicht", value: tab, panel: "ms-kr-panel", options: [{ value: "kategorien", label: "Kategorien" }, { value: "regeln", label: rules.length ? `Regeln ${count(rules.length)}` : "Regeln" }] })}</div>
    <div data-ms-body id="ms-kr-panel" role="tabpanel" aria-label="${tab === "regeln" ? "Regeln" : "Kategorien"}"></div>`);
  const body = $("[data-ms-body]", view);
  const paint = () => {
    mount(body, tab === "regeln" ? rulesView() : categoriesView());
    body.setAttribute("aria-label", tab === "regeln" ? "Regeln" : "Kategorien");
    const sub = $(".subtitle", view);
    if (sub) sub.textContent = subtitle();
    const ruleTab = $('[data-seg="ms-kr"] > button[data-value="regeln"]', view);
    // PH-01: the label span stays (it carries the ellipsis at large text)
    const ruleLabel = ruleTab?.querySelector(".seg-label") || ruleTab;
    if (ruleLabel) ruleLabel.textContent = rules.length ? `Regeln ${count(rules.length)}` : "Regeln";
  };
  paint();

  const reload = async () => {
    try {
      [groups, rules] = await Promise.all([loadCategories(true), api.get("/api/rules")]);
      groups = list(groups);
      rules = list(rules);
    } catch (error) {
      if (!error?.cancelled) showError(error);
    }
    invalidateCaches();
    if (view.isConnected) paint();
  };

  $('[data-seg="ms-kr"]', view)?.addEventListener("change", (event) => {
    tab = event.detail?.value === "regeln" ? "regeln" : "kategorien";
    app.setQuery({ tab: tab === "regeln" ? "regeln" : "" });
    paint();
  });
  on(view, "click", ".ms-cats > .disclosure", (_event, button) => {
    const id = Number(String(button.getAttribute("aria-controls") || "").replace("ms-cat-", ""));
    if (button.getAttribute("aria-expanded") === "true") open.delete(id); // dom.js toggles after us
    else open.add(id);
  });
  on(view, "click", "[data-action=ms-cat-add]", (_event, button) => {
    const g = groups.find((x) => String(x.id) === button.dataset.id);
    if (g) subCategorySheet({ parent: g, onSaved: reload });
  });
  on(view, "click", "[data-action=ms-cat-edit]", (_event, button) => {
    const entry = info().get(Number(button.dataset.id));
    if (entry?.category && !entry.category.builtin) subCategorySheet({ parent: entry.group, category: entry.category, onSaved: reload });
  });
  on(view, "click", "[data-action=ms-rule-add]", () => ruleSheet({ info: info(), onSaved: reload }));
  on(view, "click", "[data-action=ms-rule]", async (_event, button) => {
    const rule = rules.find((r) => String(r.id) === button.dataset.id);
    if (!rule || !ID.test(String(rule.id))) return;
    const answer = await actionSheet({
      title: "Regel löschen?",
      message: "Passende Buchungen ordnet Kassensturz danach neu ein. Was du von Hand eingeordnet hast, bleibt.",
      actions: [{ label: "Regel löschen", value: "delete", danger: true }],
    });
    if (answer !== "delete") return;
    try {
      await api.del(`/api/rules/${Number(rule.id)}`);
    } catch (error) {
      if (!error?.cancelled) showError(error);
      return;
    }
    toast("Regel gelöscht.");
    reload();
  });
  return null;
}

/** New own sub-category (parent) or rename/delete an own one (category). */
function subCategorySheet({ parent, category = null, onSaved }) {
  const uid = ++seq;
  const editing = Boolean(category);
  const s = sheet(editing ? "Unterkategorie" : "Neue Unterkategorie", html`<form class="ms-form" data-ms-cat novalidate>
      <div class="form-group">
        <div class="form-row"><label for="ms-cat-${uid}">Name</label><input id="ms-cat-${uid}" name="name" maxlength="40" value="${editing ? category.name : ""}" placeholder="z. B. Garten" autocomplete="off" enterkeyhint="done"></div>
      </div>
      <p class="section-foot">In „${parent.name}“. Du findest sie danach bei jeder Buchung.</p>
      ${editing ? html`<div class="group ms-sheet-group">
          ${row({ title: "Buchungen ansehen", href: `#/buchungen?category=${Number(category.id)}`, kind: "setting" })}
        </div>
        <div class="group ms-sheet-group">${row({ title: "Unterkategorie löschen", action: "ms-cat-delete", kind: "danger", cls: "center" })}</div>` : ""}
    </form>`, {
    detent: "auto",
    lead: { label: "Abbrechen" },
    trail: { label: "Sichern", strong: true, action: () => save() },
  });
  const root = $("[data-ms-cat]", s.element);
  const input = $("input[name=name]", root);
  const saveButton = $("[data-sheet-trail]", s.element);
  let saving = false;
  const sync = () => {
    const value = input.value.trim();
    submitState(saveButton, { busy: saving, ready: Boolean(value) && !(editing && value === category.name) });
  };
  root.addEventListener("submit", (event) => event.preventDefault());
  input.addEventListener("input", sync);
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      save();
    }
  });

  async function save() {
    const name = input.value.trim().slice(0, 40);
    if (saving) return;
    if (!name) return input.focus(); // the first field that is not right (W12)
    if (editing && name === category.name) return s.close();
    saving = true;
    sync();
    try {
      await busy(saveButton, () => (editing
        ? api.patch(`/api/categories/${Number(category.id)}`, { name })
        : api.post("/api/categories", { parent_id: Number(parent.id), name })));
    } catch (error) {
      saving = false;
      if (s.element.isConnected) sync();
      if (!error?.cancelled) showError(error);
      return;
    }
    s.markClean();
    s.close();
    toast(editing ? "Umbenannt." : "Unterkategorie angelegt.");
    onSaved();
  }

  on(root, "click", "[data-action=ms-cat-delete]", async (_event, button) => {
    const answer = await actionSheet({
      title: "Unterkategorie löschen?",
      message: "Ihre Buchungen ordnet Kassensturz neu ein. Regeln und ein Budget dafür werden mit gelöscht.",
      actions: [{ label: "Löschen", value: "delete", danger: true }],
    });
    if (answer !== "delete") return;
    await busy(button, async () => {
      try {
        await api.del(`/api/categories/${Number(category.id)}`);
      } catch (error) {
        if (!error?.cancelled) showError(error);
        return;
      }
      s.markClean();
      s.close();
      toast("Unterkategorie gelöscht.");
      onSaved();
    });
  });
}

function ruleSheet({ info, onSaved }) {
  const uid = ++seq;
  const form = { categoryId: null, sign: "0" };
  let previewTimer = 0;
  const categoryValue = () => {
    const target = form.categoryId ? info.get(form.categoryId) : null;
    return html`<span>${target ? target.name : "Bitte wählen"}</span>${CHEVRON}`;
  };
  const s = sheet("Regel hinzufügen", html`<form class="ms-form" data-ms-rule novalidate>
      <div class="form-group">
        <div class="form-row"><label for="ms-rule-${uid}">Suchtext</label><input id="ms-rule-${uid}" name="pattern" maxlength="100" placeholder="z. B. Edeka" autocomplete="off" autocapitalize="off" enterkeyhint="done"></div>
        <button type="button" class="form-row as-button" data-ms-pick><span class="label">Kategorie</span><span class="form-value" data-ms-cat-value>${categoryValue()}</span></button>
      </div>
      <p class="section-foot ms-preview" data-ms-preview aria-live="polite">Gesucht wird in Händler, Verwendungszweck und Buchungstext. Groß- und Kleinschreibung ist egal.</p>
      ${head("Gilt für")}
      <div class="group ms-seg-cell">${segmented({ fit: true, name: `ms-sign-${uid}`, label: "Gilt für", value: "0", options: [{ value: "0", label: "Alle" }, { value: "-1", label: "Ausgaben" }, { value: "1", label: "Einnahmen" }] })}</div>
    </form>`, {
    detent: "auto",
    lead: { label: "Abbrechen" },
    trail: { label: "Sichern", strong: true, action: () => save() },
    onClose: () => clearTimeout(previewTimer),
  });
  const root = $("[data-ms-rule]", s.element);
  const input = $("input[name=pattern]", root);
  const preview = $("[data-ms-preview]", root);
  const saveButton = $("[data-sheet-trail]", s.element);
  const help = preview.textContent;
  let saving = false;
  const sync = () => {
    submitState(saveButton, { busy: saving, ready: Boolean(input.value.trim() && form.categoryId) });
  };
  root.addEventListener("submit", (event) => event.preventDefault());
  input.addEventListener("input", () => {
    sync();
    clearTimeout(previewTimer);
    const term = input.value.trim();
    if (term.length < 2) {
      preview.textContent = help;
      return;
    }
    previewTimer = setTimeout(async () => {
      try {
        const result = await api.get(`/api/transactions${qs({ q: term, limit: 1 })}`);
        if (input.value.trim() !== term || !s.element.isConnected) return;
        const total = Number(result?.total) || 0;
        preview.textContent = total ? `Passt bisher auf ${plural(total, "Buchung", "Buchungen")}.` : "Bisher passt keine Buchung – die Regel greift dann bei künftigen.";
      } catch {
        preview.textContent = help;
      }
    }, 350);
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      save();
    }
  });
  $(`[data-seg="ms-sign-${uid}"]`, root)?.addEventListener("change", (event) => {
    form.sign = ["-1", "0", "1"].includes(String(event.detail?.value)) ? String(event.detail.value) : "0";
    s.markDirty();
  });
  on(root, "click", "[data-ms-pick]", async (_event, button) => {
    const picked = await pickCategory({ title: "Kategorie für die Regel", current: form.categoryId });
    if (!picked) return;
    form.categoryId = Number(picked);
    mount($("[data-ms-cat-value]", root), categoryValue());
    s.markDirty();
    sync();
    button.focus({ preventScroll: true });
  });

  async function save() {
    const pattern = input.value.trim().slice(0, 100);
    if (saving) return;
    if (!pattern) return input.focus(); // the first field that is not right (W12)
    if (!form.categoryId) return s.element.querySelector("[data-ms-pick], .form-row.as-button")?.focus();
    saving = true;
    sync();
    try {
      await busy(saveButton, () => api.post("/api/rules", { pattern, category_id: form.categoryId, amount_sign: Number(form.sign) }));
    } catch (error) {
      saving = false;
      if (s.element.isConnected) sync();
      if (!error?.cancelled) showError(error);
      return;
    }
    s.markClean();
    s.close();
    toast("Regel gespeichert. Buchungen sind neu eingeordnet.");
    onSaved();
  }
}

// ---------------------------------------------------------------------------- Import & Export

/** A server text without the sentence that names a Terminal command (older servers wrote it inline). */
function withoutCommand(value) {
  return text(value).split(/(?<=[.!?])\s+/).filter((sentence) => !/\bkassensturz [a-z]|Terminal/.test(sentence)).join(" ").trim();
}

async function renderImport(view, route, app) {
  const [accountsRaw, backup] = await Promise.all([api.get("/api/accounts"), api.get("/api/backup/status").catch(() => null)]);
  // Real bookings never go into a sample account (lead decision 10, api-contract §2.2 `demo`): the menu
  // leaves them out, and a remembered or linked sample account falls back to „Automatisch erkennen".
  const own = (items) => list(items).filter((a) => a && ID.test(String(a.id)) && !flag(a.hidden) && !flag(a.demo));
  const hasDemo = list(accountsRaw).some((a) => a && flag(a.demo));
  let accounts = own(accountsRaw);
  const wanted = String(route.query?.account || "");
  let target = ID.test(wanted) && accounts.some((a) => String(a.id) === wanted) ? Number(wanted) : null;
  const test = Boolean(app.state?.test_instance);
  const year = new Date().getFullYear();
  const targetName = () => accounts.find((a) => a.id === target)?.name || "Automatisch erkennen";

  // One row per task (W21): each opens a sheet with its one Terminal command and „So geht das am Mac".
  // The tasks stay Terminal-only: nothing here exports, restores or downloads anything.
  const tasks = {};
  const taskRow = (key, { icon: glyph, title, meta, tone = "", lead, command }) => {
    tasks[key] = { title, lead, command };
    return row({ lead: iconTile(glyph, { tone }), title, meta, action: "ms-mac-task", data: { task: key }, kind: "setting", cls: "ms-multi" });
  };
  const backupRows = [];
  if (backup && typeof backup === "object") {
    // `text` as the server wrote it; the command comes as `command` (api-contract §3.15) and goes into the
    // shared block. An older server named it inside `text`: that sentence is left out here.
    const command = test ? null : macCommand(backup.command) || (backup.set_up === true || backup.command === null ? null : "kassensturz sicherung");
    backupRows.push(row({
      lead: iconTile("shield", { tone: backup.set_up === true || test ? "" : "warning" }),
      title: backup.set_up === true || test ? "Sicherungen" : "Sicherungen fehlen noch",
      meta: withoutCommand(backup.text) || "Kein Stand verfügbar.",
      cls: "ms-multi",
    }));
    if (command) {
      backupRows.push(taskRow("backup", {
        icon: "plus", title: "Sicherung einrichten", meta: "Einmal am Mac",
        lead: "Einmal am Mac einrichten – aus Sicherheitsgründen geht das nur dort. Danach sichert Kassensturz jeden Tag von selbst.", command,
      }));
    }
    if (Number(backup.old_password_count) > 0) {
      backupRows.push(row({ lead: iconTile("lock", { tone: "warning" }), title: "Mit altem Passwort", meta: `${plural(Number(backup.old_password_count), "Sicherung öffnet", "Sicherungen öffnen")} nur dein früheres Passwort.`, cls: "ms-multi" }));
    }
  } else {
    backupRows.push(row({ lead: iconTile("shield"), title: "Sicherungen", meta: "Der Stand lässt sich gerade nicht abrufen.", cls: "ms-multi" }));
  }
  const exportCommand = macCommand(backup?.export_command) || "kassensturz export";
  const macRows = test
    ? [...backupRows, row({ lead: iconTile("download"), title: "Buchungen exportieren", meta: "Exportieren gibt es nur in deinem Kassensturz am Mac.", cls: "ms-multi" })]
    : [
      ...backupRows,
      taskRow("export", {
        icon: "download", title: "Buchungen exportieren", meta: withoutCommand(backup?.export_text) || "Alle Buchungen als CSV-Datei.",
        lead: "Exportieren geht nur am Mac – so kann niemand mit deinem Handy alle Umsätze auf einmal herunterladen.", command: exportCommand,
      }),
      taskRow("export-year", {
        icon: "calendar", title: `Ein Jahr exportieren`, meta: "Zum Beispiel für die Steuer.",
        lead: `Nur die Buchungen von ${year} als CSV-Datei, am Mac.`, command: macCommand(`${exportCommand} --jahr ${year}`) ? `${exportCommand} --jahr ${year}` : exportCommand,
      }),
      taskRow("restore", {
        icon: "refresh", title: "Sicherung zurückspielen", meta: "Das ersetzt die jetzigen Daten.",
        lead: "Nur am Mac: Befehl einfügen, ein Leerzeichen tippen, die Sicherungsdatei ins Terminal-Fenster ziehen, Enter.", command: "kassensturz wiederherstellen",
      }),
    ];
  const importFoot = test
    ? "In der Testversion lassen sich keine Kontoauszüge einlesen. Deine echten Umsätze importierst du in Kassensturz auf deinem Mac."
    : `Doppelte Buchungen erkennt Kassensturz und überspringt sie. Passt kein Konto, entsteht ein neues.${hasDemo ? " Echte Umsätze landen in einem eigenen Konto, nie in den Beispielkonten – „Beispieldaten entfernen“ löscht sie nicht." : ""}`;

  mount(view, html`
    ${header(route, "Import & Export", "Umsätze aus einer CSV-Datei übernehmen. Exportieren und Sichern geht nur am Mac.")}
    <div class="ms-block">${head("CSV importieren")}
      <div class="group">
        ${menuRow({ title: "Zielkonto", value: targetName(), action: "ms-target" })}
        <label class="item no-lead ms-add ms-file ${test ? "is-disabled" : ""}" ${test ? raw('aria-disabled="true"') : ""}>${icon("upload", { size: 20 })}<span class="body"><span class="title">CSV-Datei wählen</span></span>
          <input type="file" class="sr-only" accept=".csv,.txt,text/csv,text/plain" multiple data-ms-file ${test ? raw("disabled") : ""}></label>
      </div>
      ${foot(importFoot)}
    </div>
    <div class="ms-results" data-ms-results aria-live="polite"></div>
    ${block("", [row({ lead: iconTile("info"), title: "So bekommst du die CSV-Datei", action: "ms-guide", kind: "setting" })])}
    ${block("Sichern und Exportieren", macRows, {
      footer: test ? "" : "Exportierte CSV-Dateien sind nicht verschlüsselt. In der App gibt es keinen Export und keinen Download der Sicherung.",
    })}`);

  on(view, "click", "[data-action=ms-mac-task]", (_event, button) => {
    const task = tasks[button.dataset.task];
    if (!task) return;
    sheet(task.title, html`<p class="sheet-sub">${task.lead}</p>${commandBlock(task.command, { lead: "" })}`, { detent: "auto", className: "ms-task-sheet" });
  });

  const results = $("[data-ms-results]", view);
  const input = $("[data-ms-file]", view);
  const fileLabel = $(".ms-file", view);
  let running = false;

  on(view, "click", "[data-action=ms-target]", async (_event, button) => {
    const items = [{ value: "auto", label: "Automatisch erkennen", checked: target === null }, ...accounts.map((a) => ({ value: String(a.id), label: text(a.name) || "Konto", checked: a.id === target }))];
    const picked = await menu(button, items, { label: "Zielkonto" });
    if (picked === undefined) return;
    target = picked === "auto" ? null : accounts.some((a) => String(a.id) === picked) ? Number(picked) : null;
    replaceRow(button, menuRow({ title: "Zielkonto", value: targetName(), action: "ms-target" }));
  });
  on(view, "click", "[data-action=ms-guide]", () => csvGuideSheet());

  const notice = (file, tone, title, lines, link) => html`<div class="callout ${tone} ms-result">${icon(tone === "good" ? "check-circle" : tone === "warn" ? "triangle" : "exclamation-circle")}
    <div class="ms-result-body"><div class="title">${title}</div>
      <div class="text ms-file-name">${file.name}</div>
      ${lines.map((line) => html`<div class="text">${line}</div>`)}
      ${link || ""}</div></div>`;

  async function upload(files) {
    if (running || test) return;
    const chosen = [...files].filter(Boolean);
    if (!chosen.length) return;
    running = true;
    fileLabel.classList.add("is-busy");
    let imported = false;
    try {
      for (const file of chosen) {
        const slot = document.createElement("div");
        results.prepend(slot);
        if (file.size > MAX_UPLOAD) {
          mount(slot, notice(file, "alert", "Nicht importiert", ["Die Datei ist größer als 20 MB."]));
          continue;
        }
        mount(slot, html`<div class="callout ms-result"><span class="spinner" aria-hidden="true"></span><div class="ms-result-body"><div class="title">Wird importiert …</div><div class="text ms-file-name">${file.name}</div></div></div>`);
        const data = new FormData();
        data.append("file", file);
        if (target) data.append("account_id", String(target));
        let result;
        try {
          result = await api.upload("/api/import/csv", data);
        } catch (error) {
          if (error?.cancelled) {
            slot.remove();
            continue;
          }
          mount(slot, notice(file, "alert", "Nicht importiert", [errorText(error)]));
          continue;
        }
        imported = true;
        invalidateCaches();
        const inserted = Number(result?.inserted) || 0;
        const skipped = Number(result?.skipped) || 0;
        const warnings = list(result?.warnings).filter((w) => typeof w === "string");
        let accountName = "";
        try {
          accounts = own(await api.get("/api/accounts"));
          accountName = text(accounts.find((a) => a.id === result?.account_id)?.name);
        } catch {
          /* the notice works without the name */
        }
        // A file with several accounts (a Finanzguru export, SW-01): `accounts` has one entry per account. The
        // title then names how many accounts got bookings, and each account gets its own line.
        const parts = list(result?.accounts).filter((p) => p && ID.test(String(p.id)));
        if (parts.length > 1) {
          const into = parts.filter((p) => Number(p.inserted) > 0).length || parts.length;
          const partLines = parts.map((p) => {
            const name = text(p.name) || text(accounts.find((a) => a.id === Number(p.id))?.name) || "Konto";
            const n = Number(p.inserted) || 0;
            const old = Number(p.skipped) || 0;
            return `${name} · ${count(n)} neu${old ? ` · ${count(old)} schon da` : ""}`;
          });
          const ids = parts.map((p) => Number(p.id)).slice(0, 20).join(",");
          const title = inserted
            ? `${plural(inserted, "neue Buchung", "neue Buchungen")} in ${plural(into, "Konto", "Konten")} übernommen`
            : "Keine neuen Buchungen – alles war schon da";
          const many = html`<a class="btn small ms-result-link" href="#/buchungen?account=${ids}">Buchungen ansehen</a>`;
          mount(slot, notice(file, warnings.length ? "warn" : "good", title, [...partLines, ...warnings], many));
          continue;
        }
        const lines = [accountName ? `Konto: ${accountName}` : "", skipped ? `${plural(skipped, "Buchung", "Buchungen")} war${skipped === 1 ? "" : "en"} schon da.` : "", ...warnings].filter(Boolean);
        const link = ID.test(String(result?.account_id ?? "")) ? html`<a class="btn small ms-result-link" href="#/buchungen?account=${Number(result.account_id)}">Buchungen ansehen</a>` : "";
        mount(slot, notice(file, warnings.length ? "warn" : "good", inserted ? `${plural(inserted, "neue Buchung", "neue Buchungen")} übernommen` : "Keine neuen Buchungen – alles war schon da", lines, link));
      }
    } finally {
      running = false;
      fileLabel.classList.remove("is-busy");
      input.value = "";
    }
    if (imported) toast("Import fertig.");
  }
  input?.addEventListener("change", () => upload(input.files || []));
  return null;
}

function csvGuideSheet() {
  const steps = (items) => html`<ol class="group ms-steps">${items.map((step, i) => html`<li class="item ms-step"><span class="ms-step-n" aria-hidden="true">${i + 1}</span><span class="body"><span class="title">${step}</span></span></li>`)}</ol>`;
  sheet("So bekommst du die CSV-Datei", html`<div class="ms-guide">
      ${head("DKB: Girokonto, Gemeinschaftskonto, Kreditkarte")}
      ${steps(["Im Browser bei banking.dkb.de anmelden.", "Das Konto öffnen und zu „Umsätze“ wechseln.", "Den Zeitraum wählen, zum Beispiel die letzten 12 Monate.", "„Exportieren“ antippen und „CSV“ wählen.", "Für die Kreditkarte genauso, direkt bei der Karte."])}
      ${head("Trade Republic")}
      ${steps(["In der App: Profil → Kontoauszüge → Transaktionsexport.", "„CSV“ wählen.", "Die Datei sichern, zum Beispiel in „Dateien“, und hier wählen."])}
      ${head("Finanzguru")}
      ${steps(["In der Finanzguru-App deine Buchungen als CSV-Datei exportieren.", "Die Datei sichern, zum Beispiel in „Dateien“.", "Hier importieren und „Automatisch erkennen“ lassen – jedes Konto landet in seinem eigenen Konto."])}
      ${head("Andere Banken")}
      <p class="section-foot ms-guide-text">Getestet mit den CSV-Dateien von DKB, Trade Republic, ING, Sparkasse, comdirect, N26, Volksbank, Commerzbank, Postbank, Deutsche Bank und Consorsbank. Im Online-Banking steht der Export meist unter „Umsätze“. Prüfe nach dem Import die Beträge.</p>
    </div>`, { detent: "large" });
}

// ---------------------------------------------------------------------------- Berechnung

async function renderBerechnung(view, route, app) {
  const settings = await api.get("/api/settings");
  const state = {
    period: String(settings?.period_mode || "salary"),
    buffer: isCents(settings?.buffer_cents) ? settings.buffer_cents : 0,
    reserve: settings?.reserve_in_free === true,
    months: Number.isInteger(settings?.emergency_months) ? settings.emergency_months : 3,
    saver: settings?.saver_allowance_cents === 200000 ? 200000 : 100000,
  };
  const modeOf = (period) => (period === "calendar" ? "calendar" : /^day:\d{1,2}$/.test(period) ? "day" : "salary");
  const dayOf = (period) => (/^day:(\d{1,2})$/.test(period) ? Number(period.slice(4)) : 1);
  const monthsText = (n) => (n === 0 ? "Kein Ziel" : `${count(n)} ${n === 1 ? "Monat" : "Monate"}`);

  // The header is mounted once (the shell watches its sentinel for the compact bar); changes repaint the content.
  mount(view, html`${header(route, "Berechnung", "Wie Kassensturz „Noch frei“ rechnet: Zeitraum, Puffer und Rücklagen.")}<div data-ms-content></div>`);
  const content = $("[data-ms-content]", view);
  const paint = (focus) => {
    const mode = modeOf(state.period);
    const radio = (value, label) => html`<label class="item setting no-lead ms-radio"><span class="body"><span class="title">${label}</span></span>
      <input type="radio" class="sr-only" name="ms-period" value="${value}" ${mode === value ? raw("checked") : ""}>${icon("check", { size: 20, stroke: 2.4, cls: "ms-check-mark" })}</label>`;
    mount(content, html`
      <div class="ms-block">${head("Zeitraum")}
        <div class="group" role="radiogroup" aria-label="Zeitraum">
          ${radio("salary", "Gehaltsmonat (bis zum nächsten Gehalt)")}${radio("calendar", "Kalendermonat")}${radio("day", "Fester Stichtag")}
          ${mode === "day" ? menuRow({ title: "Stichtag", value: `${dayOf(state.period)}. des Monats`, action: "ms-day" }) : ""}
        </div>
        ${foot("Bestimmt, bis wann „Noch frei“ rechnet und was ein Gehaltsmonat ist. Ohne erkanntes Gehalt rechnet Kassensturz im Kalendermonat.")}
      </div>
      ${block("Noch frei", [row({ title: "Puffer", value: state.buffer ? eur(state.buffer) : "Kein Puffer", action: "ms-buffer", kind: "setting" })],
        { footer: "Betrag, unter den deine Alltagskonten nie fallen sollen. Er wird von „Noch frei“ abgezogen." })}
      ${block("", [switchRow({ name: "reserve_in_free", label: "Rücklage von „Noch frei“ abziehen", checked: state.reserve })],
        { footer: "Zieht die monatliche Rücklage für deine Jahresverträge (siehe Verträge) von „Noch frei“ ab." })}
      ${block("Vermögen", [menuRow({ title: "Notgroschen-Ziel", value: monthsText(state.months), action: "ms-months" })],
        { footer: "So viele Monatsausgaben sollen als Rücklage bereitliegen. Üblich sind 3 bis 6." })}
      <div class="ms-block">${head("Sparer-Pauschbetrag")}
        <div class="group ms-seg-cell">${segmented({ fit: true, name: "ms-saver", label: "Sparer-Pauschbetrag", value: String(state.saver), options: [{ value: "100000", label: "1.000 €" }, { value: "200000", label: "2.000 €" }] })}</div>
        ${foot("So viel Kapitalertrag im Jahr ist steuerfrei. 2.000 € bei Zusammenveranlagung.")}
      </div>
      ${block("", [row({ title: "Alles neu einordnen", action: "ms-refresh", kind: "setting", cls: "ms-tint" })],
        { footer: "Ordnet alle Buchungen neu ein und erkennt Verträge, Geld zwischen deinen Konten und Hinweise noch einmal. Hilft, wenn etwas falsch zugeordnet wirkt." })}`);
    if (focus) $(focus, content)?.focus({ preventScroll: true });
    $('[data-seg="ms-saver"]', content)?.addEventListener("change", (event) => {
      const value = Number(event.detail?.value) === 200000 ? 200000 : 100000;
      save({ saver_allowance_cents: value }, () => (state.saver = value), "[data-seg=ms-saver] [aria-checked=true]");
    });
  };

  /** PATCH one setting; on success update the state, on failure show the error; repaint either way. */
  async function save(patch, apply, focus) {
    try {
      await api.patch("/api/settings", patch);
      apply();
      invalidateCaches();
    } catch (error) {
      if (!error?.cancelled) showError(error);
    }
    if (view.isConnected) paint(focus);
  }

  paint();

  on(view, "change", "input[name=ms-period]", async (_event, input) => {
    const mode = input.value;
    if (mode === "day") {
      const next = `day:${dayOf(state.period)}`;
      await save({ period_mode: next }, () => (state.period = next), "[data-action=ms-day]");
      const anchor = $("[data-action=ms-day]", view);
      if (anchor) anchor.click();
      return;
    }
    const next = mode === "calendar" ? "calendar" : "salary";
    await save({ period_mode: next }, () => (state.period = next), `input[name=ms-period][value=${next}]`);
  });
  on(view, "click", "[data-action=ms-day]", async (_event, button) => {
    const current = dayOf(state.period);
    const picked = await menu(button, Array.from({ length: 28 }, (_, i) => ({ value: i + 1, label: `${i + 1}. des Monats`, checked: i + 1 === current })), { label: "Stichtag" });
    if (!Number.isInteger(picked) || picked < 1 || picked > 28 || picked === current) return;
    await save({ period_mode: `day:${picked}` }, () => (state.period = `day:${picked}`), "[data-action=ms-day]");
  });
  on(view, "change", "input[name=reserve_in_free]", (_event, input) => {
    const value = input.checked;
    save({ reserve_in_free: value }, () => (state.reserve = value), "input[name=reserve_in_free]");
  });
  on(view, "click", "[data-action=ms-months]", async (_event, button) => {
    const options = Array.from({ length: 12 }, (_, i) => i + 1);
    if (!options.includes(state.months)) options.push(state.months);
    options.sort((a, b) => a - b);
    const picked = await menu(button, options.map((n) => ({ value: n, label: monthsText(n), checked: n === state.months })), { label: "Notgroschen-Ziel" });
    if (!Number.isInteger(picked) || picked === state.months) return;
    await save({ emergency_months: picked }, () => (state.months = picked), "[data-action=ms-months]");
  });
  on(view, "click", "[data-action=ms-buffer]", () => bufferSheet(state.buffer, (value) => save({ buffer_cents: value }, () => (state.buffer = value), "[data-action=ms-buffer]")));
  on(view, "click", "[data-action=ms-refresh]", (_event, button) => busy(button, async () => {
    try {
      await api.post("/api/refresh");
    } catch (error) {
      if (!error?.cancelled) showError(error);
      return;
    }
    invalidateCaches();
    toast("Fertig – alles ist neu eingeordnet.");
  }));
  return null;
}

function bufferSheet(current, onSave) {
  const uid = ++seq;
  const s = sheet("Puffer", html`<form class="ms-form" data-ms-buffer novalidate>
      <div class="ms-amount"><input class="amount-input" name="amount" inputmode="decimal" autocomplete="off" enterkeyhint="done" placeholder="0,00 €" aria-label="Puffer" value="${current ? centsToInput(current) : ""}"></div>
      <p class="field-error ms-center" id="ms-buffer-err-${uid}" data-ms-err hidden>${icon("exclamation-circle", { size: 13 })}<span>Bitte einen Betrag wie 200 oder 150,50 eingeben.</span></p>
      <p class="section-foot">Betrag, unter den deine Alltagskonten nie fallen sollen. Er wird von „Noch frei“ abgezogen. Leer oder 0 heißt: kein Puffer.</p>
    </form>`, {
    detent: "auto",
    lead: { label: "Abbrechen" },
    trail: { label: "Sichern", strong: true, action: () => save() },
  });
  const root = $("[data-ms-buffer]", s.element);
  const input = $("input[name=amount]", root);
  const err = $("[data-ms-err]", root);
  input.setAttribute("aria-describedby", `ms-buffer-err-${uid}`);
  const cents = () => {
    if (!input.value.trim()) return 0;
    const value = parseEuro(input.value);
    return value !== null && value >= 0 && value <= MAX_CENTS ? value : null;
  };
  const showErr = (show) => {
    err.hidden = !show;
    if (show) input.setAttribute("aria-invalid", "true");
    else input.removeAttribute("aria-invalid");
  };
  root.addEventListener("submit", (event) => event.preventDefault());
  input.addEventListener("input", () => cents() !== null && showErr(false));
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      save();
    }
  });
  function save() {
    const value = cents();
    if (value === null) {
      showErr(true);
      input.focus();
      return;
    }
    s.markClean();
    s.close();
    if (value !== current) onSave(value);
  }
}

// ---------------------------------------------------------------------------- Angaben

async function renderAngaben(view, route) {
  const settings = await api.get("/api/settings");
  const saved = { owner_name: text(settings?.owner_name), partner_name: text(settings?.partner_name) };
  mount(view, html`
    ${header(route, "Angaben", "Damit erkennt Kassensturz Zahlungen an dich und deine Partnerin oder deinen Partner.")}
    <div class="ms-block">
      <div class="form-group"><div class="form-row"><label for="ms-owner">Dein Name</label><input id="ms-owner" name="owner_name" maxlength="80" value="${saved.owner_name}" placeholder="Vor- und Nachname" autocomplete="name" enterkeyhint="done"></div></div>
      ${foot("Steht unter deinen Kündigungsschreiben. Deine Adresse trägst du dort selbst ein – Kassensturz speichert sie nicht.")}
    </div>
    <div class="ms-block">
      <div class="form-group"><div class="form-row"><label for="ms-partner">Partner/in</label><input id="ms-partner" name="partner_name" maxlength="80" value="${saved.partner_name}" placeholder="Optional" autocomplete="off" enterkeyhint="done"></div></div>
      ${foot("Daran erkennt Kassensturz Zahlungen deiner Partnerin oder deines Partners aufs Gemeinschaftskonto. Mehrere Namen trennst du mit Komma.")}
    </div>`);

  on(view, "keydown", "input", (event, input) => {
    if (event.key === "Enter") {
      event.preventDefault();
      input.blur();
    }
  });
  on(view, "change", "input[name=owner_name], input[name=partner_name]", async (_event, input) => {
    const key = input.name;
    const value = input.value.split(/\s+/).filter(Boolean).join(" ").slice(0, 80);
    input.value = value;
    if (value === saved[key]) return;
    const release = hold(input);
    try {
      await api.patch("/api/settings", { [key]: value });
      saved[key] = value;
      invalidateCaches();
      toast("Gespeichert.");
    } catch (error) {
      input.value = saved[key];
      if (!error?.cancelled) showError(error);
    } finally {
      release();
    }
  });
  return null;
}

// ---------------------------------------------------------------------------- Sicherheit

const IDLE_CHOICES = [1, 2, 3, 5, 10, 15];
const TEST_OFF_EMERGENCY = "In der Testversion ausgeschaltet. In deinem Kassensturz am Mac beendet sie sofort alle Anmeldungen.";
const TEST_OFF_EVERYWHERE = "In der Testversion ausgeschaltet. In deinem Kassensturz am Mac meldet das sofort alle Geräte ab.";
const MAC_ONLY = "Aus Sicherheitsgründen geht das nur am Mac.";

/** OWN-14 (api-contract §3.19 `tip`): an ok row with a hint – nothing broken, but its fix is worth showing. */
const isTip = (c) => checkState(c) === "ok" && c.tip === true && text(c.fix).trim() !== "";

function checkDot(state, neutral = false, tip = false) {
  // A tip: „i" (like the Terminal) instead of ✓.
  if (state === "ok" && tip) return html`<span class="status-dot ms-dot-tip" aria-hidden="true">i</span>`;
  // A note with nothing to do (api-contract §3.19 `neutral`, only with status ok): „–" instead of ✓.
  if (state === "ok" && neutral) return html`<span class="status-dot ms-dot-neutral" aria-hidden="true">–</span>`;
  if (state === "ok") return statusDot("good");
  if (state === "fail") return statusDot("critical");
  if (state === "warn") return statusDot("warning");
  return html`<span class="status-dot ms-dot-unknown" aria-hidden="true">?</span>`;
}

// An older server writes the command into the fix sentence („… Am Mac im Terminal: kassensturz check").
const FIX_WITH_COMMAND = /\s*(?:Am Mac(?: im Terminal)?|Im Terminal|Terminal)[^:.]*:\s*(kassensturz(?: [a-z0-9-]{1,24}){1,4})\.?\s*$/;

/**
 * One check (api-contract §3.19): `detail` (what it means), `fix` (one plain sentence), `command` (the
 * shared Mac block) and the technical `details` behind „Details" (lead decision 7). Fields from an older
 * server are tolerated: a command inside the fix sentence moves into the block.
 */
function checkRow(c) {
  const state = checkState(c);
  const tip = isTip(c);
  // A tip shows its fix and command like a warning; a plain ✓ shows neither.
  const shows = state !== "ok" || tip;
  const detail = text(c.detail);
  let fix = shows ? text(c.fix) : "";
  let command = shows ? macCommand(c.command) : null;
  if (shows && c.command === undefined) {
    const inline = FIX_WITH_COMMAND.exec(fix);
    if (inline) {
      command = macCommand(inline[1]);
      fix = fix.slice(0, inline.index).trim();
    }
  }
  const details = text(c.details).trim();
  const neutral = state === "ok" && c.neutral === true && !tip;
  const word = tip ? "Tipp" : neutral ? "Nichts zu tun" : { ok: "In Ordnung", warn: "Zum Ansehen", fail: "Problem", unknown: "Unklar" }[state];
  const detailsId = `ms-details-${++seq}`;
  // „So geht das am Mac" and „Details" share one line: the page stays short (W02).
  const links = [command ? macHelpButton(command) : "", details ? html`<button type="button" class="btn plain ms-details-btn" data-ms-details aria-expanded="false" aria-controls="${detailsId}" aria-label="Details zu ${c.title}">Details${icon("chevron-down", { size: 12, stroke: 2.4, cls: "ms-details-chev" })}</button>` : ""];
  return html`<div class="item ms-check ${tip ? "ms-tip" : ""}" role="listitem">${checkDot(state, neutral, tip)}<span class="body">
      <span class="title">${c.title}<span class="sr-only">: ${word}</span></span>
      ${detail ? html`<span class="meta wrap ms-detail">${detail}</span>` : ""}
      ${fix ? html`<span class="ms-fix"><span class="ms-fix-label">${tip ? "Tipp:" : "Lösung:"}</span> ${fix}</span>` : ""}
      ${command ? commandBlock(command, { lead: "", help: false, cls: "ms-check-cmd" }) : ""}
      ${command || details ? html`<span class="ms-check-links">${links}</span>` : ""}
      ${details ? html`<span class="ms-details-text" id="${detailsId}" hidden>${details}</span>` : ""}
    </span></div>`;
}

function summaryCard(s, mode) {
  const modeListed = s.checks.some((c) => c.id === "mode" && checkState(c) !== "ok");
  let tone;
  let title;
  let line;
  if (!s.readable) {
    tone = "warning";
    title = "Selbstprüfung nicht lesbar";
    line = "Kassensturz konnte das Ergebnis gerade nicht anzeigen. Am Mac zeigt es dir die Selbstprüfung unter „Am Mac einstellen“.";
  } else if (s.fails.length) {
    tone = "critical";
    title = plural(s.fails.length, "Problem", "Probleme");
    line = "Behebe das bald am Mac. Wie, steht bei jedem Punkt.";
  } else if (s.looks.length) {
    tone = "warning";
    title = `${count(s.looks.length)} ${s.looks.length === 1 ? "Punkt" : "Punkte"} zum Ansehen`;
    line = "Kassensturz läuft. Sieh dir die Punkte unten an, wenn du Zeit hast.";
  } else {
    tone = "good";
    title = "Alles in Ordnung";
    line = `Alle ${count(s.oks.length)} Prüfungen ohne Befund.`;
  }
  const modeLine = mode === "mac" || modeListed ? "" : mode === "test-instance"
    ? "Das ist die Testversion mit Beispieldaten. Die Schutzmaßnahmen des Macs gelten hier nicht."
    : "Das ist eine Entwicklungsversion. Die Schutzmaßnahmen des Macs gelten hier nicht.";
  return html`<section class="card ms-summary ${tone}" aria-labelledby="ms-summary-title">
    <span class="ms-summary-icon ${tone}" aria-hidden="true">${icon(tone === "good" ? "shield" : tone === "critical" ? "exclamation-circle" : "triangle", { size: 28 })}</span>
    <div class="ms-summary-body"><p class="ms-summary-title" id="ms-summary-title">${title}</p><p class="ms-summary-text">${line}</p>${modeLine ? html`<p class="ms-summary-text">${modeLine}</p>` : ""}</div>
  </section>`;
}

/** A protective row that the test copy switches off (lead decision 3): shown, greyed, never sent. */
function offRow(title) {
  return html`<div class="item no-lead center ms-off" aria-disabled="true"><span class="body"><span class="title">${title}</span></span></div>`;
}

function emergencyBlock(emergency, test) {
  const last = emergency && typeof emergency === "object" ? emergency.last : null;
  const rows = [];
  let warning = "";
  if (last && typeof last === "object") {
    const items = emergencyStepItems(last.steps)
      .map(({ text: label, ok }) => html`<div class="item ms-step-result">${statusDot(ok ? "good" : "critical")}<span class="body"><span class="title">${label}</span></span></div>`);
    const meta = [whenText(last.since), last.by === "terminal" ? "am Mac" : "in der App", last.lifted_at ? "aufgehoben" : ""].filter(Boolean).join(" · ");
    rows.push(disclosure({ title: "Letzte Notfall-Sperre", meta, body: items.length ? items : html`<div class="item no-lead"><span class="body"><span class="meta">Keine Einzelheiten gespeichert.</span></span></div>`, id: "ms-emergency-steps" }));
    if (last.bank_pending === true && !last.bank_finished_at) {
      warning = html`<div class="callout warn ms-callout">${icon("triangle")}<div><div class="title">Bankfreigabe konnte nicht beendet werden</div>
        <div class="text">Beende sie unter Bankverbindungen mit „Freigabe beenden“ oder lösche die Application im Control Panel von Enable Banking.</div>
        <a class="btn small ms-callout-link" href="#/konten/verbindungen">Zu den Bankverbindungen</a></div></div>`;
    }
  }
  rows.push(test ? offRow("Notfall-Sperre auslösen") : row({ title: "Notfall-Sperre auslösen", action: "ms-emergency", kind: "danger", cls: "center" }));
  return html`<div class="ms-block ms-emergency">${head("Notfall-Sperre")}${warning}${group(rows, {
    footer: test ? TEST_OFF_EMERGENCY
      : "Handy verloren oder eine Anfrage in deiner Bank-App, die nicht von dir kommt? Die Notfall-Sperre beendet sofort alle Anmeldungen und Mitteilungen und sperrt deine Bank-Zugänge. Aufheben kannst du sie nur am Mac.",
  })}${test ? "" : commandBlock("kassensturz entsperren", { lead: "", cls: "ms-foot-cmd" })}</div>`;
}

/**
 * The devices that may open Kassensturz (api-contract §3.19 `devices`), read-only: they change only in the
 * Mac's Terminal, so there is no button here. The names are the owner's own device names (data, escaped).
 * Without devices the server's one sentence (`devices_note`) stands instead; nothing is guessed.
 */
function deviceRows(status, devicesCheck, mode) {
  const devices = list(status?.devices).filter((d) => d && typeof d === "object" && text(d.name));
  if (devices.length) {
    return devices.map((d) => {
      const os = text(d.os);
      const mac = d.this_mac === true;
      const meta = [mac ? "Dieser Mac" : "", os, d.last_seen ? `zuletzt ${agoShort(d.last_seen)}` : ""].filter(Boolean).join(" · ");
      const glyph = mac || /^mac/i.test(os) ? "laptop" : /^(ios|ipados|android)/i.test(os) ? "phone" : "shield";
      return html`<div class="item ms-device">${iconTile(glyph)}<span class="body"><span class="title">${text(d.name)}</span>${meta ? html`<span class="meta">${meta}</span>` : ""}</span></div>`;
    });
  }
  const note = text(status?.devices_note)
    || (devicesCheck ? text(devicesCheck.detail) : mode === "mac" ? "Noch nicht geprüft." : "Gibt es nur in der Installation auf deinem Mac.");
  return [row({ lead: iconTile("shield"), title: "Wer Kassensturz erreicht", meta: note, cls: "ms-multi" })];
}

/**
 * „Am Mac einstellen" (W02): what only the Mac's Terminal changes – the password, automatic unlocking after
 * a restart, the devices that may open Kassensturz and the self-check. Each with one plain sentence and the
 * shared command block (lead decision 6). The test copy has none of it.
 */
function macSheet({ test, mode, status, devicesCheck, settings }) {
  if (test) {
    return sheet("Am Mac einstellen", html`<p class="ms-sheet-text">Das stellst du in deinem Kassensturz am Mac ein – in der Testversion gibt es das nicht.</p>`, { detent: "auto", className: "ms-mac-sheet" });
  }
  const mac = mode === "mac";
  const autoUnlock = settings?.auto_unlock === true;
  const autoText = text(settings?.auto_unlock_text);
  return sheet("Am Mac einstellen", html`<div class="ms-mac">
      <p class="ms-sheet-text">Diese Einstellungen ändert nur der Mac. So kann sie niemand mit einem fremden Handy umstellen.</p>
      ${head("Passwort ändern")}
      <div class="group ms-cmd-group">${cmdItem("kassensturz passwort", MAC_ONLY)}</div>
      ${head("Nach einem Neustart")}
      ${group([
        row({ lead: iconTile("refresh"), title: "Automatisch entsperren", value: autoUnlock ? "An" : "Aus", kind: "setting" }),
        autoText ? html`<div class="item no-lead ms-note"><span class="body"><span class="meta wrap">${autoText}</span></span></div>` : "",
        mac ? cmdItem(`kassensturz auto-entsperren ${autoUnlock ? "aus" : "an"}`, `Umstellen: ${MAC_ONLY}`) : "",
      ])}
      ${head("Freigegebene Geräte")}
      ${group([...deviceRows(status, devicesCheck, mode), mac ? cmdItem("kassensturz geraete", `Geräte zulassen oder entfernen: ${MAC_ONLY}`) : ""],
        { footer: "Nur Geräte, die du am Mac zugelassen hast, erreichen Kassensturz überhaupt." })}
      ${head("Selbstprüfung")}
      <div class="group ms-cmd-group">${cmdItem("kassensturz check", "Dieselbe Prüfung wie hier, mit allen Einzelheiten.")}</div>
    </div>`, { detent: "large", className: "ms-mac-sheet" });
}

async function renderSicherheit(view, route, app) {
  // The self-check, the sessions and the settings must load: no guessing on this page.
  const [status, sessionsRaw, settings, emergency, push] = await Promise.all([
    api.get("/api/security/status"),
    api.get("/api/sessions"),
    api.get("/api/settings"),
    api.get("/api/emergency").catch(() => null),
    api.get("/api/push").catch(() => null),
  ]);
  const s = checkSummary(status);
  const mode = text(status?.mode);
  // The public test copy (lead decision 3): the Notfall-Sperre and „Auf allen Geräten abmelden" stay off.
  const test = mode === "test-instance" || app.state?.test_instance === true;
  const sessions = list(sessionsRaw).filter((x) => x && SESSION_ID.test(String(x.id)));
  const devicesCheck = s.checks.find((c) => c.id === "devices");
  const pushList = list(push?.devices);
  const unconfirmed = pushList.filter((d) => d && d.confirmed !== true).length;
  let idle = Number.isInteger(settings?.idle_lock_minutes) ? settings.idle_lock_minutes : 5;

  const sessionRow = (x) => {
    const meta = [x.current === true ? "Dieses Gerät" : "", text(x.device), x.last_used ? `zuletzt ${agoShort(x.last_used)}` : "", x.locked === true ? "gesperrt" : ""].filter(Boolean).join(" · ");
    return html`<div class="item no-lead ms-session"><span class="body"><span class="title">${text(x.label) || "Gerät"}</span>${meta ? html`<span class="meta wrap">${meta}</span>` : ""}</span>
      <button type="button" class="btn small" data-ms-end="${x.id}" data-current="${x.current === true ? "1" : "0"}">Abmelden</button></div>`;
  };

  const idleRow = () => menuRow({ title: "Automatisch sperren", value: plural(idle, "Minute", "Minuten"), action: "ms-idle", lead: iconTile("clock") });

  // Order (W02): self-check, Notfall-Sperre, devices, automatic lock, the Mac-only settings, Mitteilungen.
  mount(view, html`
    ${header(route, "Sicherheit", "Kassensturz prüft sich selbst. Was fehlt, behebst du am Mac – die App ändert daran nichts.")}
    ${summaryCard(s, mode)}
    ${s.fails.length ? html`<div class="ms-block">${head("Muss behoben werden")}<div class="group" role="list">${s.fails.map(checkRow)}</div></div>` : ""}
    ${s.looks.length ? html`<div class="ms-block">${head("Zum Ansehen")}<div class="group" role="list">${s.looks.map(checkRow)}</div></div>` : ""}
    ${s.oks.length ? html`<div class="ms-block">${s.fails.length || s.looks.length ? "" : head("Selbstprüfung")}<div class="group ms-oks">${disclosure({
      title: s.fails.length || s.looks.length ? "Alles andere ist in Ordnung" : "Alle Prüfungen",
      lead: statusDot("good"),
      // OWN-14: tips stay among the ok rows (never „zum Ansehen"), first in the list and named in the meta.
      meta: [plural(s.oks.length, "Prüfung", "Prüfungen"), s.oks.some(isTip) ? plural(s.oks.filter(isTip).length, "Tipp", "Tipps") : ""].filter(Boolean).join(" · "),
      body: html`<div role="list">${[...s.oks.filter(isTip), ...s.oks.filter((c) => !isTip(c))].map(checkRow)}</div>`,
      id: "ms-oks",
    })}</div></div>` : ""}
    ${foot("Kassensturz prüft das alle 10 Minuten.", "ms-footer-tight")}

    ${emergencyBlock(emergency, test)}

    <div class="ms-block">${head("Angemeldete Geräte")}${group([
      ...(sessions.length ? sessions.map(sessionRow) : [html`<div class="item no-lead"><span class="body"><span class="meta">Keine Anmeldung gefunden.</span></span></div>`]),
      test ? offRow("Auf allen Geräten abmelden") : row({ title: "Auf allen Geräten abmelden", action: "ms-everywhere", kind: "danger", cls: "center" }),
    ])}
      ${foot(test ? TEST_OFF_EVERYWHERE : "Nach 30 Tagen meldet sich jedes Gerät von selbst ab.")}
    </div>

    ${block("", [
      idleRow(),
      row({ lead: iconTile("laptop"), title: "Am Mac einstellen", meta: "Passwort, Neustart, Geräte", action: "ms-mac", kind: "setting", chevron: false, cls: "ms-mac-row" }),
    ], { footer: "Eine längere Sperrzeit bestätigst du mit deinem Passwort. Passwort, Neustart und Geräte stellst du nur am Mac ein." })}

    ${block("Mitteilungen", [
      row({ lead: iconTile("bell"), title: "Geräte", value: unconfirmed ? "" : pushList.length ? count(pushList.length) : "Keine", end: unconfirmed ? tag("warning", `${count(unconfirmed)} unbestätigt`) : undefined, href: "#/einstellungen/mitteilungen", kind: "setting" }),
    ], { footer: "Beträge in Mitteilungen siehst du nur auf Geräten, die du unter Einstellungen › Mitteilungen bestätigt hast." })}

    ${settings?.data_dir ? html`<div class="ms-block ms-desktop">${head("Datenordner")}${group([html`<div class="item no-lead ms-cmd-item"><span class="body">
        <span class="meta wrap">Ordner auf deinem Mac:</span>
        <span class="cmd-row"><code class="cmd-text">${text(settings.data_dir)}</code><button type="button" class="btn small cmd-copy" data-ms-copy="${text(settings.data_dir)}" aria-label="Pfad kopieren">Kopieren</button></span></span></div>`],
      { footer: "Hier liegen deine Datenbank und die Protokolle, nur auf deinem Mac." })}</div>` : ""}`);

  on(view, "click", "[data-action=ms-mac]", () => macSheet({ test, mode, status, devicesCheck, settings }));
  on(view, "click", "[data-ms-details]", (_event, button) => {
    const box = document.getElementById(button.getAttribute("aria-controls") || "");
    if (!box) return;
    box.hidden = !box.hidden;
    button.setAttribute("aria-expanded", box.hidden ? "false" : "true");
  });

  on(view, "click", "[data-action=ms-idle]", async (_event, button) => {
    const options = IDLE_CHOICES.includes(idle) ? IDLE_CHOICES : [...IDLE_CHOICES, idle].sort((a, b) => a - b);
    const picked = await menu(button, options.map((n) => ({ value: n, label: `nach ${plural(n, "Minute", "Minuten")}`, checked: n === idle })), { label: "Automatisch sperren" });
    if (!Number.isInteger(picked) || picked === idle) return;
    try {
      await api.patch("/api/settings", { idle_lock_minutes: picked }, { confirmText: "Eine längere Sperrzeit bestätigst du mit deinem Passwort." });
    } catch (error) {
      if (!error?.cancelled) showError(error);
      return;
    }
    idle = picked;
    replaceRow(button, idleRow());
    toast(`Sperrt nach ${plural(idle, "Minute", "Minuten")}.`);
  });

  on(view, "click", "[data-ms-end]", async (_event, button) => {
    const id = button.dataset.msEnd;
    if (!SESSION_ID.test(String(id))) return;
    const own = button.dataset.current === "1";
    const answer = await actionSheet({
      title: own ? "Dieses Gerät abmelden?" : "Gerät abmelden?",
      message: own
        ? "Kassensturz löscht dann alles, was es auf diesem Gerät gespeichert hat. Wieder hinein kommst du mit deinem Passwort."
        : "Das Gerät muss sich danach mit dem Passwort neu anmelden. Seine Mitteilungen enden auch.",
      actions: [{ label: "Abmelden", value: true, danger: true }],
    });
    if (answer !== true) return;
    await busy(button, async () => {
      try {
        await endSession(id); // the own session wipes this device and never settles
      } catch (error) {
        if (!error?.cancelled) showError(error);
        return;
      }
      toast("Abgemeldet.");
      app.refresh();
    });
  });

  // On the test copy both rows are plain text: nothing here calls the endpoints (a 403 would show its detail).
  if (!test) {
    on(view, "click", "[data-action=ms-everywhere]", () => everywhereSheet());
    on(view, "click", "[data-action=ms-emergency]", async (_event, button) => {
      const answer = await actionSheet({
        title: "Notfall-Sperre auslösen?",
        message: "Beendet sofort alle Anmeldungen und Mitteilungen auf allen Geräten, sperrt deine gespeicherten Bank-Zugänge und beendet die Bankfreigabe. Aufheben kannst du sie nur am Mac.",
        actions: [{ label: "Notfall-Sperre auslösen", value: true, danger: true }],
      });
      if (answer !== true) return;
      await busy(button, async () => {
        try {
          await emergencyLock(); // on success the shell shows the result with every step; never settles
        } catch (error) {
          if (!error?.cancelled) showError(error);
        }
      });
    });
  }
  return null;
}

function everywhereSheet() {
  const s = sheet("Auf allen Geräten abmelden", html`<div class="ms-form">
      <p class="ms-sheet-text">Alle Geräte, auch dieses, werden abgemeldet und müssen sich mit dem Passwort neu anmelden. Alle Geräte für Mitteilungen werden entfernt. Deine Daten bleiben erhalten.</p>
      <div class="group">${switchRow({ name: "rotate", label: "Apple-Pay-Link beenden", help: "Der alte Link im Kurzbefehl funktioniert dann nicht mehr. Einen neuen erstellst du unter Apple Pay mit „Link erstellen“.", checked: true })}</div>
    </div>`, {
    detent: "auto",
    foot: html`<button type="button" class="btn danger filled block" data-ms-everywhere-go>Überall abmelden</button>`,
  });
  on(s.element, "click", "[data-ms-everywhere-go]", (_event, button) => busy(button, async () => {
    const rotate = $("input[name=rotate]", s.element)?.checked !== false;
    try {
      await logoutEverywhere({ rotateWallet: rotate }); // wipes this device and reloads
    } catch (error) {
      if (!error?.cancelled) showError(error);
    }
  }));
}

// ---------------------------------------------------------------------------- Hilfe

const TERMS = [
  ["Noch frei", "Was du bis zum nächsten Gehalt noch ausgeben kannst, nachdem Miete, Abos und Sparraten bis dahin abgezogen sind."],
  ["Bilanz", "Was in einem Gehaltsmonat reinkam minus was rausging. Gespartes zählt nicht als Ausgabe."],
  ["Rein und raus", "Was in einem Gehaltsmonat auf deine Konten kam und was rausging. Geld zwischen deinen eigenen Konten zählt nicht."],
  ["Gehaltsmonat", "Die Zeit von einem Gehaltseingang bis zum Tag vor dem nächsten, zum Beispiel 27. Nov. – 23. Dez."],
  ["Alltagskonten", "Die Konten, von denen du im Alltag bezahlst. Sie zählen für „Noch frei“."],
  ["Rücklagen", "Tagesgeld und anderes Erspartes. Es zählt zum Vermögen, aber nicht zu „Noch frei“."],
  ["Feste Kosten", "Alles, was regelmäßig abgebucht wird: Miete, Versicherungen, Abos."],
  ["Flexible Ausgaben", "Alles außerhalb deiner Verträge, zum Beispiel Einkäufe und Essen."],
  ["Puffer", "Betrag, unter den deine Alltagskonten nie fallen sollen. Er wird von „Noch frei“ abgezogen."],
  ["Rücklage für Jahresverträge", "Was du jeden Monat für Verträge beiseitelegst, die nur ein paar Mal im Jahr abgebucht werden."],
  ["Zwischen deinen Konten", "Geld, das von einem deiner Konten auf ein anderes geht. Es zählt weder als Einnahme noch als Ausgabe."],
  // SW-02: the rule the server follows once a Bargeld-Konto exists
  ["Bargeld-Konto", "Ein Konto, das du selbst führst. Mit einem Bargeld-Konto zählen Abhebungen nicht mehr als Ausgabe – sie füllen dein Bargeld auf, sobald deine Bank sie bucht. Zähl darum Geld aus einer Abhebung, die noch nicht unter Buchungen steht, beim Anlegen nicht mit. Trag deine Bargeld-Ausgaben mit dem Plus unter Buchungen ein."],
  ["Gemeinschaftskonto", "Ein Konto, das du mit deiner Partnerin oder deinem Partner teilst. Es trägt das Zeichen „Gemeinsam“."],
  ["üblich", "Der Schnitt der letzten 6 Gehaltsmonate. Im laufenden Gehaltsmonat zählen flexible Ausgaben bis zum gleichen Tag und Verträge nach ganzen Gehaltsmonaten."],
  ["vorgemerkt", "Eine Buchung, die die Bank schon kennt, aber noch nicht abgeschlossen hat."],
  ["nicht mitgezählt", "Eine Buchung, die du aus allen Summen genommen hast – sie bleibt sichtbar, aber grau."],
  ["Hinweise", "Was Kassensturz dir auffällt, zum Beispiel eine Preiserhöhung oder eine doppelte Abbuchung. Du findest sie in der Übersicht."],
  ["Kontowecker", "Kassensturz sagt dir Bescheid, wenn ein Alltagskonto unter eine Grenze fällt – im Konto einstellen."],
  ["Stichwörter", "Eigene Etiketten wie „Urlaub Kreta“; ein Tipp zeigt alle Buchungen damit und die Summe."],
  ["Notgroschen", "Wie viele Monate deine Alltagskonten und Rücklagen deine üblichen Ausgaben decken."],
  ["Sparer-Pauschbetrag", "So viel Zinsen und Dividenden im Jahr bleiben steuerfrei: 1.000 €, zusammen veranlagt 2.000 €."],
  ["Kündigungsfrist", "Bis wann du spätestens kündigen musst, damit ein Vertrag zum Ende der Laufzeit ausläuft."],
  ["Sonderkündigungsrecht", "Nach einer Preiserhöhung darfst du meist kündigen, bis die neuen Preise gelten – auch vor dem Laufzeitende."],
];

async function renderHilfe(view, route) {
  const rule = (sample, title, meta) => html`<div class="item ms-rule"><span class="ms-sample">${sample}</span><span class="body"><span class="title">${title}</span>${meta ? html`<span class="meta wrap">${meta}</span>` : ""}</span></div>`;
  mount(view, html`
    ${header(route, "So funktioniert Kassensturz", "Drei Regeln und die wichtigsten Begriffe. Mehr musst du nicht wissen.")}
    ${block("Die drei Regeln", [
      rule(html`<button type="button" class="btn small" data-ms-sample>Tippen</button>`, "Blaue Schrift und blaue Knöpfe kannst du tippen.", "Knöpfe, Links, Schalter und der aktive Tab sind blau. In Diagrammen zeigt Blau nur Werte."),
      rule(tag("good", "im Plan"), "Ein Symbol mit einem Wort zeigt einen Zustand.", "Zum Beispiel ✓ „Reicht bis zum Gehalt“ oder ! „wird knapp“. Nie nur eine Farbe."),
      rule(html`<span class="ms-sample-row"><span>Mehr</span>${CHEVRON}</span>`, "Ein Pfeil › öffnet eine neue Seite.", ""),
    ], { footer: "Ein Betrag mit „−“ ist Geld, das rausgeht, ein grüner mit „+“ Geld, das reinkommt. Graue Beträge zählen nicht mit, etwa Geld zwischen deinen Konten. Rot ist ein Betrag nur, wenn ein Konto im Minus ist oder ein Budget überschritten ist." })}
    ${block("Begriffe", TERMS.map(([term, meaning]) => html`<div class="item no-lead ms-term"><span class="body"><span class="title">${term}</span><span class="meta wrap">${meaning}</span></span></div>`))}
    ${block("Darauf kannst du dich verlassen", [
      row({ lead: iconTile("lock"), title: "Kassensturz kann kein Geld bewegen.", meta: "Es liest deine Konten nur. Kein Auftrag an deine Bank geht von hier aus.", cls: "ms-multi" }),
      row({ lead: iconTile("shield"), title: "Kassensturz fragt nie nach PIN, Code oder Bank-Passwort.", meta: "Fragt etwas danach, ist es nicht Kassensturz: nichts eingeben und die Notfall-Sperre auslösen.", cls: "ms-multi" }),
      row({ lead: iconTile("home"), title: "Deine Daten bleiben bei dir.", meta: "Sie liegen auf deinem Mac. Die App lädt nichts von fremden Servern und speichert auf dem Handy keine Kontodaten.", cls: "ms-multi" }),
    ])}
    <div class="ms-block"><button type="button" class="btn block" data-action="ms-welcome">Einführung noch einmal ansehen</button></div>`);
  on(view, "click", "[data-ms-sample]", () => toast("Genau so sieht ein Knopf aus."));
  on(view, "click", "[data-action=ms-welcome]", () => showWelcome({ replay: true }));
  return null;
}

// Exported for pages/mitteilungen.js (same package): the shared look of this package.
export { block, cmdItem, foot, head, header, menuRow };
