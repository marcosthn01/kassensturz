// Bankverbindungen, the connect assistant and Apple Pay (design-spec §5.12, §7.4; security-model §3.3, §3.4,
// §3.15, §3.21, §3.24; api-contract §2.13, §3.12, §3.18, §3.20).
//
//   #/konten/verbindungen       „Sind alle meine Konten verbunden und aktuell?" (?edit=ID, ?login=ID: manage sheet)
//   #/konten/verbinden          the same list with the connect assistant on top (?bank=dkb opens that bank)
//   #/einstellungen/applepay    Apple Pay: the link (shown once, after „Link erneuern"), steps, cards, payments
//
// Read-only by construction. There is no field for a password, PIN, key, IBAN or mail address anywhere
// on these pages. A bank connection is created only on the Mac (`kassensturz bank`); the app shows its
// status and can start the consent at the bank (only while the server says `renewal_allowed`), sync,
// end the consent, rename, switch automatic syncing and remove it. Trade Republic and the DKB card come
// in only as CSV exports, the Yahoo receipts only through the separate fetcher set up in the Terminal.
// Bank and merchant names and every server text are rendered as text through html`` (escaped).

import { api, confirmPassword } from "../lib/api.js";
import {
  actionSheet, amountInput, busy, copyText, emptyState, GLYPH, group, hold, html, icon, iconTile, menu, monogram, mount, on, pageHeader, row,
  searchField, sheet, showError, skeleton, switchRow, tag, toast,
} from "../lib/dom.js";
import { ACCOUNT_TYPES, agoShort, centsToInput, dateShortDE, eur, isoDate, parseEuro, relDay } from "../lib/format.js";
import { followJob } from "../lib/jobs.js";
import { accounts as loadAccounts, commandBlock, invalidateCaches, macCommand, openTransaction } from "../lib/shared.js";

export const css = "verbindungen";
export const shell = 2;

export async function render(view, route, app) {
  if (route.parts[0] === "einstellungen") return renderApplePay(view, route, app);
  return renderConnections(view, route, app);
}

// ============================================================================ shared bits

const DAY = 86400000;
const RENEW_DAYS = 14;
const POLL_MS = 3000;
const CONSENT_WAIT_MS = 15 * 60000;
const list = (value) => (Array.isArray(value) ? value : []);
const idOk = (value) => /^\d{1,9}$/.test(String(value ?? ""));
const isCents = (value) => typeof value === "number" && Number.isFinite(value);
const str = (value, fallback = "") => (typeof value === "string" && value.trim() ? value.trim() : fallback);
const command = macCommand;
const BANK_KEY = /^[a-z]{2,20}$/;
const NOTFALL = "#/einstellungen/sicherheit";
const PARTNER_FOOT = "Gemeinschaftskonten erkennt Kassensturz an zwei Kontoinhabern. Den Namen deiner Partnerin oder deines Partners trägst du unter Einstellungen › Angaben ein.";
const TEST_OFF = "In der Testversion sind Bankverbindungen aus. Echte Konten verbindest du in Kassensturz auf deinem Mac.";

/** A UTC timestamp from the server as a Date, or null. */
function moment(value) {
  const text = String(value || "");
  if (!text) return null;
  const date = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(text) ? text : `${text}Z`);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** „heute", „morgen", „in 5 Tagen" within a week, else „am 23. Dez.". */
function onDay(date) {
  const day = isoDate(date);
  const word = relDay(day);
  return word === dateShortDE(day) ? `am ${word}` : word;
}

/** Inline notice card (design-spec §4.30 „notice card"): soft status background, glyph, title, text. */
function notice({ tone = "info", glyph = "info", title = "", body = "", cls = "" } = {}) {
  return html`<div class="vb-notice ${tone} ${cls}">${icon(glyph, { size: 20 })}<div class="vb-notice-body">
    ${title ? html`<p class="vb-notice-title">${title}</p>` : ""}${body}</div></div>`;
}

// Terminal commands come from the server; only plain `kassensturz …` words are ever shown or copied, always
// in the shared block of lib/shared.js (commandBlock: one plain sentence, the command, „So geht das am Mac").

/** Numbered steps (design-spec §5.12.3 „numbered steps in a group"). */
function steps(items) {
  return html`<ol class="group vb-steps">${items.map((body, i) => html`<li class="item vb-step">
    <span class="vb-num" aria-hidden="true">${i + 1}</span><span class="body"><span class="vb-step-text">${body}</span></span></li>`)}</ol>`;
}

// „E‑Mail" with a non-breaking hyphen (U+2011): it never breaks after the „E" (W17).
const groupHead = (title) => html`<div class="group-head" role="heading" aria-level="3"><span>${String(title).replace(/E-Mail/g, "E\u2011Mail")}</span></div>`;
const heroGlyph = (name) => html`<span class="avatar lg monogram vb-glyph" aria-hidden="true">${icon(name)}</span>`;

function retryBlock(message, error) {
  return html`<div class="vb-error">${notice({
    tone: "alert", glyph: "exclamation-circle", title: message,
    body: html`<p class="vb-notice-text">${str(error?.message, "Versuch es gleich noch einmal.")}</p>`,
  })}<button type="button" class="btn small vb-retry" data-retry>${icon("refresh", { size: 16 })}Erneut versuchen</button></div>`;
}

// ============================================================================ connection status

function consentInfo(c) {
  const until = moment(c.valid_until);
  return {
    until,
    expired: Boolean(until && until.getTime() <= Date.now()),
    renewable: c.renewal_allowed === true,
    renewFrom: until ? new Date(until.getTime() - RENEW_DAYS * DAY) : null,
  };
}

const bankOf = (c) => str(c.bank, "DKB");

/** Monogram letters of a bank: short names as they are, two words as initials, else the first letter. */
function bankMark(name) {
  const text = str(name, "?");
  const words = text.split(/\s+/).filter(Boolean);
  if (words.length > 1) return words.slice(0, 3).map((w) => w[0]).join("");
  return text.length <= 3 ? text : text[0];
}
const nameOf = (c) => str(c.name, bankOf(c));
const isRunning = (c) => c.status_kind === "running";

/** May the consent be started from the app right now? Only inside the server's renewal window. */
function canConsent(c, ctx) {
  return !ctx.test && consentInfo(c).renewable && c.setup_complete !== false && c.status_kind !== "setup" && !isRunning(c);
}

// Calm words (lead decision 5): the bank only lets Kassensturz read, nothing here sounds like moving money.
const consentLabel = (c) => (consentInfo(c).until ? "Lesezugriff erneuern" : "Lesezugriff bei der Bank erlauben");

/** One status line per `status_kind` (api-contract §5.5). Unknown kinds never read as „Aktuell". */
function statusMeta(c, { full = false } = {}) {
  const k = consentInfo(c);
  const n = list(c.accounts).length;
  switch (c.status_kind) {
    case "running":
      return html`<span class="spinner vb-spin" aria-hidden="true"></span><span>Wird aktualisiert …</span>`;
    case "setup":
      return full ? tag("warning", "Einrichtung fehlt") : html`<span>Einrichtung am Mac fehlt</span>`;
    case "auth_needed":
      return tag("warning", k.until && k.expired ? "Freigabe abgelaufen" : "Freigabe nötig");
    case "error":
      return html`${tag("critical", "Fehler")}<span class="vb-err">${str(c.error_text, "Der letzte Abruf ist fehlgeschlagen.")}</span>`;
    case "new":
    case "ok":
      if (k.renewable && k.until && !k.expired) return tag("warning", full ? `Freigabe endet ${onDay(k.until)}` : "Freigabe endet bald");
      if (c.status_kind === "new") return html`<span>Noch nicht abgerufen</span>`;
      return html`<span class="vb-ok">${icon("check", { size: 13, stroke: 2.6 })}</span><span>Aktuell · ${agoShort(c.last_sync_at)}${n ? ` · ${n} ${n === 1 ? "Konto" : "Konten"}` : ""}</span>`;
    default:
      return html`<span>${str(c.error_text, "Zustand unbekannt")}</span>`;
  }
}

/** Row of the list: the whole row opens the manage sheet; „Erneuern" sits beside it, not inside. */
function connectionRow(c, ctx) {
  const k = consentInfo(c);
  const action = canConsent(c, ctx)
    ? html`<button type="button" class="btn small vb-conn-act" data-consent="${c.id}" aria-label="${k.until ? "Lesezugriff erneuern" : "Lesezugriff erlauben"}">${k.until ? "Erneuern" : "Erlauben"}</button>` : "";
  return html`<div class="item vb-conn">
    <button type="button" class="vb-conn-open" data-manage="${c.id}">
      ${monogram(bankMark(bankOf(c)))}
      <span class="body"><span class="title">${nameOf(c)}</span><span class="meta ${c.status_kind === "error" ? "vb-meta-wrap" : ""}">${statusMeta(c)}</span></span>
    </button>${action}
  </div>`;
}

// ============================================================================ #/konten/verbindungen

async function renderConnections(view, route, app) {
  mount(view, skeleton("list"));
  const back = route.parent || { label: "Konten", href: "#/konten" };
  const ctx = {
    app, view, back,
    test: Boolean(app.state?.test_instance),
    demo: Boolean(app.state?.demo),
    connections: [], settings: null, mail: null, alive: true,
  };
  const header = () => pageHeader({
    title: "Bankverbindungen",
    back,
    subtitle: html`<span class="vb-sub">${icon("lock", { size: 13 })}<span>Nur lesen: Kassensturz bewegt kein Geld.</span></span>`,
  });

  try {
    await load(ctx);
  } catch (error) {
    if (error?.cancelled) return null;
    mount(view, html`${header()}${retryBlock("Die Bankverbindungen konnten nicht geladen werden.", error)}`);
    const off = on(view, "click", "[data-retry]", () => app.refresh());
    return () => off();
  }
  ctx.draw = () => {
    if (view.isConnected) mount(view, html`${header()}${listBody(ctx)}`);
  };
  ctx.reload = async ({ passive = false } = {}) => {
    try {
      await load(ctx, { passive });
    } catch (error) {
      if (!passive && !error?.cancelled) showError(error);
      return;
    }
    ctx.draw();
    ctx.sheetPaint?.();
    schedulePoll();
  };
  ctx.draw();

  // A sync that already runs (scheduler, another device): watch it quietly until it ends.
  let pollTimer = null;
  const schedulePoll = () => {
    clearTimeout(pollTimer);
    if (!ctx.alive || !ctx.connections.some(isRunning)) return;
    pollTimer = setTimeout(() => ctx.alive && ctx.reload({ passive: true }), POLL_MS);
  };
  schedulePoll();

  const byId = (id) => ctx.connections.find((c) => String(c.id) === String(id));
  const offs = [
    on(view, "click", "[data-manage]", (_e, button) => openManage(byId(button.dataset.manage), ctx)),
    on(view, "click", "[data-consent]", (_e, button) => {
      const c = byId(button.dataset.consent);
      if (c) openConsent(c, ctx);
    }),
    on(view, "click", "[data-action=rhythm]", (_e, button) => chooseRhythm(button, ctx)),
  ];

  // Deep links: ?edit=ID (Hinweis „Bankfreigabe bald erneuern") and ?login=ID (attention rows) open the
  // manage sheet. Nothing opens the bank by itself: starting a consent always takes the owner's tap.
  const deep = route.query?.edit ?? route.query?.login;
  const assistant = route.parts[1] === "verbinden";
  if (assistant) {
    const key = BANK_KEY.test(String(route.query?.bank || "")) ? route.query.bank : null;
    if (!document.querySelector(".vb-assistant")) openAssistant(ctx, { bankKey: key });
  } else if (deep !== undefined && !document.querySelector(".vb-manage")) {
    const c = idOk(deep) ? byId(deep) : null;
    if (c) openManage(c, ctx, { fromLink: true });
    else {
      toast("Diese Bankverbindung gibt es nicht mehr.");
      clearDeepLink(app);
    }
  }

  return () => {
    ctx.alive = false;
    clearTimeout(pollTimer);
    offs.forEach((off) => off());
  };
}

async function load(ctx, { passive = false } = {}) {
  const opts = passive ? { passive: true } : undefined;
  const [connections, settings, mail] = await Promise.all([
    api.get("/api/connections", opts),
    api.get("/api/settings", opts).catch((error) => (error?.cancelled ? Promise.reject(error) : null)),
    api.get("/api/mail/status", opts).catch((error) => (error?.cancelled ? Promise.reject(error) : null)),
  ]);
  ctx.connections = list(connections).filter((c) => c && idOk(c.id));
  ctx.settings = settings && typeof settings === "object" ? settings : null;
  ctx.mail = mail && typeof mail === "object" ? mail : null;
}

function clearDeepLink(app) {
  // Only while the address is still this page: a sheet closed by a navigation must not touch the new route.
  if (/^#\/konten\/verbindungen\?/.test(location.hash) && /[?&](edit|login)=/.test(location.hash)) app.setQuery({});
}

function listBody(ctx) {
  const items = ctx.connections;
  // In a test copy bank connections are off: the way there is shown, but never as the main action.
  const connect = html`<a class="btn ${items.length || ctx.test ? "" : "primary"} block vb-connect" href="#/konten/verbinden">${icon("plus", { size: 17 })}Konto verbinden</a>`;
  const empty = html`<div class="group vb-empty">${emptyState({
    icon: "bank",
    title: "Noch keine Bankverbindung",
    text: ctx.test
      ? TEST_OFF
      : ctx.demo
        ? "Du siehst Beispieldaten. Deine echte DKB verbindest du einmal am Mac – danach kommen Umsätze von selbst."
        : "Deine DKB verbindest du einmal am Mac. Danach kommen Umsätze und Kontostände von selbst.",
  })}</div>`;
  return html`
    <div class="vb-list">
      ${items.length ? group(items.map((c) => connectionRow(c, ctx)), { cls: "vb-conns", footer: PARTNER_FOOT }) : empty}
      ${connect}
    </div>
    ${groupHead("Weitere Wege")}
    ${group([
      row({ lead: iconTile("upload"), title: "CSV-Datei importieren", meta: "Kreditkarte, Trade Republic & Co.", href: "#/einstellungen/import" }),
      row({ lead: iconTile(GLYPH.applePay), title: "Apple Pay", meta: "Kartenzahlungen sofort sehen", href: "#/einstellungen/applepay" }),
    ])}
    ${groupHead("E-Mail-Belege")}
    ${mailBlock(ctx.mail, { test: ctx.test })}
    ${items.length && ctx.settings ? html`${groupHead("Automatisch aktualisieren")}${group([rhythmRow(ctx)], {
      footer: "Ohne dich darf Kassensturz höchstens viermal am Tag bei der Bank abrufen – deshalb höchstens alle 6 Stunden, und nur, solange dein Mac wach ist.",
    })}` : ""}`;
}

// ---------------------------------------------------------------------------- automatic syncing

// What the backend offers (api-contract §3.16): a global switch `auto_sync` („Aus") and the rhythm
// `sync_hours` 6, 12 or 24 (null = 6). PSD2 allows at most four unattended fetches a day, so nothing shorter.
const RHYTHMS = [6, 12, 24];
const OFF = "off";

/** The rhythm in use: 6, 12 or 24 hours (anything else counts as the default 6). */
function currentHours(ctx) {
  const value = ctx.settings?.sync_hours;
  return RHYTHMS.includes(value) ? value : 6;
}

/** „Aus" only when the server says so (auto_sync false); a missing value is the default „an". */
const autoOff = (ctx) => ctx.settings?.auto_sync === false;

/** Hours of a connection's own unattended fetches (`auto_hours`), or null when automatic fetching is off for all. */
function connectionHours(c, ctx) {
  if (autoOff(ctx) || c.auto_hours === null) return null;
  return RHYTHMS.includes(c.auto_hours) ? c.auto_hours : currentHours(ctx);
}

function rhythmRow(ctx) {
  const value = autoOff(ctx) ? "Aus" : `alle ${currentHours(ctx)} Std.`;
  return row({ title: "Abrufen", value: html`${value}${icon("chevron-down", { size: 13, stroke: 2.4 })}`, action: "rhythm", kind: "setting", cls: "vb-pick" });
}

async function chooseRhythm(button, ctx) {
  const now = autoOff(ctx) ? OFF : currentHours(ctx);
  const choice = await menu(button, [
    { value: OFF, label: "Aus", checked: now === OFF },
    ...RHYTHMS.map((h, i) => ({ value: h, label: `Alle ${h} Stunden`, checked: h === now, separatorBefore: i === 0 })),
  ], { label: "Abrufen" });
  if (choice === undefined || choice === now) return;
  if (choice !== OFF && !RHYTHMS.includes(choice)) return;
  try {
    if (choice === OFF) {
      await api.patch("/api/settings", { auto_sync: false });
      toast("Automatisch abrufen ist aus. Aktualisieren kannst du weiter von Hand.");
    } else {
      await api.patch("/api/settings", { auto_sync: true, sync_hours: choice });
      toast(`Kassensturz ruft jetzt alle ${choice} Stunden ab.`);
    }
  } catch (error) {
    if (!error?.cancelled) showError(error);
  }
  await ctx.reload();
}

/** How long a consent may last at this bank: `consent_max_days` (1–180) when known, else the 180 days Kassensturz asks for. */
function consentDays(c) {
  const days = c?.consent_max_days;
  return Number.isInteger(days) && days >= 1 && days <= 180 ? days : 180;
}

// ---------------------------------------------------------------------------- E-Mail-Belege (api-contract §3.20)

const MAIL_TAGS = { ok: ["good", "Aktiv", undefined], waiting: ["neutral", "Wartet", "clock"], warn: ["warning", "Prüfen", undefined], off: ["neutral", "Aus", null] };
const MAIL_EXPLAIN = "Ein eigenes kleines Programm liest nur Kaufbelege aus deinem Yahoo-Postfach – es kann nur lesen. Das App-Passwort (ein Passwort nur für Kassensturz, das du bei Yahoo erzeugst) gibst du nur am Mac ein.";
const MAIL_DOES = "Kassensturz liest Belege aus deinem Yahoo-Postfach, nur lesend.";
const MAIL_COMMAND = "kassensturz yahoo einrichten";
/** Outside the Mac install the receipts are off (W24): say where they are set up instead of a dead end. */
const mailOffText = (test) => (test
  ? "In der Testversion aus – in deinem Kassensturz am Mac richtest du das einmal ein."
  : "Nur in deiner Mac-Installation – dort richtest du das einmal ein.");
// The server masks the address („m…@yahoo.de"); anything that does not look masked is not shown.
const MASKED = /^[^\s@…]{1,3}…@[A-Za-z0-9.-]{3,80}$/;

/** Status of the Yahoo receipts fetcher: no form, no button that runs anything – only text and the command. */
function mailBlock(m, { test = false } = {}) {
  if (!m) {
    return group([row({ lead: iconTile("mail"), title: "Yahoo-Postfach", meta: "Der Status lässt sich gerade nicht laden." })], { footer: MAIL_EXPLAIN });
  }
  const available = m.available === true;
  const configured = available && m.configured === true;
  const state = available ? (MAIL_TAGS[m.state] ? m.state : "warn") : null;
  const [tone, word, glyph] = state ? MAIL_TAGS[state] : [null, "", null];
  const address = configured && typeof m.address === "string" && MASKED.test(m.address) ? m.address : "";
  const meta = !available ? mailOffText(test) : configured ? address || "Eingerichtet" : "Nicht eingerichtet";
  const textLine = str(m.text);
  const error = str(m.error);
  const imported = Number.isInteger(m.imported) && m.imported > 0 ? m.imported : 0;
  const rows = [row({ lead: iconTile("mail"), title: "Yahoo-Postfach", meta, end: tone ? tag(tone, word, glyph) : undefined, cls: "vb-mail-head" })];
  if (configured && textLine) rows.push(html`<div class="item no-lead vb-mail-text"><p>${textLine}</p></div>`);
  if (configured && imported) rows.push(row({ title: "Belege in Kassensturz", value: String(imported), kind: "setting" }));
  return html`${group(rows)}
    ${configured && error && !textLine.includes(error) ? notice({ tone: "warn", glyph: "triangle", body: html`<p class="vb-notice-text">${error}</p>`, cls: "vb-mail-error" }) : ""}
    ${available ? commandBlock(command(m.command) || (configured ? null : MAIL_COMMAND), { cls: "vb-cmd" }) : ""}
    <p class="section-foot">${MAIL_EXPLAIN}</p>`;
}

// ============================================================================ manage sheet (§5.12.1)

function accountRow(a) {
  const balance = isCents(a.balance_cents) ? a.balance_cents : null;
  return row({
    title: str(a.name, "Konto"),
    titleGlyph: a.shared ? html`<span class="shared-glyph" role="img" aria-label="Gemeinschaftskonto">${icon("shared", { size: 14 })}</span>` : null,
    meta: ACCOUNT_TYPES[a.type] || "Konto",
    amount: balance === null ? "–" : eur(balance),
    amountTone: balance !== null && balance < 0 && a.type !== "credit" ? "alert" : "",
    href: `#/konten/${Number(a.id)}`,
  });
}

function consentFoot(c, k) {
  if (!k.until) return `Ohne Freigabe kann Kassensturz nichts abrufen. Sie gilt höchstens ${consentDays(c)} Tage, und Kassensturz kann damit nur lesen.`;
  if (k.expired) return "Die Freigabe ist abgelaufen. Erneuere sie, damit Kassensturz wieder abrufen kann.";
  if (k.renewable) return `Die Freigabe endet ${onDay(k.until)}. Erneuere sie, damit Kassensturz weiter abrufen kann.`;
  return `Erneuern kannst du sie ab ${dateShortDE(isoDate(k.renewFrom)).replace(/\.$/, "")}. Zu einem anderen Zeitpunkt bittet dich Kassensturz nie um eine Freigabe.`;
}

function manageBody(c, ctx) {
  const k = consentInfo(c);
  const setup = c.status_kind === "setup";
  const accounts = list(c.accounts).filter((a) => a && idOk(a.id));
  const hours = connectionHours(c, ctx);
  const allOff = autoOff(ctx) || c.auto_hours === null;
  const consentRows = [row({ title: "Gültig bis", value: k.until ? dateShortDE(isoDate(k.until)) : "Keine Freigabe", kind: "setting" })];
  if (k.until && !k.expired && !ctx.test) consentRows.push(row({ title: "Freigabe beenden", action: "revoke", kind: "danger", cls: "center" }));
  return html`
    <div class="vb-hero">${monogram(bankMark(bankOf(c)), { size: 56 })}
      <p class="vb-hero-status ${c.status_kind === "error" ? "is-error" : ""}">${statusMeta(c, { full: true })}</p></div>
    ${setup ? html`${notice({
      tone: "info", glyph: "info", title: "Die Einrichtung am Mac ist noch nicht fertig.",
      body: html`<p class="vb-notice-text">Danach erlaubst du hier den Lesezugriff bei der Bank.</p>`,
    })}${commandBlock("kassensturz bank", { cls: "vb-cmd" })}` : html`${groupHead("Freigabe bei der Bank")}${group(consentRows, { footer: consentFoot(c, k) })}`}
    ${accounts.length ? html`${groupHead("Konten")}${group(accounts.map(accountRow))}` : ""}
    ${groupHead(setup ? "Verbindung" : "Abruf")}
    ${group([
      setup ? "" : switchRow({
        name: "auto_sync",
        label: "Automatisch abrufen",
        help: allOff ? "Zurzeit für alle Bankverbindungen aus (unter „Automatisch aktualisieren“)." : hours ? `Alle ${hours} Stunden, solange dein Mac wach ist` : "Solange dein Mac wach ist",
        checked: c.auto_sync === true,
        disabled: ctx.test,
      }),
      row({ title: "Name", value: nameOf(c), action: "rename", kind: "setting", cls: "vb-name-row" }),
    ])}
    ${ctx.test ? "" : group([row({ title: "Verbindung entfernen", action: "remove", kind: "danger", cls: "center" })], { cls: "vb-remove" })}`;
}

function manageFoot(c, ctx) {
  const k = consentInfo(c);
  if (ctx.test || c.status_kind === "setup") return "";
  const syncable = Boolean(k.until && !k.expired);
  if (isRunning(c)) return html`<button type="button" class="btn block" disabled><span class="spinner" aria-hidden="true"></span>Wird aktualisiert …</button>`;
  if (canConsent(c, ctx)) {
    return html`<button type="button" class="btn primary block" data-action="consent">${consentLabel(c)}</button>
      ${syncable ? html`<button type="button" class="btn plain" data-action="sync">Jetzt aktualisieren</button>` : ""}`;
  }
  return syncable ? html`<button type="button" class="btn block" data-action="sync">${icon("refresh", { size: 17 })}Jetzt aktualisieren</button>` : "";
}

function openManage(c, ctx, { fromLink = false } = {}) {
  if (!c) return;
  const id = c.id;
  const current = () => ctx.connections.find((x) => String(x.id) === String(id));
  const s = sheet(nameOf(c), html`<div data-manage-body></div>`, {
    detent: "large",
    className: "vb-manage",
    foot: html`<span hidden></span>`,
    onClose: () => {
      if (ctx.sheetPaint === paint) ctx.sheetPaint = null;
      if (fromLink) clearDeepLink(ctx.app);
    },
  });
  const body = s.element.querySelector("[data-manage-body]");
  function paint() {
    const now = current();
    if (!now) {
      s.close();
      return;
    }
    s.setTitle(nameOf(now));
    mount(body, manageBody(now, ctx));
    const foot = manageFoot(now, ctx);
    mount(s.foot, foot || html`<span hidden></span>`);
    s.foot.hidden = !foot;
  }
  ctx.sheetPaint = paint;
  paint();

  on(s.element, "click", "[data-action=consent]", () => {
    const now = current();
    if (now) openConsent(now, ctx);
  });
  on(s.element, "click", "[data-action=sync]", (_e, button) => syncNow(current(), ctx, button));
  on(s.element, "click", "[data-action=revoke]", () => revokeConsent(current(), ctx));
  on(s.element, "click", "[data-action=rename]", () => openRename(current(), ctx));
  on(s.element, "click", "[data-action=remove]", () => removeConnection(current(), ctx, s));
  on(s.element, "change", "input[name=auto_sync]", async (_e, input) => {
    const wanted = input.checked;
    const release = hold(input);
    try {
      await api.patch(`/api/connections/${Number(id)}`, { auto_sync: wanted });
      toast(wanted ? "Automatischer Abruf ist an." : "Automatischer Abruf ist aus.");
      await ctx.reload();
    } catch (error) {
      input.checked = !wanted;
      if (!error?.cancelled) showError(error);
    } finally {
      release();
    }
  });
}

// ---------------------------------------------------------------------------- actions

async function syncNow(c, ctx, button) {
  if (!c) return;
  let job;
  try {
    job = await busy(button, () => api.post(`/api/connections/${Number(c.id)}/sync`));
  } catch (error) {
    if (!error?.cancelled) showError(error);
    return;
  }
  await ctx.reload({ passive: true });
  if (job && job.id) {
    await followJob(job);
    await ctx.reload({ passive: true });
  }
}

/** „Freigabe beenden" (no step-up: it only protects). A locked vault asks for the password once. */
async function revokeConsent(c, ctx) {
  if (!c) return;
  const bank = bankOf(c);
  const choice = await actionSheet({
    title: "Freigabe beenden?",
    message: `Kassensturz ruft danach nichts mehr von der ${bank} ab, bis du wieder freigibst. Deine Buchungen bleiben.`,
    actions: [{ label: "Freigabe beenden", value: true, danger: true }],
  });
  if (choice !== true) return;
  const send = () => api.post(`/api/connections/${Number(c.id)}/revoke`, {}, { stepUp: false });
  let result;
  try {
    result = await send();
  } catch (error) {
    if (error?.status === 423 && error.data?.result === "not_revoked") {
      const ok = await confirmPassword({ text: "Zum Beenden der Freigabe braucht Kassensturz einmal dein Passwort." });
      if (!ok) return;
      try {
        result = await send();
      } catch (again) {
        if (!again?.cancelled) showError(again);
        return;
      }
    } else {
      if (!error?.cancelled) showError(error);
      await ctx.reload({ passive: true });
      return;
    }
  }
  toast(result?.result === "revoked" ? "Freigabe beendet. Kassensturz ruft nichts mehr ab." : "Es bestand keine Freigabe mehr.");
  await ctx.reload();
}

function openRename(c, ctx) {
  if (!c) return;
  const original = nameOf(c);
  const s = sheet("Name ändern", html`
    <form class="form-group" data-rename novalidate>
      <div class="form-row"><label for="vb-name">Name</label>
        <input id="vb-name" name="name" type="text" maxlength="60" value="${original}" autocomplete="off" autocapitalize="words" enterkeyhint="done" spellcheck="false" autofocus></div>
    </form>
    <p class="field-error vb-field-error" data-error hidden></p>
    <p class="section-foot">So heißt die Verbindung in Kassensturz.</p>`, {
    detent: "auto",
    lead: { label: "Abbrechen", action: (sheetApi) => sheetApi.close() },
    trail: { label: "Sichern", strong: true, action: () => save() },
  });
  const form = s.element.querySelector("[data-rename]");
  const input = form.elements.name;
  const error = s.element.querySelector("[data-error]");
  let saving = false;
  const save = async () => {
    if (saving) return;
    const name = input.value.trim();
    if (!name || name.length > 60) {
      error.textContent = "Bitte einen Namen mit 1 bis 60 Zeichen eingeben.";
      error.hidden = false;
      input.setAttribute("aria-invalid", "true");
      return;
    }
    if (name === original) {
      s.close();
      return;
    }
    saving = true;
    try {
      await api.patch(`/api/connections/${Number(c.id)}`, { name }, { confirmText: "Den Namen einer Bankverbindung änderst du mit deinem Passwort." });
      s.markClean();
      s.close();
      toast("Name geändert.");
      await ctx.reload();
    } catch (failure) {
      if (!failure?.cancelled) {
        error.textContent = failure?.message || "Das hat nicht geklappt.";
        error.hidden = false;
      }
    } finally {
      saving = false;
    }
  };
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    save();
  });
}

async function removeConnection(c, ctx, manageSheet) {
  if (!c) return;
  const choice = await actionSheet({
    title: "Verbindung entfernen?",
    message: "Deine Buchungen bleiben erhalten.",
    actions: [
      { label: "Entfernen", value: "keep", danger: true },
      { label: "Entfernen und Buchungen löschen", value: "delete", danger: true },
    ],
  });
  if (choice !== "keep" && choice !== "delete") return;
  let result;
  try {
    result = await api.del(`/api/connections/${Number(c.id)}?delete_data=${choice === "delete" ? "true" : "false"}`, {
      confirmText: "Eine Bankverbindung entfernst du mit deinem Passwort.",
    });
  } catch (error) {
    if (!error?.cancelled) showError(error);
    return;
  }
  manageSheet?.close();
  invalidateCaches();
  if (result?.bank === "not_revoked") {
    toast("Verbindung entfernt. Die Freigabe bei der Bank ließ sich nicht beenden – lösch die Application im Control Panel von Enable Banking.", { error: true, timeout: 10000 });
  } else {
    toast(choice === "delete" ? "Verbindung und Buchungen entfernt." : "Verbindung entfernt.");
  }
  await ctx.reload();
}

// ============================================================================ consent sheet (security-model §3.4)

/** The authorisation address must be https on enablebanking.com (api-contract §3.12); anything else is refused. */
function bankUrl(value) {
  try {
    const url = new URL(String(value || ""));
    const host = url.hostname.toLowerCase();
    if (url.protocol !== "https:" || url.username || url.password || url.port) return null;
    if (host !== "enablebanking.com" && !host.endsWith(".enablebanking.com")) return null;
    return url.href;
  } catch {
    return null;
  }
}

function consentRule(bank) {
  // Wording fixed by security-model §3.4 (MUST); only the bank name changes for other banks.
  return notice({
    tone: "warn", glyph: "shield", title: "Darauf achtest du",
    body: html`<p class="vb-notice-text">Bei dieser Freigabe zeigt die ${bank}-App nur einen Zugriff auf Kontoinformationen – nie einen Betrag, einen Empfänger oder eine Überweisung. Steht dort ein Betrag: ablehnen und hier die Notfall-Sperre wählen.</p>
      <a class="vb-notice-link" href="${NOTFALL}">Zur Notfall-Sperre</a>`,
    cls: "vb-rule",
  });
}

function openConsent(c, ctx) {
  if (!c || !canConsent(c, ctx)) return;
  const id = c.id;
  const bank = bankOf(c);
  const before = c.valid_until || null;
  const renewing = Boolean(consentInfo(c).until);
  let timer = null;
  let started = 0;
  let closed = false;
  const onVisible = () => {
    if (document.visibilityState === "visible") check();
  };
  const stop = () => {
    clearTimeout(timer);
    timer = null;
    document.removeEventListener("visibilitychange", onVisible);
  };
  // Short titles: the bank's name stands right below in the sheet hero (no „…" at larger text sizes).
  const s = sheet(renewing ? "Lesezugriff erneuern" : "Lesezugriff erlauben", html`<div data-consent-body></div>`, {
    detent: "large",
    className: "vb-consent",
    foot: html`<span hidden></span>`,
    onClose: () => {
      closed = true;
      stop();
    },
  });
  const body = s.element.querySelector("[data-consent-body]");
  const hero = html`<div class="vb-hero">${monogram(bankMark(bank), { size: 56 })}<p class="vb-hero-name">${bank}</p>
    <p class="vb-hero-status"><span>Nur lesen · gilt höchstens ${consentDays(c)} Tage</span></p></div>`;

  const intro = () => {
    mount(body, html`${hero}
      ${steps([
        html`Du meldest dich direkt auf der Seite der ${bank} an – nicht in Kassensturz.`,
        html`Die ${bank}-App fragt nach einer Freigabe zum Lesen deiner Konten. Prüf sie und bestätige.`,
        html`Danach geht es hier von selbst weiter, und Kassensturz lädt deine Umsätze.`,
      ])}
      ${consentRule(bank)}`);
    mount(s.foot, html`<button type="button" class="btn primary block" data-go>Weiter zur ${bank}</button>`);
  };

  const failed = (title, text) => {
    mount(body, html`${hero}${notice({ tone: "alert", glyph: "exclamation-circle", title, body: html`<p class="vb-notice-text">${text}</p>` })}`);
    mount(s.foot, html`<button type="button" class="btn block" data-close>Schließen</button>`);
  };

  const ready = (url) => {
    mount(body, html`${hero}
      <p class="vb-lead">Die Seite der ${bank} öffnet sich in Safari. Melde dich dort an und bestätige in der ${bank}-App – danach kommst du hierher zurück.</p>
      ${consentRule(bank)}`);
    mount(s.foot, html`<a class="btn primary block" href="${url}" target="_blank" rel="noopener noreferrer" data-bank-link>Zur ${bank}</a>
      <button type="button" class="btn plain" data-close>Abbrechen</button>`);
  };

  const waiting = (url) => {
    mount(body, html`${hero}
      <div class="vb-wait" role="status"><span class="spinner" aria-hidden="true"></span><p class="vb-wait-title">Warte auf die Freigabe …</p>
        <p class="vb-wait-text">Bestätige in der ${bank}-App. Danach geht es hier von selbst weiter.</p></div>
      ${consentRule(bank)}`);
    mount(s.foot, html`<a class="btn block" href="${url}" target="_blank" rel="noopener noreferrer" data-bank-link>Seite der ${bank} noch einmal öffnen</a>
      <button type="button" class="btn plain" data-close>Schließen</button>`);
    if (!started) {
      started = Date.now();
      document.addEventListener("visibilitychange", onVisible);
      timer = setTimeout(check, POLL_MS);
    }
  };

  // Poll passively (never keeps the session alive) until the server has the new consent or a sync runs.
  async function check() {
    clearTimeout(timer);
    if (closed) return;
    if (Date.now() - started > CONSENT_WAIT_MS) {
      stop();
      failed("Die Freigabe kam nicht an.", "Starte sie noch einmal, wenn du so weit bist. Bis dahin ändert sich nichts.");
      return;
    }
    let items;
    try {
      items = list(await api.get("/api/connections", { passive: true }));
    } catch {
      items = null;
    }
    if (closed) return;
    const now = items?.find((x) => String(x?.id) === String(id));
    const until = moment(now?.valid_until);
    const granted = now && ((now.valid_until && now.valid_until !== before && until && until.getTime() > Date.now()) || isRunning(now));
    if (!granted) {
      timer = setTimeout(check, POLL_MS);
      return;
    }
    stop();
    s.close();
    toast(`Freigabe erteilt. Kassensturz lädt deine Umsätze von der ${bank}.`);
    await ctx.reload({ passive: true });
    if (now.job && now.job.id) {
      await followJob(now.job, { quiet: true });
      await ctx.reload({ passive: true });
    }
  }

  on(s.element, "click", "[data-go]", (_e, button) => busy(button, async () => {
    let result;
    try {
      result = await api.post(`/api/connections/${Number(id)}/authorize`, {}, { confirmText: "Die Freigabe bei der Bank startest du mit deinem Passwort." });
    } catch (error) {
      if (error?.cancelled) return;
      if (error?.status === 409) failed("Die Freigabe ist noch gültig.", str(error.message, "Erneuern geht erst in den letzten 14 Tagen."));
      else showError(error);
      return;
    }
    const url = bankUrl(result?.url);
    if (!url) {
      failed("Diese Adresse öffnet Kassensturz nicht.", "Die Freigabe-Seite sieht nicht wie die von Enable Banking aus. Lass am Mac die Selbstprüfung laufen (Einstellungen › Sicherheit › Am Mac einstellen). Steht in der Bank-App ein Betrag: ablehnen und die Notfall-Sperre wählen.");
      return;
    }
    ready(url);
  }));
  // The link opens the bank in a new window (a real tap on a real link); this sheet then waits.
  on(s.element, "click", "[data-bank-link]", (_e, link) => {
    const url = bankUrl(link.getAttribute("href"));
    if (url) setTimeout(() => !closed && waiting(url), 0);
  });
  intro();
  return s;
}

// ============================================================================ connect assistant (§5.12.2)

const BANK_META_OTHER = "über die offizielle Bank-Schnittstelle";

function bankRow(b, ctx) {
  const off = ctx.test || list(b.methods).every((m) => m && typeof m.available === "string");
  const reason = off ? "In der Testversion aus" : b.key === "traderepublic" ? "Konto und Depot · per CSV-Datei" : str(b.products);
  return html`<button type="button" class="item vb-bank ${off ? "vb-off" : ""}" data-bank="${b.key}" data-name="${str(b.name).toLowerCase()}" ${off ? html`disabled aria-disabled="true"` : ""}>
    ${monogram(str(b.monogram, b.name))}<span class="body"><span class="title">${str(b.name, "Bank")}</span>${reason ? html`<span class="meta">${reason}</span>` : ""}</span></button>`;
}

function assistantList(banks, ctx) {
  const items = list(banks).filter((b) => b && BANK_KEY.test(String(b.key || "")) && str(b.name));
  const popular = items.filter((b) => b.popular);
  const others = items.filter((b) => !b.popular);
  return html`
    ${ctx.test ? notice({ tone: "warn", glyph: "info", body: html`<p class="vb-notice-text">${TEST_OFF}</p>`, cls: "vb-test" }) : ""}
    <div class="vb-search" role="search">${searchField({ name: "bank-search", placeholder: "Bank suchen", cancel: false })}</div>
    <div data-bank-group>${groupHead("Beliebt")}<div class="group">${popular.map((b) => bankRow(b, ctx))}</div></div>
    <div data-bank-group>${groupHead("Weitere Banken")}<div class="group">${others.map((b) => bankRow(b, ctx))}</div>
      <p class="section-foot">Per CSV-Datei aus dem Online-Banking – nur zum Lesen.</p></div>
    <p class="vb-none" data-none hidden>Keine Bank gefunden. Umsätze jeder Bank kannst du als CSV-Datei importieren.</p>
    <div data-ways>${groupHead("Weitere Wege")}
    ${group([
      row({ lead: iconTile("mail"), title: "E‑Mail-Belege", meta: "Kaufbelege aus deinem Yahoo-Postfach", action: "step-mail" }),
      row({ lead: iconTile(GLYPH.applePay), title: "Apple Pay", meta: "Kartenzahlungen sofort sehen", href: "#/einstellungen/applepay" }),
      row({ lead: iconTile("upload"), title: "CSV-Datei", meta: "Umsätze aus dem Online-Banking", href: "#/einstellungen/import" }),
      // SW-01: the way over from Finanzguru – its CSV export, one account per Referenzkonto
      row({ lead: iconTile("file"), title: "Aus Finanzguru umziehen", meta: "Deine Buchungen aus der Finanzguru-App", action: "step-finanzguru" }),
      row({ lead: iconTile("banknote"), title: "Bargeld", meta: "ein Konto, das du selbst führst", action: "step-cash" }),
    ])}</div>
    <p class="vb-foot">${icon("lock", { size: 13 })}<span>Kassensturz kann nur lesen – nie Geld bewegen.</span></p>`;
}

/** A bank's name after „der" (dative): „der Deutschen Bank", „der ING", „der Sparkasse". */
const BANK_DATIVE = new Map([["deutschebank", "Deutschen Bank"]]);

function csvSteps(b) {
  if (b.key === "traderepublic") {
    return steps([
      html`Öffne die Trade-Republic-App: <strong>Profil</strong> → <strong>Kontoauszüge</strong> → <strong>Transaktionsexport</strong>.`,
      html`Wähle <strong>CSV</strong> und sichere die Datei, zum Beispiel in „Dateien“.`,
      html`Importiere die Datei hier. Kassensturz rechnet Konto und Depot daraus aus.`,
    ]);
  }
  if (b.key === "dkb") {
    return steps([
      html`Im Browser <strong>banking.dkb.de</strong> öffnen → Konto oder Karte → <strong>Umsätze</strong>.`,
      html`Zeitraum wählen und als <strong>CSV</strong> herunterladen.`,
      html`Die Datei hier importieren. Doppelte Umsätze überspringt Kassensturz.`,
    ]);
  }
  return steps([
    html`Im Online-Banking der ${BANK_DATIVE.get(b.key) || b.name} die <strong>Umsätze</strong> öffnen.`,
    html`Zeitraum wählen und als <strong>CSV</strong> exportieren.`,
    html`Die Datei hier importieren. Doppelte Umsätze überspringt Kassensturz.`,
  ]);
}

function assistantBank(b, ctx) {
  const methods = list(b.methods);
  const eb = methods.find((m) => m && m.type === "enablebanking");
  const csv = methods.find((m) => m && m.type === "csv");
  const csvOnly = !eb;
  const connectedIds = list(b.connection_ids).filter(idOk);
  const setupCmd = command(eb?.setup_command) || "kassensturz bank";
  const hero = html`<div class="vb-hero">${monogram(str(b.monogram, b.name), { size: 56 })}<p class="vb-hero-name">${b.name}</p>
    <p class="vb-hero-status"><span>${csvOnly ? "per CSV-Datei" : str(b.products, BANK_META_OTHER)}</span></p></div>`;
  let ebBlock = "";
  if (eb) {
    ebBlock = !b.needs_setup && connectedIds.length
      ? html`${groupHead("Verbindung")}${group([row({
        lead: monogram(str(b.monogram, b.name)), title: `${b.name} ist eingerichtet`, meta: "Freigabe und Abruf ansehen",
        action: "show-connection", data: { id: connectedIds[0] },
      })])}
        ${commandBlock(setupCmd, { lead: `Eine weitere ${b.name}-Verbindung richtest du einmal am Mac ein. Aus Sicherheitsgründen geht das nur dort.`, cls: "vb-cmd" })}`
      : html`${groupHead("Einmal am Mac einrichten")}
        ${steps([
          // D22: the heading already says „Einmal am Mac einrichten" – the step only says what to do.
          html`Diesen Befehl im Terminal eingeben. Aus Sicherheitsgründen geht das nur dort.${commandBlock(setupCmd, { lead: "", cls: "vb-step-cmd" })}`,
          html`Kassensturz richtet dort einen Lesezugang bei der ${b.name} ein (über den Dienst Enable Banking). Nach deinem Bank-Passwort fragt es nie.`,
          html`Danach hier: Konten › Bankverbindungen › ${b.name} › „Lesezugriff bei der Bank erlauben“.`,
        ])}
        <p class="section-foot">In der App lässt sich bewusst kein Bankzugang anlegen. Kassensturz fragt nie nach deinem Bank-Passwort oder deiner PIN.</p>`;
  }
  const csvTitle = csvOnly ? "So kommen deine Umsätze herein" : b.key === "dkb" ? "Kreditkarte und ältere Umsätze" : "Ältere Umsätze";
  // W04b: Kassensturz is the reader, never the bank's object; the sheet title and the hero already name the bank
  // (no „Die Umsätze von Deutsche Bank"). Trade Republic exports from its app.
  const csvLead = csvOnly
    ? html`<p class="vb-lead">Deine Umsätze holt Kassensturz aus einer CSV-Datei, die du ${b.key === "traderepublic" ? "in der App" : "im Online-Banking"} exportierst. So gibst du nirgends deine Zugangsdaten ein.</p>`
    : b.key === "dkb" ? html`<p class="vb-lead">Die Visa-Karte und Umsätze, die älter als 90 Tage sind, holst du als CSV-Datei aus dem Online-Banking.</p>` : "";
  const csvBlock = csv
    ? html`${groupHead(csvTitle)}${csvLead}${csvSteps(b)}
      <a class="btn ${csvOnly ? "primary" : ""} block vb-import" href="#/einstellungen/import">${icon("upload", { size: 17 })}CSV-Datei importieren</a>`
    : "";
  return html`${ctx.test ? notice({ tone: "warn", glyph: "info", body: html`<p class="vb-notice-text">${TEST_OFF}</p>`, cls: "vb-test" }) : ""}${hero}${ebBlock}${csvBlock}`;
}

function openAssistant(ctx, { bankKey = null } = {}) {
  let banks = null;
  let next = "#/konten/verbindungen";
  const s = sheet("Konto verbinden", html`<div data-step>${skeleton(4)}</div>`, {
    detent: "large",
    className: "vb-assistant",
    lead: { label: "Zurück", action: () => showList() },
    onClose: () => {
      // Closing the assistant leaves #/konten/verbinden for the list (design-spec §2.3), but only while
      // the address is still the assistant's: a link inside it (Apple Pay, CSV) has already navigated.
      if (/^#\/konten\/verbinden(?:\?|$)/.test(location.hash)) ctx.app.navigate(next, { replace: true });
    },
  });
  const step = s.element.querySelector("[data-step]");
  const leadButton = s.element.querySelector("[data-sheet-lead]");
  const setLead = (visible) => {
    if (leadButton) leadButton.hidden = !visible;
  };
  setLead(false);
  // Typing in the bank search is not an edit: an overlay tap closes without „Änderungen verwerfen?".
  s.element.addEventListener("input", () => s.markClean());

  const top = () => {
    const box = s.element.querySelector(".sheet-body");
    if (box) box.scrollTop = 0;
  };

  async function loadBanks() {
    if (banks) return banks;
    const data = await api.get("/api/banks");
    if (data?.test_instance) ctx.test = true;
    banks = list(data?.items);
    return banks;
  }

  async function showList() {
    setLead(false);
    s.setDetent?.("large");
    s.setTitle("Konto verbinden");
    try {
      await loadBanks();
    } catch (error) {
      if (error?.cancelled) return;
      mount(step, retryBlock("Die Liste der Banken konnte nicht geladen werden.", error));
      return;
    }
    mount(step, assistantList(banks, ctx));
    top();
  }

  function showBank(key) {
    const b = list(banks).find((x) => x.key === key);
    if (!b) return showList();
    setLead(true);
    s.setDetent?.("large");
    s.setTitle(`${b.name} verbinden`);
    mount(step, assistantBank(b, ctx));
    top();
  }

  async function showMail() {
    setLead(true);
    s.setTitle("E‑Mail-Belege");
    let m = ctx.mail;
    try {
      m = await api.get("/api/mail/status");
    } catch (error) {
      if (error?.cancelled) return;
    }
    const off = m && m.available === true && m.configured !== true;
    const hero = html`<div class="vb-sheet-hero">${heroGlyph("mail")}<p class="vb-sheet-lead">Kaufbelege von Amazon, PayPal, Apple & Co. erscheinen direkt bei der passenden Buchung.</p></div>`;
    if (m && m.available !== true) {
      // Test copy or a development install (W24): no dead end – where it is set up, what it does, the command.
      s.setDetent?.("medium");
      mount(step, html`${hero}
        <p class="vb-lead vb-mail-off">${mailOffText(ctx.test)}</p>
        <p class="vb-lead">${MAIL_DOES}</p>
        ${commandBlock(MAIL_COMMAND, { cls: "vb-cmd" })}
        <div class="vb-step-foot"><button type="button" class="btn block" data-action="mail-done">Fertig</button></div>`);
      top();
      return;
    }
    mount(step, html`${hero}
      ${off ? html`${groupHead("So richtest du es ein")}${steps([
        html`Bei Yahoo ein <strong>App-Passwort</strong> erstellen – ein Passwort nur für Kassensturz, das du bei Yahoo erzeugst: login.yahoo.com → Kontosicherheit → App-Passwort generieren.`,
        html`Am Mac den Befehl unten eingeben und das App-Passwort dort einfügen – nie hier in der App.`,
      ])}` : ""}
      ${mailBlock(m, { test: ctx.test })}`);
    top();
  }

  /**
   * „Aus Finanzguru umziehen" (SW-01): export in the Finanzguru app as a CSV file, keep it in „Dateien", then
   * the existing CSV import with „Automatisch erkennen". No menu path of Finanzguru is named (it may change).
   */
  function showFinanzguru() {
    setLead(true);
    s.setDetent?.("large");
    s.setTitle("Aus Finanzguru umziehen");
    mount(step, html`<div class="vb-sheet-hero">${heroGlyph("file")}<p class="vb-sheet-lead">Deine Buchungen aus Finanzguru kommen mit – jedes Konto für sich.</p></div>
      ${groupHead("So geht’s")}
      ${steps([
        html`Exportiere in der <strong>Finanzguru</strong>-App deine Buchungen als <strong>CSV-Datei</strong>.`,
        html`Sichere die Datei in <strong>Dateien</strong>, zum Beispiel unter „Auf meinem iPhone“.`,
        // FR4-13: the button only leads to the import page; the file picker is there
        html`Tippe unten auf „Weiter zum Import“, dort auf „CSV-Datei wählen“, und lass das Zielkonto auf „Automatisch erkennen“.`,
      ])}
      <p class="section-foot">Jedes Konto aus Finanzguru landet in seinem eigenen Konto. Buchungen, die deine DKB-Verbindung schon hat, überspringt Kassensturz.</p>
      <a class="btn primary block vb-import vb-finanzguru" href="#/einstellungen/import">Weiter zum Import</a>`);
    top();
  }

  on(s.element, "click", "[data-retry]", () => showList());
  on(s.element, "click", "[data-action=step-finanzguru]", () => showFinanzguru());
  on(s.element, "click", "[data-bank]", (_e, button) => {
    if (!button.disabled) showBank(button.dataset.bank);
  });
  on(s.element, "click", "[data-action=step-mail]", () => showMail());
  on(s.element, "click", "[data-action=mail-done]", () => s.close());
  on(s.element, "click", "[data-action=step-cash]", () => openCashSheet(ctx, s));
  on(s.element, "click", "[data-action=show-connection]", (_e, button) => {
    // The list underneath is rendered again for the plain route; ?edit=ID opens this connection there.
    if (idOk(button.dataset.id)) next = `#/konten/verbindungen?edit=${Number(button.dataset.id)}`;
    s.close();
  });
  on(s.element, "input", "input[name=bank-search]", (_e, input) => {
    const term = input.value.trim().toLowerCase();
    let any = false;
    s.element.querySelectorAll("[data-bank-group]").forEach((block) => {
      let shown = 0;
      block.querySelectorAll("[data-bank]").forEach((b) => {
        const match = !term || b.dataset.name.includes(term);
        b.hidden = !match;
        if (match) shown += 1;
      });
      block.hidden = shown === 0;
      any = any || shown > 0;
    });
    const none = s.element.querySelector("[data-none]");
    if (none) none.hidden = any;
    const ways = s.element.querySelector("[data-ways]");
    if (ways) ways.hidden = Boolean(term) && any;
  });

  (async () => {
    await showList();
    if (bankKey && list(banks).some((b) => b.key === bankKey)) showBank(bankKey);
  })();
  return s;
}

/** „Bargeld": an account the owner keeps by hand (no IBAN, no bank). */
function openCashSheet(ctx, assistant) {
  const s = sheet("Bargeld", html`
    <form class="form-group" data-cash novalidate>
      <div class="form-row"><label for="vb-cash-name">Name</label>
        <input id="vb-cash-name" name="name" type="text" maxlength="60" value="Bargeld" autocomplete="off" enterkeyhint="next" spellcheck="false"></div>
    </form>
    <div class="vb-amount"><p class="vb-amount-label" id="vb-cash-label">Kontostand</p>${amountInput("balance", null, { label: "Kontostand" })}</div>
    <p class="field-error vb-field-error" data-error hidden></p>
    <p class="section-foot">Ein Konto, das du selbst führst – zum Beispiel dein Portemonnaie. Den Stand änderst du später im Konto.</p>
    <p class="section-foot">Mit einem Bargeld-Konto zählen Abhebungen nicht mehr als Ausgabe – sie füllen dein Bargeld auf, sobald deine Bank sie bucht. Zähl darum Geld aus einer Abhebung, die noch nicht unter Buchungen steht, hier nicht mit. Trag deine Bargeld-Ausgaben hier ein.</p>`, {
    detent: "auto",
    lead: { label: "Abbrechen", action: (sheetApi) => sheetApi.close() },
    trail: { label: "Sichern", strong: true, action: () => save() },
  });
  const form = s.element.querySelector("[data-cash]");
  const amount = s.element.querySelector("input[name=balance]");
  const error = s.element.querySelector("[data-error]");
  let saving = false;
  const fail = (message) => {
    error.textContent = message;
    error.hidden = false;
  };
  async function save() {
    if (saving) return;
    const name = form.elements.name.value.trim();
    const raw = amount.value.trim();
    const cents = raw ? parseEuro(raw) : 0;
    if (!name || name.length > 60) return fail("Bitte einen Namen mit 1 bis 60 Zeichen eingeben.");
    if (cents === null || Math.abs(cents) > 100000000) return fail("Bitte einen Betrag wie 120,50 eingeben.");
    saving = true;
    try {
      const created = await api.post("/api/accounts", { name, type: "cash", balance: centsToInput(cents) });
      s.markClean();
      s.close();
      assistant?.close();
      invalidateCaches();
      toast(`„${name}“ angelegt.`);
      ctx.app.navigate(idOk(created?.id) ? `#/konten/${Number(created.id)}` : "#/konten");
    } catch (failure) {
      if (!failure?.cancelled) fail(failure?.message || "Das hat nicht geklappt.");
    } finally {
      saving = false;
    }
  }
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    save();
  });
  return s;
}

// ============================================================================ #/einstellungen/applepay (§5.12.3)

const HOOK_PATH = /^\/api\/hooks\/wallet\/[A-Za-z0-9_-]{16,128}$/;

/** „heute, 14:32" for today's payments; older ones only the day („vor 2 Tagen"), so the meta never ends in „…" (FR4-19). */
export function eventWhen(ts) {
  const text = String(ts || "");
  const day = text.slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return "";
  const when = relDay(day);
  const time = when === "heute" && /^\d{2}:\d{2}$/.test(text.slice(11, 16)) ? text.slice(11, 16).replace(/^0/, "") : "";
  return time ? `${when}, ${time}` : when;
}

function eventRow(e) {
  const target = idOk(e.tx_id) ? e.tx_id : idOk(e.pending_tx_id) ? e.pending_tx_id : null;
  const pending = !idOk(e.tx_id) && idOk(e.pending_tx_id);
  const state = idOk(e.tx_id) ? "zugeordnet" : pending ? "vorgemerkt" : "nicht gefunden";
  return row({
    lead: iconTile("card"),
    title: str(e.merchant, "Apple Pay"),
    meta: html`${pending ? icon("clock", { size: 13 }) : ""}<span>${[state, eventWhen(e.ts)].filter(Boolean).join(" · ")}</span>`,
    amount: isCents(e.amount_cents) ? e.amount_cents : "–",
    action: target ? "tx" : undefined,
    data: { tx: target },
    cls: "vb-event",
  });
}

function accountName(accounts, id) {
  const a = accounts.find((x) => String(x.id) === String(id));
  return a ? str(a.name, "Konto") : "";
}

function applePayBody(w, accounts, test) {
  const hasLink = w.has_link === true;
  const label = hasLink ? "Link erneuern" : "Link erstellen";
  const cards = list(w.cards).filter((card) => typeof card === "string" && card.trim()).slice(0, 20);
  const mapping = w.mapping && typeof w.mapping === "object" ? w.mapping : {};
  const events = list(w.events).filter((e) => e && idOk(e.id)).slice(0, 10);
  if (test || w.available === false) {
    return html`${notice({ tone: "warn", glyph: "info", body: html`<p class="vb-notice-text">In der Testversion gibt es keinen Apple-Pay-Link. Echte Kartenzahlungen kommen nur in Kassensturz auf deinem Mac an.</p>`, cls: "vb-test" })}
      ${eventsBlock(events)}`;
  }
  // OWN-02: a fresh install has no link (`has_link` false): „Noch kein Link erstellt" and the primary „Link
  // erstellen" below the steps, where the owner arrives at it. A revoked link (Notfall-Sperre, „Überall
  // abmelden", `revoked_at`) says so first. With a link, „Link erneuern" is the tinted secondary button inside
  // „Dein Link", with the confirm sheet.
  const revoked = !hasLink && typeof w.revoked_at === "string" && w.revoked_at.trim() !== "";
  const linkFoot = `Den Link siehst du nur einmal, direkt nach „${label}“. Über den Link kommen nur neue Zahlungen in Kassensturz. Er kann nichts lesen und nichts bezahlen.`;
  return html`
    ${revoked ? notice({ tone: "warn", glyph: "triangle", body: html`<p class="vb-notice-text">Dein Link wurde gesperrt – erstelle einen neuen.</p>`, cls: "vb-revoked" }) : ""}
    ${groupHead("Dein Link")}
    ${group([row({
      lead: iconTile("link"), title: "Link für den Kurzbefehl",
      meta: hasLink ? "Eingerichtet" : "Noch kein Link erstellt",
      cls: "vb-link-row",
    })])}
    ${hasLink ? html`<button type="button" class="btn block vb-renew" data-action="renew">${icon("refresh", { size: 17 })}${label}</button>` : ""}
    <p class="section-foot">${linkFoot}</p>

    ${groupHead("So richtest du es ein")}
    <p class="vb-lead vb-steps-lead">Die fett gedruckten Wörter findest du genau so in der App Kurzbefehle.</p>
    ${steps([
      html`Tippe auf „${label}“, bestätige mit deinem Passwort und kopiere den Link. Er erscheint nur dieses eine Mal.`,
      html`Öffne die App <strong>Kurzbefehle</strong> → Automation → „+“ → <strong>Wallet</strong> (bei älteren iOS-Versionen „Transaktion“). Wähle deine Karten und „Sofort ausführen“.`,
      html`Füge die Aktion <strong>Inhalte von URL abrufen</strong> hinzu: URL = dein Link, Methode <strong>POST</strong>, Anfragetext <strong>JSON</strong>.`,
      html`Lege drei Textfelder an – die Namen genau so abtippen: <code>amount</code>, <code>merchant</code>, <code>card</code>. Als Wert jeweils über „Kurzbefehleingabe“: Betrag, Händler und Karte oder Ausweis.`,
    ])}
    <p class="section-foot">Das klappt nur, wenn dein iPhone Kassensturz erreicht – so wie beim Öffnen dieser App. Nur kontaktlose Apple-Pay-Zahlungen lösen den Kurzbefehl aus.</p>
    ${hasLink ? "" : html`<button type="button" class="btn primary block vb-create" data-action="renew">${icon("plus", { size: 17 })}${label}</button>`}

    ${groupHead("Karten")}
    ${group([
      ...cards.map((card) => row({
        lead: iconTile("card"), title: card,
        value: html`${accountName(accounts, mapping[card]) || "Standardkonto"}${icon("chevron-down", { size: 13, stroke: 2.4 })}`,
        action: "card", data: { card }, kind: "setting", cls: "vb-pick",
      })),
      row({
        title: "Alle anderen Karten",
        value: html`${accountName(accounts, w.default_account) || "Automatisch"}${icon("chevron-down", { size: 13, stroke: 2.4 })}`,
        action: "default-card", kind: "setting", cls: "vb-pick",
      }),
    ], { footer: "Auf welches Konto gehören die Zahlungen einer Karte? „Automatisch“ nimmt deine erste Kreditkarte oder dein erstes Girokonto." })}

    ${eventsBlock(events)}`;
}

function eventsBlock(events) {
  return html`${groupHead("Letzte Zahlungen")}
    ${events.length
      ? group(events.map(eventRow), { footer: "Vorgemerkt: wartet auf die Buchung der Bank. Zugeordnet: mit der Bankbuchung zusammengeführt – doppelt gezählt wird nichts. Nicht gefunden: nach 14 Tagen ohne Bankbuchung zählt die Zahlung nicht mehr mit." })
      : html`<div class="group vb-empty">${emptyState({ icon: "card", title: "Noch keine Zahlungen", text: "Sobald dein Kurzbefehl die erste Zahlung schickt, steht sie hier." })}</div>`}`;
}

/** The new link, shown exactly once (security-model §3.15). It lives only in this sheet's DOM. */
function showLinkOnce(link, detail) {
  let value = link;
  const s = sheet("Dein neuer Link", html`
    ${notice({ tone: "warn", glyph: "triangle", body: html`<p class="vb-notice-text">${detail}</p>` })}
    <div class="vb-linkbox"><code class="vb-link">${value}</code></div>
    <p class="section-foot">Behandle ihn wie ein Passwort: Wer ihn kennt, kann Zahlungen eintragen. Lesen kann er nichts.</p>`, {
    detent: "auto",
    dismissible: false,
    className: "vb-once",
    foot: html`<button type="button" class="btn primary block" data-copy-link>${icon("copy", { size: 17 })}Link kopieren</button>
      <button type="button" class="btn plain" data-done>Fertig</button>`,
    onClose: () => {
      value = "";
    },
  });
  on(s.element, "click", "[data-copy-link]", () => value && copyText(value));
  on(s.element, "click", "[data-done]", () => s.close());
  return s;
}

async function renderApplePay(view, route, app) {
  mount(view, skeleton("list"));
  const test = Boolean(app.state?.test_instance);
  const header = () => pageHeader({
    title: "Apple Pay",
    back: route.parent || { label: "Einstellungen", href: "#/einstellungen" },
    subtitle: "Kartenzahlungen erscheinen sofort, noch bevor die Bank sie bucht.",
  });
  let wallet;
  let accounts = [];
  const load = async (passive = false) => {
    const [w, a] = await Promise.all([
      api.get("/api/wallet", passive ? { passive: true } : undefined),
      loadAccounts(true).catch((error) => (error?.cancelled ? Promise.reject(error) : [])),
    ]);
    wallet = w && typeof w === "object" ? w : {};
    accounts = list(a).filter((x) => x && idOk(x.id) && !x.hidden);
  };
  try {
    await load();
  } catch (error) {
    if (error?.cancelled) return null;
    mount(view, html`${header()}${retryBlock("Apple Pay konnte nicht geladen werden.", error)}`);
    const off = on(view, "click", "[data-retry]", () => app.refresh());
    return () => off();
  }
  const draw = () => mount(view, html`${header()}${applePayBody(wallet, accounts, test)}`);
  const reload = async () => {
    try {
      await load(true);
    } catch (error) {
      if (!error?.cancelled) showError(error);
      return;
    }
    if (view.isConnected || !view.id) draw();
  };
  draw();

  const pickAccountFor = async (button, current, emptyLabel) => menu(button, [
    { value: "", label: emptyLabel, checked: !current },
    ...accounts.map((a, i) => ({ value: String(a.id), label: str(a.name, "Konto"), checked: String(a.id) === String(current ?? ""), separatorBefore: i === 0 })),
  ], { label: "Konto wählen" });

  const offs = [
    on(view, "click", "[data-action=renew]", async (_e, button) => {
      if (wallet.has_link === true) {
        const ok = await actionSheet({
          title: "Link erneuern?",
          message: "Der bisherige Link funktioniert danach nicht mehr. Trag den neuen Link in deinem Kurzbefehl ein.",
          actions: [{ label: "Link erneuern", value: true, bold: true }],
        });
        if (ok !== true) return;
      }
      let result;
      try {
        result = await busy(button, () => api.post("/api/wallet/token", {}, { confirmText: "Einen neuen Apple-Pay-Link bestätigst du mit deinem Passwort." }));
      } catch (error) {
        if (!error?.cancelled) showError(error);
        return;
      }
      const path = typeof result?.path === "string" && HOOK_PATH.test(result.path) ? result.path : null;
      const word = wallet.has_link === true ? "Link erneuern" : "Link erstellen";
      await reload();
      if (!path) {
        showError(new Error(`Der neue Link kam unvollständig an. Tippe noch einmal auf „${word}“.`));
        return;
      }
      showLinkOnce(`${location.origin}${path}`, str(result.detail, "Den Link zeigt Kassensturz nur einmal. Kopiere ihn jetzt in den Kurzbefehl; ein alter Link funktioniert nicht mehr."));
    }),
    on(view, "click", "[data-action=card]", async (_e, button) => {
      const card = button.dataset.card || "";
      const mapping = { ...(wallet.mapping && typeof wallet.mapping === "object" ? wallet.mapping : {}) };
      const choice = await pickAccountFor(button, mapping[card], "Standardkonto verwenden");
      if (choice === undefined) return;
      if (choice) mapping[card] = Number(choice);
      else delete mapping[card];
      const clean = Object.fromEntries(Object.entries(mapping).filter(([, v]) => idOk(v)).map(([k, v]) => [k, Number(v)]));
      try {
        await api.patch("/api/wallet", { mapping: clean });
        toast("Gespeichert.");
      } catch (error) {
        if (!error?.cancelled) showError(error);
      }
      await reload();
    }),
    on(view, "click", "[data-action=default-card]", async (_e, button) => {
      const choice = await pickAccountFor(button, wallet.default_account, "Automatisch wählen");
      if (choice === undefined) return;
      try {
        await api.patch("/api/wallet", { default_account: choice ? Number(choice) : null });
        toast("Gespeichert.");
      } catch (error) {
        if (!error?.cancelled) showError(error);
      }
      await reload();
    }),
    on(view, "click", "[data-action=tx]", (_e, button) => {
      if (idOk(button.dataset.tx)) openTransaction(Number(button.dataset.tx), { onChange: reload });
    }),
  ];
  return () => offs.forEach((off) => off());
}
