// Verbindungen (#/mehr/verbindungen): bank, broker and mailbox connections.
// Apple Pay (#/mehr/applepay): webhook link, Shortcuts guide, card mapping, recent payments.

import { api } from "../lib/api.js";
import { $, busy, confirmDialog, copyText, emptyState, html, icon, mount, on, raw, sheet, showError, skeleton, toast } from "../lib/dom.js";
import { dateDE, dateShort, eur, relativeDays, timeAgo } from "../lib/format.js";
import { followJob } from "../lib/jobs.js";
import { accounts as loadAccounts, invalidateCaches, openTransaction } from "../lib/shared.js";

export const css = true;

export async function render(view, route, app) {
  if (route.parts[1] === "applepay") return renderApplePay(view, app);
  return renderConnections(view, app);
}

// ============================================================================ shared bits

const TYPE_ICON = { enablebanking: "bank", fints: "bank", dkb_web: "bank", traderepublic: "wealth", imap: "mail" };
const ACCOUNT_ICON = { giro: "bank", credit: "card", savings: "landmark", depot: "wealth", cash: "banknote", other: "dots" };
const STATUS = {
  ok: ["good", "verbunden"],
  new: ["", "neu"],
  authorized: ["info", "freigegeben"],
  needs_login: ["warn", "Anmeldung nötig"],
  error: ["alert", "Fehler"],
};
const DEFAULT_NAMES = { enablebanking: "DKB", traderepublic: "Trade Republic", fints: "DKB (FinTS)", dkb_web: "DKB Web-Login", imap: "E-Mail-Belege" };
const LOCAL_HOSTS = ["localhost", "127.0.0.1", "::1", "[::1]"];
// Settings the stored password or PIN is bound to. Changing one needs the secret again (the server refuses otherwise).
const SECRET_BOUND = { fints: ["server", "blz", "user"], imap: ["provider", "host", "user"], traderepublic: ["phone"], dkb_web: ["user"], enablebanking: ["app_id"] };
const boundFields = (connector) => connector.secret_bound_fields || SECRET_BOUND[connector.type] || [];
const quoteList = (labels) => labels.map((l) => `„${l}“`).join(" und ");

const backLink = () => html`<a class="vb-back" href="#/mehr">${icon("left")} Mehr</a>`;

const copyBox = (text) => html`<div class="copybox"><code>${text}</code>
  <button type="button" class="btn small" data-vb-copy="${text}">${icon("copy")} Kopieren</button></div>`;

const ext = (href, label) => html`<a href="${href}" target="_blank" rel="noopener noreferrer">${label}</a>`;

function hoursLabel(hours) {
  const h = Number(hours);
  if (!Number.isFinite(h) || h <= 0) return "";
  if (h === 1) return "jede Stunde";
  return `alle ${h.toLocaleString("de-DE", { maximumFractionDigits: 1 })} Stunden`;
}

function daysUntil(iso) {
  const then = new Date(iso);
  if (Number.isNaN(then.getTime())) return null;
  return Math.floor((then.getTime() - Date.now()) / 86400000);
}

function setSheetTitle(s, title) {
  const h = s.element.querySelector(".sheet-head h2");
  if (h) h.textContent = title;
  s.element.setAttribute("aria-label", title);
}

/** API errors in plain German (the server sometimes answers 500 or with library messages). */
function friendly(error, context = "") {
  const message = error?.message || "";
  if (error?.status >= 500) {
    return context === "eb"
      ? "Enable Banking hat die Anfrage abgelehnt oder ist gerade nicht erreichbar. Prüfe Application-ID, Schlüssel und Redirect-URL und versuch es noch einmal."
      : "Der Kassensturz-Server hat einen Fehler gemeldet. Versuch es gleich noch einmal.";
  }
  // English messages of the crypto library when the key cannot be read.
  if (/deserialize|could not|unsupported|malformed|private key/i.test(message)) {
    return "Der private Schlüssel lässt sich nicht lesen. Füge den kompletten Inhalt der .pem-Datei ein, mit den Zeilen „-----BEGIN …“ und „-----END …“.";
  }
  return message || "Etwas ist schiefgelaufen.";
}

/** Sync errors stored by the server can be raw library messages: say what happened, keep details folded. */
function errorSummary(text) {
  const raw_ = String(text || "");
  const host = raw_.match(/host='([^']+)'/)?.[1];
  if (/ProxyError|Max retries|ConnectionError|Name or service not known|getaddrinfo|name resolution|timed out|Connection refused|Network is unreachable|nodename nor servname/i.test(raw_)) {
    return {
      text: `Kassensturz konnte ${host ? `„${host}“` : "den Server"} nicht erreichen. Prüfe die Internetverbindung deines Rechners und versuch es später noch einmal.`,
      details: raw_,
    };
  }
  if (raw_.length > 220 || /Traceback|Exception|Error\(/.test(raw_)) return { text: "Beim Abruf ist ein technischer Fehler aufgetreten.", details: raw_ };
  return { text: raw_, details: "" };
}

function inlineError(box, text) {
  if (!box) return;
  box.textContent = text || "";
  box.classList.toggle("hidden", !text);
}

// ============================================================================ #/mehr/verbindungen

let connectorCache = null;

async function loadConnectors() {
  if (!connectorCache) connectorCache = await api.get("/api/connectors");
  return connectorCache;
}

async function renderConnections(view, _app) {
  mount(view, html`${backLink()}${skeleton(4)}`);
  let connections = [];

  // Re-render in place. app.refresh() would also close every open sheet, including the
  // result dialog of followJob(), which stays open after the job has finished.
  const page = {
    refresh: async () => {
      if (!view.isConnected) return;
      invalidateCaches();
      try {
        await draw();
      } catch (error) {
        showError(error);
      }
    },
  };

  const draw = async () => {
    const [list, connectors, accounts, settings] = await Promise.all([
      api.get("/api/connections"),
      loadConnectors(),
      loadAccounts(),
      api.get("/api/settings").catch(() => ({})),
    ]);
    connections = list;
    mount(view, connectionsPage(list, connectors, accounts, settings));
  };
  await draw();

  const byId = (id) => connections.find((c) => c.id === Number(id));
  const offs = [
    on(view, "click", "[data-vb=add]", () => openAdd(page)),
    on(view, "click", "[data-vb=sync]", (_e, button) => busy(button, () => runSync(Number(button.dataset.id), page))),
    on(view, "click", "[data-vb=authorize]", (_e, button) => {
      const win = preopen(); // must happen inside the click, or the browser blocks the window
      authorize(byId(button.dataset.id), page, win);
    }),
    on(view, "click", "[data-vb=edit]", (_e, button) => openEdit(byId(button.dataset.id), page)),
    on(view, "click", "[data-vb=remove]", (_e, button) => openRemove(byId(button.dataset.id), page)),
    on(view, "change", "[data-vb-auto]", async (_e, input) => {
      const wanted = input.checked;
      input.disabled = true;
      try {
        await api.patch(`/api/connections/${input.dataset.vbAuto}`, { auto_sync: wanted });
        toast(wanted ? "Automatischer Abruf ist an." : "Automatischer Abruf ist aus.");
      } catch (error) {
        input.checked = !wanted;
        if (error.status !== 423) showError(error);
      } finally {
        input.disabled = false;
      }
    }),
  ];
  return () => offs.forEach((off) => off());
}

function connectionsPage(connections, connectors, accounts, settings) {
  const accountById = new Map(accounts.map((a) => [a.id, a]));
  const ctx = { connectors, accountById, syncHours: settings.sync_hours, partner: settings.partner_name || "" };
  const demo = accounts.some((a) => a.demo);

  return html`
    ${backLink()}
    <div class="page-head">
      <div><h1>Verbindungen</h1><div class="sub">Banken, Trade Republic und E-Mail-Belege</div></div>
      <div class="actions"><button class="btn primary" data-vb="add">${icon("plus")} Verbindung</button></div>
    </div>
    ${document.documentElement.dataset.testInstance ? html`<div class="callout warn mb-2">${icon("alert")}<div><div class="title">In der Testversion sind Verbindungen aus</div>
      <div class="text">Diese Kopie läuft im Internet und wird regelmäßig zurückgesetzt. Deine Bank-Zugänge gehören nur auf deinen eigenen Rechner: Dort startest du Kassensturz mit start.command und verbindest DKB, Trade Republic und E-Mail.</div></div></div>` : ""}
    ${document.documentElement.dataset.testInstance ? "" : html`<p class="vb-lock">${icon("lock")}<span>Deine Zugangsdaten werden mit deinem App-Passwort verschlüsselt und nur hier auf deinem Rechner gespeichert.</span></p>`}
    ${demo ? html`<div class="callout info mb-2">${icon("sparkle")}<div><div class="title">Du siehst Beispieldaten</div>
      <div class="text">Die Beispielkonten haben keine echte Verbindung und stehen deshalb nicht in dieser Liste. Beispieldaten entfernst du unter <a href="#/mehr/einstellungen">Einstellungen</a>.</div></div></div>` : ""}
    <div class="vb-grid">
      <div class="stack" data-vb-list>
        ${connections.length
          ? connections.map((c) => connectionCard(c, ctx))
          : html`<section class="card vb-empty">${emptyState("link", "Noch keine Verbindung",
              "Verbinde dein DKB-Konto, Trade Republic oder dein E-Mail-Postfach. Kassensturz holt Umsätze und Kontostände dann selbst ab.",
              html`<button class="btn primary" data-vb="add">${icon("plus")} Verbindung hinzufügen</button>`)}</section>`}
      </div>
      <div class="stack">
        ${jointCard(ctx)}
        <section class="card tight">
          <div class="card-head"><h2>Weitere Quellen</h2></div>
          <div class="list">
            <a class="item" href="#/mehr/applepay"><span class="avatar sm">${icon("wallet")}</span>
              <span class="body"><span class="title">Apple Pay</span><span class="meta">Zahlungen sofort sehen</span></span>${icon("right")}</a>
            <a class="item" href="#/mehr/import"><span class="avatar sm">${icon("upload")}</span>
              <span class="body"><span class="title">CSV-Import</span><span class="meta">Umsätze als Datei hochladen</span></span>${icon("right")}</a>
          </div>
        </section>
      </div>
    </div>`;
}

function connectionCard(c, ctx) {
  const [tone, label] = STATUS[c.status] || ["", c.status];
  const eb = c.needs_authorization;
  const days = eb && c.valid_until ? daysUntil(c.valid_until) : null;
  const expired = days !== null && days < 0;
  const needsAuth = eb && (c.status === "new" || c.status === "needs_login" || expired);
  const running = Boolean(c.job);
  const isMail = c.type === "imap";
  const hours = c.auto_hours === null || c.auto_hours === undefined ? null : ctx.syncHours || c.auto_hours;
  const firstStep = eb && c.status === "new" && !c.last_error;

  return html`<article class="card vb-conn" data-conn="${c.id}">
    <div class="vb-conn-head">
      <span class="avatar">${icon(TYPE_ICON[c.type] || "link")}</span>
      <div class="vb-conn-title"><h2>${c.name}</h2><div class="small muted">${c.label}</div></div>
      ${running
        ? html`<span class="badge info"><span class="spinner vb-spin"></span> wird aktualisiert</span>`
        : html`<span class="badge ${tone}">${label}</span>`}
    </div>

    ${c.last_error && (c.status === "error" || c.status === "needs_login")
      ? html`<div class="callout ${c.status === "error" ? "alert" : "warn"} mt-2">${icon("alert")}<div>
          <div class="title">${c.status === "error" ? "Letzter Abruf fehlgeschlagen" : eb ? "Bitte neu freigeben" : "Bitte neu anmelden"}</div>
          ${errorBody(c.last_error)}</div></div>`
      : ""}
    ${firstStep
      ? html`<div class="callout info mt-2">${icon("info")}<div><div class="title">Noch ein Schritt</div><div class="text">Gib den Zugriff einmal bei deiner Bank frei. Danach lädt Kassensturz deine Konten.</div></div></div>`
      : ""}
    ${days !== null && days < 14
      ? html`<div class="callout ${expired ? "alert" : "warn"} mt-2">${icon("calendar")}<div>
          <div class="title">${expired ? "Freigabe abgelaufen" : days < 1 ? "Freigabe läuft heute ab" : `Freigabe läuft in ${days} ${days === 1 ? "Tag" : "Tagen"} ab`}</div>
          <div class="text">Tippe auf „Bei der Bank freigeben“ und bestätige in der App deiner Bank. Die neue Freigabe gilt wieder 180 Tage.</div></div></div>`
      : ""}

    <div class="vb-facts">
      <span>${icon("clock")} ${c.last_sync_at ? `zuletzt aktualisiert ${timeAgo(c.last_sync_at)}` : "noch nie aktualisiert"}</span>
      ${eb && c.valid_until ? html`<span>${icon("calendar")} Freigabe gültig bis ${dateDE(c.valid_until)}</span>` : ""}
    </div>

    ${c.accounts.length
      ? html`<div class="list vb-accounts">${c.accounts.map((a) => {
          const full = ctx.accountById.get(a.id) || {};
          return html`<a class="item" href="#/buchungen?account=${a.id}">
            <span class="avatar sm">${icon(full.shared ? "shared" : ACCOUNT_ICON[a.type] || "bank")}</span>
            <span class="body"><span class="title">${a.name}</span>${full.shared || full.hidden
              ? html`<span class="meta">${[full.shared ? "Gemeinschaftskonto" : "", full.hidden ? "ausgeblendet" : ""].filter(Boolean).join(" · ")}</span>` : ""}</span>
            <span class="amount ${(a.balance_cents || 0) < 0 ? "neg" : ""}">${eur(a.balance_cents)}</span></a>`;
        })}</div>`
      : firstStep ? "" : html`<p class="small muted vb-noacc">${isMail
          ? "Belege aus dem Postfach erscheinen direkt bei der passenden Buchung."
          : needsAuth ? "Deine Konten erscheinen hier nach der Freigabe bei der Bank." : "Noch keine Konten geladen. Sie erscheinen nach dem ersten erfolgreichen Abruf."}</p>`}

    ${hours
      ? html`<label class="check vb-auto"><input type="checkbox" data-vb-auto="${c.id}" ${c.auto_sync ? "checked" : ""}>
          <span><b>Automatisch abrufen</b><br><span class="small muted">${hoursLabel(hours)}, solange Kassensturz läuft</span></span></label>`
      : html`<p class="small faint vb-manual">Abruf nur von Hand, weil die Bank jedes Mal eine Freigabe in ihrer App verlangt.</p>`}

    <div class="vb-actions">
      <div>
        ${eb ? html`<button class="btn small ${needsAuth ? "primary" : ""}" data-vb="authorize" data-id="${c.id}">${icon("external")} Bei der Bank freigeben</button>` : ""}
        <button class="btn small" data-vb="sync" data-id="${c.id}">${icon("refresh")} Aktualisieren</button>
      </div>
      <div>
        <button class="btn small ghost" data-vb="edit" data-id="${c.id}">${icon("edit")} Bearbeiten</button>
        <button class="btn small ghost danger" data-vb="remove" data-id="${c.id}">${icon("trash")} Entfernen</button>
      </div>
    </div>
  </article>`;
}

function errorBody(text) {
  const { text: summary, details } = errorSummary(text);
  return html`<div class="text">${summary}</div>${details
    ? html`<details class="vb-details"><summary>Technische Details</summary><code>${details}</code></details>` : ""}`;
}

function jointCard(ctx) {
  return html`<section class="card">
    <div class="card-head"><h2>${icon("shared")} Gemeinschaftskonto (DKB-Partnerkonto)</h2></div>
    <p class="small muted">Siehst du das Gemeinschaftskonto in deinem DKB-Login, lädt Kassensturz es automatisch mit und erkennt es an den zwei Kontoinhabern.</p>
    <ul class="vb-points small">
      <li>Jede Ausgabe vom Gemeinschaftskonto zählt voll als deine Ausgabe.</li>
      <li>Einzahlungen deiner Partnerin oder deines Partners zählen als Einnahme „Beitrag Partner/in“.</li>
      <li>Überweisungen zwischen deinen eigenen Konten sind Umbuchungen, keine Ausgaben.</li>
    </ul>
    ${ctx.partner
      ? html`<p class="small">Partner/in: <b>${ctx.partner}</b></p>`
      : html`<p class="small muted">Trag in den Einstellungen den Namen deiner Partnerin oder deines Partners ein, damit Kassensturz die Einzahlungen sicher erkennt.</p>`}
    <div class="row wrap vb-links">
      <a class="btn small" href="#/mehr/konten">${icon("bank")} Konten verwalten</a>
      <a class="btn small" href="#/mehr/einstellungen">${icon("users")} ${ctx.partner ? "Partnername ändern" : "Partnername eintragen"}</a>
    </div>
  </section>`;
}

// ---------------------------------------------------------------------------- sync

async function runSync(id, page) {
  let job;
  try {
    job = await api.post(`/api/connections/${id}/sync`);
  } catch (error) {
    if (error.status !== 423) showError(error); // 423: lib/api.js already asks for the password
    return;
  }
  await followJob(job);
  page.refresh();
}

// ---------------------------------------------------------------------------- PSD2 authorisation

/** Open an empty window synchronously (click handler), filled with the bank's address later. */
function preopen() {
  let win = null;
  try {
    win = window.open("", "_blank");
    if (win) {
      win.document.title = "Freigabe · Kassensturz";
      win.document.body.innerHTML = '<p style="font:16px/1.5 system-ui,sans-serif;padding:24px;color:#5b6661">Verbinde mit der Bank …</p>';
    }
  } catch {
    /* popup blocked: the sheet offers a link */
  }
  return win;
}

async function authorize(c, page, win = null) {
  if (!c) return;
  let url;
  try {
    ({ url } = await api.post(`/api/connections/${c.id}/authorize`));
  } catch (error) {
    win?.close();
    if (error.status === 423) return;
    authFailed(c, error, page);
    return;
  }
  let opened = false;
  if (win && !win.closed) {
    try {
      win.opener = null;
      win.location.href = url;
      opened = true;
    } catch {
      opened = false;
    }
  }
  if (!opened) opened = Boolean(window.open(url, "_blank", "noopener"));
  authSheet(c, url, opened, page);
}

function authFailed(c, error, page) {
  const s = sheet("Freigabe nicht gestartet", html`
    <div class="callout alert">${icon("alert")}<div><div class="title">Das hat nicht geklappt</div><div class="text">${friendly(error, "eb")}</div></div></div>
    <p class="small muted mt-2">Häufige Ursachen: Application-ID und Schlüssel gehören nicht zusammen, oder die Redirect-URL bei Enable Banking weicht von der in Kassensturz ab.</p>
    <div class="sheet-actions"><button class="btn" data-close>Schließen</button><button class="btn primary" data-vb-fix>${icon("edit")} Zugangsdaten prüfen</button></div>`);
  s.element.querySelector("[data-vb-fix]").addEventListener("click", () => {
    s.close();
    openEdit(c, page);
  });
}

function authSheet(c, url, opened, page) {
  const bank = c.config?.bank || "DKB";
  let timer = null;
  const s = sheet("Bei der Bank freigeben", html`
    <ol class="steps">
      <li>${opened ? "In einem neuen Fenster öffnet sich die Freigabeseite." : "Öffne die Freigabeseite deiner Bank."}
        <div class="mt-1"><a class="btn small ${opened ? "" : "primary"}" href="${url}" target="_blank" rel="noopener noreferrer">${icon("external")} ${opened ? "Freigabeseite erneut öffnen" : "Freigabeseite öffnen"}</a></div></li>
      <li>Melde dich an und bestätige die Freigabe in der ${bank}-App.</li>
      <li>Danach kommst du automatisch zu Kassensturz zurück und die Umsätze werden geladen. Die Freigabe gilt 180 Tage.</li>
    </ol>
    <div class="row vb-wait"><span class="spinner"></span><span class="small muted">Warte auf die Freigabe …</span></div>
    <form class="vb-form vb-complete" data-vb-complete>
      <h3>Die Seite nach der Bank zeigt einen Fehler?</h3>
      <p class="small muted">Kopiere die komplette Adresse aus der Adresszeile dieser Seite und füge sie hier ein. Kassensturz schließt die Freigabe dann selbst ab.</p>
      <label class="field"><span class="sr-only">Adresse der Fehlerseite</span>
        <textarea class="input" name="url" rows="3" required spellcheck="false" autocomplete="off" placeholder="${location.origin}/api/eb/callback?state=…&code=…"></textarea></label>
      <p class="small neg hidden" data-vb-error></p>
      <div class="sheet-actions"><button type="button" class="btn" data-close>Schließen</button><button class="btn primary">${icon("check")} Freigabe abschließen</button></div>
    </form>`, { onClose: () => clearInterval(timer) });

  const done = async (job, text) => {
    clearInterval(timer);
    s.close();
    toast(text);
    if (job) await followJob(job);
    page.refresh();
  };

  // The bank sends the browser back to /api/eb/callback in the other window; notice that here.
  timer = setInterval(async () => {
    try {
      const list = await api.get("/api/connections");
      const now = list.find((x) => x.id === c.id);
      if (!now) return;
      const renewed = now.valid_until && now.valid_until !== c.valid_until;
      const moved = now.status !== c.status && ["authorized", "ok"].includes(now.status);
      if (renewed || moved) done(now.job, "Freigabe erteilt. Die Umsätze werden geladen …");
    } catch {
      /* try again on the next tick */
    }
  }, 3000);

  $("[data-vb-complete]", s.element).addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = event.target;
    const value = form.elements.url.value.trim();
    const box = $("[data-vb-error]", form);
    inlineError(box, "");
    await busy(event.submitter, async () => {
      try {
        const result = await api.post(`/api/connections/${c.id}/authorize/complete`, { url: value });
        const n = result.accounts;
        await done(result.job, `Freigabe erteilt: ${n} ${n === 1 ? "Konto" : "Konten"} verbunden.`);
      } catch (error) {
        if (error.status !== 423) inlineError(box, friendly(error, "eb"));
      }
    });
  });
}

// ---------------------------------------------------------------------------- forms

function guide(type) {
  const redirect = `${location.origin}/api/eb/callback`;
  if (type === "enablebanking") {
    return html`<ol class="steps">
        <li>Lege ein kostenloses Konto auf ${ext("https://enablebanking.com", "enablebanking.com")} an.</li>
        <li>Im Kontrollzentrum unter „Applications“ eine neue Application anlegen: Environment „Production“, beim Schlüssel „Generate in the browser“ wählen und als Redirect-URL genau diese Adresse eintragen:${copyBox(redirect)}</li>
        <li>Die heruntergeladene .pem-Datei öffnen und den Inhalt hier einfügen (oder die Datei auswählen). Dann die Application-ID kopieren und eintragen.</li>
        <li>Speichern, dann „Bei der Bank freigeben“: einmal in der DKB-App bestätigen. Die Freigabe gilt 180 Tage.</li>
      </ol>
      <p class="small muted mt-2">Das Gemeinschaftskonto erscheint automatisch, wenn du es in deinem DKB-Login siehst. Über das Feld „Bank“ verbindest du auch eine andere Bank, z. B. ING oder Sparkasse.</p>`;
  }
  if (type === "traderepublic") {
    return html`<ol class="steps">
        <li>Handynummer im Format +49… eintragen, mit der du dich bei Trade Republic anmeldest.</li>
        <li>Deine vierstellige PIN eingeben.</li>
        <li>Beim Abruf kommt eine Bestätigung in der Trade-Republic-App. Dort bestätigen, fertig.</li>
      </ol>
      <p class="small muted mt-2">Deine Daten bleiben lokal auf deinem Rechner. Kassensturz lädt Verrechnungskonto, Depot und Kurse.</p>`;
  }
  if (type === "fints") {
    return html`<ol class="steps">
        <li>Produkt-ID kostenlos bei ${ext("https://www.fints.org/de/hersteller/produktregistrierung", "fints.org beantragen")}. Die Antwort dauert meist 2 bis 3 Wochen.</li>
        <li>Anmeldename und Passwort deines DKB-Bankings eintragen, dazu die Produkt-ID.</li>
        <li>Bei jedem Abruf fragt die DKB eine Freigabe in der DKB-App ab.</li>
      </ol>
      <p class="small muted mt-2">Die Kreditkarte liefert FinTS nicht mit. Ergänze sie am besten per CSV-Import.</p>`;
  }
  if (type === "dkb_web") {
    return html`<ol class="steps">
        <li>Auf diesem Rechner muss Google Chrome installiert sein.</li>
        <li>Anmeldename und Passwort deines DKB-Bankings eintragen.</li>
        <li>Bei jedem Abruf öffnet sich kurz ein Chrome-Fenster und du gibst die Anmeldung in der DKB-App frei.</li>
      </ol>
      <p class="small muted mt-2">Liest auch die Visa-Kreditkarte mit.</p>`;
  }
  if (type === "imap") {
    return html`<ol class="steps">
        <li><b>Yahoo:</b> App-Passwort unter ${ext("https://login.yahoo.com/myaccount/security", "login.yahoo.com")} → Kontosicherheit → App-Passwort erstellen.</li>
        <li><b>Gmail:</b> App-Passwort unter ${ext("https://myaccount.google.com/apppasswords", "myaccount.google.com/apppasswords")} erstellen (Bestätigung in zwei Schritten muss an sein).</li>
        <li>Anbieter wählen, E-Mail-Adresse und das App-Passwort eintragen.</li>
      </ol>
      <p class="small muted mt-2">Deine Mails bleiben ungelesen. Kassensturz liest nur Belege wie Bestellungen, Rechnungen und PayPal-Zahlungen.</p>`;
  }
  return "";
}

/** One connector field as form control. */
function fieldHtml(f, type, value, { edit = false } = {}) {
  const id = `vb-f-${f.name}`;
  const required = f.required && (f.default === null || f.default === undefined) && !f.advanced && !(edit && f.secret);
  const placeholder = edit && f.secret ? "unverändert" : f.placeholder || "";
  const help = f.help ? html`<span class="help">${f.help}</span>` : "";
  const optional = !f.required && !f.advanced ? html` <span class="faint">(optional)</span>` : "";
  if (f.type === "checkbox") {
    return html`<label class="check"><input type="checkbox" name="${f.name}" ${value ? "checked" : ""}><span>${f.label}${f.help ? html`<br><span class="small muted">${f.help}</span>` : ""}</span></label>`;
  }
  let control;
  if (f.type === "select") {
    control = html`<select class="input" id="${id}" name="${f.name}">${(f.options || []).map(
      (o) => html`<option value="${o.value}" ${String(o.value) === String(value ?? "") ? "selected" : ""}>${o.label}</option>`,
    )}</select>`;
  } else if (f.type === "textarea") {
    control = html`<textarea class="input" id="${id}" name="${f.name}" rows="${f.secret ? 6 : 3}" spellcheck="false" autocomplete="off"
      placeholder="${placeholder || (f.name === "private_key" ? "-----BEGIN PRIVATE KEY-----\n…\n-----END PRIVATE KEY-----" : "")}" ${required ? "required" : ""}>${value ?? ""}</textarea>`;
  } else {
    let inputType = f.type === "password" ? "password" : f.type === "number" ? "number" : "text";
    let extra = "";
    if (f.name === "phone") {
      inputType = "tel";
      extra = 'autocomplete="tel"';
    } else if (type === "imap" && f.name === "user") {
      inputType = "email";
      extra = 'autocomplete="email"';
    } else if (f.secret) {
      extra = 'autocomplete="new-password"';
    } else {
      extra = 'autocomplete="off"';
    }
    if (f.name === "pin" && type === "traderepublic") extra += ' inputmode="numeric"';
    if (f.type === "number") extra += ' inputmode="numeric" min="0"';
    control = html`<input class="input" id="${id}" name="${f.name}" type="${inputType}" value="${value ?? ""}" placeholder="${placeholder}" ${required ? "required" : ""} ${raw(extra)}>`;
  }
  const pemPicker = f.name === "private_key"
    ? html`<label class="btn small vb-file">${icon("upload")} .pem-Datei auswählen<input type="file" class="sr-only" accept=".pem,.key,.txt" data-vb-pem="${f.name}"></label>`
    : "";
  let redirectHint = "";
  if (edit && f.name === "redirect_url" && value && value !== `${location.origin}/api/eb/callback`) {
    redirectHint = html`<span class="small vb-hint">${icon("alert")} Du hast Kassensturz gerade unter ${location.origin} geöffnet. Nach der Freigabe leitet die Bank auf die Adresse oben zurück.</span>`;
  }
  return html`<div class="field"><label for="${id}">${f.label}${optional}</label>${control}${pemPicker}${help}${redirectHint}</div>`;
}

function formFields(connector, values, opts) {
  const basic = connector.fields.filter((f) => !f.advanced);
  const advanced = connector.fields.filter((f) => f.advanced);
  return html`${basic.map((f) => fieldHtml(f, connector.type, values[f.name], opts))}
    ${advanced.length
      ? html`<details class="vb-adv"><summary>${icon("down")} Erweiterte Einstellungen</summary>
          <div class="vb-adv-body">${advanced.map((f) => fieldHtml(f, connector.type, values[f.name], opts))}</div></details>`
      : ""}`;
}

/** Read the connector's fields from a form. Empty secrets are left out (= keep the stored one). */
function collect(form, connector) {
  const values = {};
  for (const f of connector.fields) {
    const element = form.elements[f.name];
    if (!element) continue;
    let value = f.type === "checkbox" ? element.checked : element.value;
    if (f.secret && !value) continue;
    if (f.type === "number" && value !== "") value = Number(value);
    else if (typeof value === "string" && f.type !== "textarea") value = value.trim();
    if (f.name === "phone" && typeof value === "string") value = value.replace(/[\s/-]/g, "");
    values[f.name] = value;
  }
  return values;
}

/** Check values before sending. Returns null or {text, field}. */
function validate(connector, values, { edit = false } = {}) {
  if (!edit) {
    const missing = connector.fields.find((f) => f.required && f.default === null && !f.advanced && !values[f.name] && values[f.name] !== 0);
    if (missing) return { text: `Bitte „${missing.label}“ ausfüllen.`, field: missing.name };
  }
  const pem = values.private_key;
  if (connector.type === "enablebanking" && pem !== undefined && !/-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]+-----END [A-Z ]*PRIVATE KEY-----/.test(pem)) {
    return { text: "Der Schlüssel sieht nicht vollständig aus. Füge den ganzen Inhalt der .pem-Datei ein, mit den Zeilen „-----BEGIN …“ und „-----END …“.", field: "private_key" };
  }
  if (connector.type === "traderepublic" && values.phone !== undefined && !/^\+\d{7,15}$/.test(values.phone)) {
    return { text: "Bitte die Handynummer im Format +49… eintragen, z. B. +4917612345678.", field: "phone" };
  }
  if (connector.type === "fints" && values.server && !/^https:\/\//i.test(values.server)) {
    return { text: "Der FinTS-Server muss mit https:// beginnen.", field: "server" };
  }
  if (connector.type === "imap") {
    if (values.host && !/^[A-Za-z0-9.-]+$/.test(values.host)) {
      return { text: "Beim IMAP-Server bitte nur den Servernamen angeben, z. B. imap.example.de, ohne https:// und Port.", field: "host" };
    }
    if (values.provider === "custom" && !values.host) return { text: "Bei „Anderer“ Anbieter bitte den IMAP-Server angeben.", field: "host" };
  }
  return null;
}

/** Show a validation problem next to the submit button and jump to the field (opening "Erweitert" if needed). */
function showProblem(form, problem) {
  inlineError($("[data-vb-error]", form), problem?.text || "");
  const element = problem?.field && form.elements[problem.field];
  if (!element) return;
  const details = element.closest("details");
  if (details) details.open = true;
  element.focus({ preventScroll: true });
  element.scrollIntoView({ block: "center", behavior: "smooth" });
}

function bindFormHelpers(s) {
  on(s.element, "click", "[data-vb-copy]", (_e, button) => copyText(button.dataset.vbCopy));
  on(s.element, "change", "[data-vb-pem]", async (_e, input) => {
    const file = input.files?.[0];
    if (!file) return;
    const area = s.element.querySelector(`textarea[name="${input.dataset.vbPem}"]`);
    try {
      area.value = (await file.text()).trim() + "\n";
      toast(`${file.name} eingelesen.`);
    } catch (error) {
      showError(error);
    }
    input.value = "";
  });
}

// ---------------------------------------------------------------------------- add

async function openAdd(page) {
  let connectors;
  try {
    connectors = await loadConnectors();
  } catch (error) {
    return showError(error);
  }
  const s = sheet("Neue Verbindung", html`<div data-vb-step></div>`, { wide: true });
  const step = $("[data-vb-step]", s.body);
  bindFormHelpers(s);

  const showChoices = () => {
    setSheetTitle(s, "Neue Verbindung");
    mount(step, html`
      <p class="muted small vb-intro">Womit möchtest du dich verbinden?</p>
      <div class="vb-choices">${connectors.map((c) => html`
        <button type="button" class="vb-choice" data-vb-pick="${c.type}" ${c.available ? "disabled" : ""}>
          <span class="avatar">${icon(TYPE_ICON[c.type] || "link")}</span>
          <span class="vb-choice-body">
            <span class="vb-choice-title">${c.label}${c.type === "enablebanking" ? html` <span class="badge accent">Empfohlen</span>` : ""}</span>
            <span class="small muted">${c.description}</span>
            ${c.available
              ? html`<span class="small vb-unavailable">${icon("alert")} <span>Nicht verfügbar: ${c.available}</span></span>`
              : html`<span class="tiny faint">${c.auto_hours ? `Ruft automatisch ab, ${hoursLabel(c.auto_hours)}` : "Abruf nur von Hand"}</span>`}
          </span>
        </button>`)}</div>`);
    s.element.scrollTop = 0;
  };

  const showForm = (type) => {
    const connector = connectors.find((c) => c.type === type);
    if (!connector || connector.available) return;
    const eb = connector.needs_authorization;
    const defaults = Object.fromEntries(connector.fields.map((f) => [f.name, f.default]));
    if (type === "enablebanking") defaults.redirect_url = `${location.origin}/api/eb/callback`;
    setSheetTitle(s, connector.label);
    mount(step, html`
      <button type="button" class="linklike small vb-backlink" data-vb-choices>${icon("left")} Andere Verbindung wählen</button>
      <div class="vb-form-grid">
        <section class="vb-guide"><h3>So geht's</h3>${guide(type)}</section>
        <form class="vb-form" data-vb-create data-type="${type}" novalidate>
          <div class="field"><label for="vb-f-name">Name</label>
            <input class="input" id="vb-f-name" name="vb_name" value="${DEFAULT_NAMES[type] || connector.label}" autocomplete="off" required>
            <span class="help">So heißt die Verbindung in deiner Liste.</span></div>
          ${formFields(connector, defaults, { edit: false })}
          <p class="small neg hidden" data-vb-error role="alert"></p>
          <div class="sheet-actions">
            <button type="button" class="btn" data-close>Abbrechen</button>
            <button class="btn primary">${eb ? html`${icon("external")} Speichern und freigeben` : html`${icon("refresh")} Speichern und abrufen`}</button>
          </div>
        </form>
      </div>`);
    s.element.scrollTop = 0;
  };

  on(s.element, "click", "[data-vb-pick]", (_e, button) => showForm(button.dataset.vbPick));
  on(s.element, "click", "[data-vb-choices]", showChoices);
  on(s.element, "submit", "[data-vb-create]", (event, form) => {
    event.preventDefault();
    const connector = connectors.find((c) => c.type === form.dataset.type);
    if (connector) createSubmit(event, form, connector, s, page);
  });
  showChoices();
}

async function createSubmit(event, form, connector, s, page) {
  const type = connector.type;
  const box = $("[data-vb-error]", form);
  const name = form.elements.vb_name.value.trim() || connector.label;
  const values = collect(form, connector);
  const problem = validate(connector, values);
  showProblem(form, problem);
  if (problem) return;
  const eb = connector.needs_authorization;
  const win = eb ? preopen() : null;
  let created = null;
  await busy(event.submitter || form.querySelector(".btn.primary"), async () => {
    try {
      created = await api.post("/api/connections", { type, name, values });
    } catch (error) {
      win?.close();
      if (error.status !== 423) inlineError(box, friendly(error));
    }
  });
  if (!created) return;
  s.close();
  invalidateCaches();
  if (eb) {
    toast("Gespeichert. Jetzt bei der Bank freigeben.");
    page.refresh();
    await authorize({ id: created.id, name, type, status: "new", config: { bank: values.bank } }, page, win);
    return;
  }
  toast("Gespeichert.");
  let job = null;
  try {
    job = await api.post(`/api/connections/${created.id}/sync`);
  } catch (error) {
    if (error.status !== 423) showError(error);
  }
  page.refresh();
  if (job) {
    await followJob(job);
    page.refresh();
  }
}

// ---------------------------------------------------------------------------- edit

async function openEdit(c, page) {
  if (!c) return;
  let connectors;
  let current = c;
  try {
    connectors = await loadConnectors();
    // A connection that was just created is only known by id: load its stored settings first.
    if (!c.accounts) current = (await api.get("/api/connections")).find((x) => x.id === c.id) || c;
  } catch (error) {
    return showError(error);
  }
  const connector = connectors.find((x) => x.type === current.type) || { type: current.type, fields: [] };
  const values = {};
  for (const f of connector.fields) values[f.name] = f.secret ? "" : current.config?.[f.name] ?? f.default;
  const secretFields = connector.fields.filter((f) => f.secret);
  const bound = boundFields(connector).filter((name) => connector.fields.some((f) => f.name === name));
  const s = sheet(`${current.name} bearbeiten`, html`
    <form class="vb-form" data-vb-edit novalidate>
      <div class="field"><label for="vb-f-name">Name</label><input class="input" id="vb-f-name" name="vb_name" value="${current.name}" autocomplete="off" required></div>
      ${formFields(connector, values, { edit: true })}
      ${secretFields.length ? html`<p class="small muted vb-keep">${icon("lock")} Gespeicherte Zugangsdaten bleiben, wenn du die Felder leer lässt.</p>` : ""}
      <div class="callout warn hidden" data-vb-rebind role="status">${icon("lock")}<div><div class="title">Zugangsdaten bitte neu eingeben</div><div class="text" data-vb-rebind-text></div></div></div>
      <p class="small neg hidden" data-vb-error role="alert"></p>
      <div class="sheet-actions"><button type="button" class="btn" data-close>Abbrechen</button><button class="btn primary">Speichern</button></div>
    </form>`);
  bindFormHelpers(s);
  const form = $("[data-vb-edit]", s.element);
  const label = (name) => connector.fields.find((f) => f.name === name)?.label || name;

  // Which settings differ from what is stored (only those are sent).
  const changedValues = () => {
    const all = collect(form, connector);
    const out = {};
    for (const [key, value] of Object.entries(all)) {
      const field = connector.fields.find((f) => f.name === key);
      if (field.secret || String(value ?? "") !== String(values[key] ?? "")) out[key] = value;
    }
    return { all, out };
  };

  // Changing a server, provider, user or number means the stored password must not travel along: ask for it again.
  const checkRebind = () => {
    if (!bound.length || !secretFields.length) return;
    const { out } = changedValues();
    const moved = bound.filter((name) => name in out);
    const missing = secretFields.filter((f) => !form.elements[f.name]?.value);
    const show = moved.length > 0 && missing.length > 0;
    $("[data-vb-rebind]", form).classList.toggle("hidden", !show);
    $(".vb-keep", form)?.classList.toggle("hidden", moved.length > 0);
    for (const f of secretFields) {
      const element = form.elements[f.name];
      if (!element) continue;
      element.placeholder = moved.length ? "Bitte neu eingeben" : "unverändert";
      element.classList.toggle("vb-needed", show && !element.value);
    }
    if (show) {
      $("[data-vb-rebind-text]", form).textContent = `Du hast ${quoteList(moved.map(label))} geändert. Gib dann bitte auch ${quoteList(missing.map((f) => f.label))} neu ein. `
        + "Aus Sicherheitsgründen schickt Kassensturz gespeicherte Zugangsdaten nie an einen geänderten Empfänger.";
    }
  };
  form.addEventListener("input", checkRebind);
  form.addEventListener("change", checkRebind);

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const box = $("[data-vb-error]", form);
    const name = form.elements.vb_name.value.trim();
    if (!name) return showProblem(form, { text: "Bitte einen Namen eingeben.", field: "vb_name" });
    const { all, out } = changedValues();
    const problem = validate(connector, all, { edit: true });
    showProblem(form, problem);
    if (problem) return;
    inlineError(box, "");
    await busy(event.submitter, async () => {
      try {
        await api.patch(`/api/connections/${current.id}`, { name, values: out });
        toast("Gespeichert.");
        s.close();
        invalidateCaches();
        page.refresh();
      } catch (error) {
        if (error.status === 423) return;
        showError(error.status >= 500 ? new Error(friendly(error)) : error);
      }
    });
  });
}

// ---------------------------------------------------------------------------- remove

function openRemove(c, page) {
  if (!c) return;
  const n = c.accounts.length;
  const s = sheet("Verbindung entfernen?", html`
    <p class="muted">„${c.name}“ wird entfernt, die gespeicherten Zugangsdaten werden gelöscht.</p>
    <label class="check"><input type="checkbox" data-vb-deldata>
      <span><b>Auch die geladenen Konten und Buchungen löschen</b><br><span class="small muted">${n
        ? `Sonst ${n === 1 ? "bleibt das Konto" : `bleiben die ${n} Konten`} mit allen Buchungen erhalten, ${n === 1 ? "wird" : "werden"} aber nicht mehr aktualisiert.`
        : "Bisher wurden über diese Verbindung keine Konten geladen."}</span></span></label>
    <div class="sheet-actions"><button class="btn" data-close>Abbrechen</button><button class="btn danger" data-vb-confirm>${icon("trash")} Entfernen</button></div>`);
  const box = $("[data-vb-deldata]", s.element);
  const button = $("[data-vb-confirm]", s.element);
  box.addEventListener("change", () => {
    mount(button, html`${icon("trash")} ${box.checked ? "Mit Daten entfernen" : "Entfernen"}`);
  });
  button.addEventListener("click", () =>
    busy(button, async () => {
      try {
        await api.del(`/api/connections/${c.id}?delete_data=${box.checked ? "true" : "false"}`);
        toast(box.checked ? "Verbindung und Daten entfernt." : "Verbindung entfernt.");
        s.close();
        invalidateCaches();
        page.refresh();
      } catch (error) {
        showError(error);
      }
    }),
  );
}

// ============================================================================ #/mehr/applepay

const TEST_PAYMENT = { amount: "0,01 €", merchant: "Testzahlung", card: "Test" };

function eventTime(ts) {
  if (!ts) return "";
  const day = ts.slice(0, 10);
  const time = ts.slice(11, 16);
  const rel = relativeDays(day);
  const label = rel === "heute" ? "Heute" : rel === "gestern" ? "Gestern" : dateShort(day);
  return time ? `${label}, ${time}` : label;
}

function eventStatus(e) {
  if (e.tx_id) return html`<span class="badge good">zugeordnet</span>`;
  if (e.pending_tx_id) return html`<span class="badge warn">vorgemerkt</span>`;
  return html`<span class="tiny faint">nicht gefunden</span>`;
}

function eventRow(e) {
  const target = e.tx_id || e.pending_tx_id;
  const inner = html`<span class="avatar sm">${icon("wallet")}</span>
    <span class="body"><span class="title">${e.merchant || "Apple Pay"}</span>
      <span class="meta">${[eventTime(e.ts), e.card].filter(Boolean).join(" · ")}</span></span>
    <span class="end"><span class="amount">${eur(e.amount_cents)}</span>${eventStatus(e)}</span>`;
  return target ? html`<button class="item" data-vb-tx="${target}">${inner}</button>` : html`<div class="item">${inner}</div>`;
}

function accountOptions(list, selected, emptyLabel) {
  return html`<option value="">${emptyLabel}</option>${list.map(
    (a) => html`<option value="${a.id}" ${String(a.id) === String(selected ?? "") ? "selected" : ""}>${a.name}</option>`,
  )}`;
}

function iCloudLocation(file) {
  const marker = "com~apple~CloudDocs/";
  const index = (file || "").indexOf(marker);
  return index >= 0 ? `iCloud Drive › ${file.slice(index + marker.length).split("/").join(" › ")}` : "";
}

async function renderApplePay(view, _app) {
  mount(view, html`${backLink()}${skeleton(4)}`);
  const state = { wallet: null, accounts: [], notice: null };

  const draw = async () => {
    const [wallet, accounts] = await Promise.all([api.get("/api/wallet"), loadAccounts(true)]);
    state.wallet = wallet;
    state.accounts = accounts.filter((a) => !a.hidden);
    mount(view, applePayPage(state));
  };
  await draw();

  const redraw = () => draw().catch(showError);
  const offs = [
    on(view, "click", "[data-vb-copy]", (_e, button) => copyText(button.dataset.vbCopy)),
    on(view, "click", "[data-vb=token]", async (_e, button) => {
      const ok = await confirmDialog("Neuen Link erzeugen?",
        "Der bisherige Link funktioniert danach nicht mehr. Du musst den neuen Link in deiner Kurzbefehle-Automation eintragen.",
        { confirm: "Neuen Link erzeugen", danger: true });
      if (!ok) return;
      await busy(button, async () => {
        try {
          await api.post("/api/wallet/token");
          toast("Neuer Link erzeugt. Trag ihn in der Automation ein.");
          state.notice = null;
          await draw();
        } catch (error) {
          showError(error);
        }
      });
    }),
    on(view, "click", "[data-vb=test]", (_e, button) =>
      busy(button, async () => {
        try {
          const response = await fetch(state.wallet.path, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(TEST_PAYMENT),
          });
          const data = await response.json().catch(() => ({}));
          if (!response.ok) throw new Error(data.detail || `Fehler ${response.status}`);
          state.notice = { kind: "sent", txId: data.transaction_id };
        } catch (error) {
          state.notice = { kind: "failed", text: error.message };
        }
        await redraw();
      }),
    ),
    on(view, "click", "[data-vb=del-test]", (_e, button) =>
      busy(button, async () => {
        try {
          await api.del(`/api/transactions/${button.dataset.id}`);
          state.notice = { kind: "deleted" };
          invalidateCaches();
          await draw();
        } catch (error) {
          showError(error);
        }
      }),
    ),
    on(view, "click", "[data-vb=dismiss]", () => {
      state.notice = null;
      view.querySelector("[data-vb-notice]")?.remove();
    }),
    on(view, "click", "[data-vb-tx]", (_e, button) => openTransaction(Number(button.dataset.vbTx), { onChange: redraw })),
    on(view, "change", "[data-vb-card]", async (_e, select) => {
      const mapping = { ...(state.wallet.mapping || {}) };
      if (select.value) mapping[select.dataset.vbCard] = Number(select.value);
      else delete mapping[select.dataset.vbCard];
      try {
        await api.patch("/api/wallet", { mapping });
        state.wallet.mapping = mapping;
        toast(`${select.dataset.vbCard}: gespeichert.`);
      } catch (error) {
        showError(error);
        await redraw();
      }
    }),
    on(view, "change", "[data-vb-default]", async (_e, select) => {
      try {
        await api.patch("/api/wallet", { default_account: select.value ? Number(select.value) : null });
        state.wallet.default_account = select.value ? Number(select.value) : null;
        toast("Standardkonto gespeichert.");
      } catch (error) {
        showError(error);
        await redraw();
      }
    }),
  ];
  return () => offs.forEach((off) => off());
}

function noticeHtml(notice) {
  if (!notice) return "";
  const close = html`<button class="btn ghost icon small" data-vb="dismiss" aria-label="Hinweis schließen">${icon("close")}</button>`;
  if (notice.kind === "sent") {
    return html`<div class="callout good vb-notice" data-vb-notice>${icon("check")}<div>
      <div class="title">Testzahlung angekommen</div>
      <div class="text">Sie steht jetzt als vorgemerkte Ausgabe über 0,01 € in deinen Buchungen. Lösche sie danach unter
        <a href="#/buchungen?kind=pending">Buchungen → Vorgemerkt</a>${notice.txId ? html` oder <button class="linklike" data-vb="del-test" data-id="${notice.txId}">gleich hier</button>` : ""}.</div></div>${close}</div>`;
  }
  if (notice.kind === "deleted") {
    return html`<div class="callout good vb-notice" data-vb-notice>${icon("check")}<div><div class="title">Testbuchung gelöscht</div>
      <div class="text">Die Verbindung zu Kassensturz funktioniert. Jetzt fehlt nur noch die Automation auf deinem iPhone.</div></div>${close}</div>`;
  }
  return html`<div class="callout alert vb-notice" data-vb-notice>${icon("alert")}<div><div class="title">Testzahlung kam nicht an</div>
    <div class="text">${notice.text}</div></div>${close}</div>`;
}

function applePayPage(state) {
  const w = state.wallet;
  const url = `${location.origin}${w.path}`;
  const local = LOCAL_HOSTS.includes(location.hostname);
  const cards = (w.cards || []).filter((card) => card !== TEST_PAYMENT.card);
  const cloud = iCloudLocation(w.file);
  // A test payment whose booking was deleted has done its job: no need to list it forever.
  const isOldTest = (e) => e.card === TEST_PAYMENT.card && e.merchant === TEST_PAYMENT.merchant && !e.tx_id && !e.pending_tx_id;
  const events = (w.events || []).filter((e) => !isOldTest(e));

  return html`
    ${backLink()}
    <div class="page-head">
      <div><h1>Apple Pay</h1><div class="sub">Zahlungen sofort sehen, nicht erst nach der Bankbuchung</div></div>
    </div>
    <div class="vb-grid">
      <div class="stack">
        <section class="card">
          <p class="vb-lead">Mit einer Automation in der Kurzbefehle-App schickt dein iPhone jede Apple-Pay-Zahlung sofort an Kassensturz.
            Sie erscheint direkt als <span class="badge warn">vorgemerkt</span> und wird mit der Buchung der Bank zusammengeführt, sobald diese ankommt. Doppelt gezählt wird nichts.</p>
          <div class="field mt-2"><label>Dein persönlicher Link</label>${copyBox(url)}
            <span class="help">Behandle ihn wie ein Passwort: Wer den Link kennt, kann Zahlungen eintragen.</span></div>
          ${local ? html`<div class="callout warn mb-2">${icon("alert")}<div><div class="title">So klappt es vom iPhone aus nicht</div>
            <div class="text">Der Link zeigt auf „${location.hostname}“, also auf diesen Rechner selbst. Öffne Kassensturz über die Netzwerkadresse deines Rechners oder über Tailscale und kopiere den Link dort.</div></div></div>` : ""}
          <button class="btn small" data-vb="token">${icon("refresh")} Neuen Link erzeugen</button>
        </section>

        <section class="card">
          <div class="card-head"><h2>So richtest du die Automation ein</h2></div>
          <ol class="steps">
            <li>Öffne auf dem iPhone die App <b>Kurzbefehle</b> und tippe unten auf <b>Automation</b>.</li>
            <li>Tippe auf <b>Neue Automation</b> (oder <b>+</b>) und wähle <b>Wallet</b>, bei älteren iOS-Versionen <b>Transaktion</b>.</li>
            <li>Wähle deine Karten aus und stelle <b>Sofort ausführen</b> ein.</li>
            <li>Füge die Aktion <b>Inhalte von URL abrufen</b> hinzu. URL: dein Link von oben. Methode: <b>POST</b>, Anfragetext: <b>JSON</b>.</li>
            <li>Lege im Anfragetext drei Textfelder an und setze den Wert jeweils über <b>Kurzbefehleingabe</b>:
              <table class="data vb-fields mt-1">
                <thead><tr><th>Schlüssel</th><th>Wert aus der Kurzbefehleingabe</th></tr></thead>
                <tbody>
                  <tr><td><code>amount</code></td><td>Betrag</td></tr>
                  <tr><td><code>merchant</code></td><td>Händler</td></tr>
                  <tr><td><code>card</code></td><td>Karte oder Ausweis</td></tr>
                </tbody>
              </table></li>
            <li>Fertig. Deine nächste Zahlung erscheint unter „Letzte Zahlungen“.</li>
          </ol>
          <div class="callout info mt-2">${icon("phone")}<div><div class="title">Dein iPhone muss Kassensturz erreichen</div>
            <div class="text">Zu Hause im selben WLAN, wenn du Kassensturz mit der Option „Kassensturz im Netzwerk erreichbar“ startest, unterwegs zum Beispiel über Tailscale. Nur kontaktlose Apple-Pay-Zahlungen lösen die Automation aus.</div></div></div>
        </section>

        <section class="card">
          <div class="card-head"><h2>${icon("file")} Ohne Netzwerk: Textdatei</h2></div>
          <p>Erreicht dein iPhone den Server nicht, hängt die Automation jede Zahlung an eine Textdatei in iCloud Drive an. Kassensturz liest neue Zeilen, sobald die Datei auf deinem Rechner angekommen ist.</p>
          <ol class="steps">
            <li>Statt „Inhalte von URL abrufen“ die Aktion <b>An Textdatei anhängen</b> wählen.</li>
            <li>Datei${cloud ? html`: <b>${cloud}</b>` : ""}. Auf deinem Rechner liegt sie hier:${copyBox(w.file)}</li>
            <li>Pro Zahlung eine Zeile: <code>Datum|Händler|Betrag|Karte</code></li>
          </ol>
        </section>
      </div>

      <div class="stack">
        <section class="card">
          <div class="card-head"><h2>${icon("card")} Karten zuordnen</h2></div>
          <p class="small muted">Auf welches Konto gehören die Zahlungen einer Karte?</p>
          ${cards.length
            ? cards.map((card, i) => html`<div class="field vb-map"><label for="vb-card-${i}">${card}</label>
                <select class="input" id="vb-card-${i}" data-vb-card="${card}">${accountOptions(state.accounts, w.mapping?.[card], "Standardkonto verwenden")}</select></div>`)
            : html`<p class="small faint">Noch keine Karte bekannt. Nach der ersten Zahlung legst du hier fest, zu welchem Konto sie gehört.</p>`}
          <div class="field vb-map"><label for="vb-default">Alle anderen Karten</label>
            <select class="input" id="vb-default" data-vb-default>${accountOptions(state.accounts, w.default_account, "Automatisch wählen")}</select>
            <span class="help">Gilt für Karten, die oben nicht zugeordnet sind. „Automatisch“ nimmt deine erste Kreditkarte oder dein erstes Girokonto.</span></div>
        </section>

        <section class="card tight">
          <div class="card-head vb-events-head"><h2>Letzte Zahlungen</h2>
            <button class="btn small" data-vb="test">${icon("sparkle")} Testzahlung senden</button></div>
          ${noticeHtml(state.notice)}
          ${events.length
            ? html`<div class="list vb-events">${events.map(eventRow)}</div>`
            : emptyState("wallet", "Noch keine Zahlungen", "Sobald deine Automation die erste Zahlung schickt, steht sie hier. Mit „Testzahlung senden“ prüfst du vorher, ob alles ankommt.")}
          <p class="tiny faint vb-legend"><b>vorgemerkt</b>: wartet auf die Buchung der Bank · <b>zugeordnet</b>: mit der Bankbuchung zusammengeführt · <b>nicht gefunden</b>: keine passende Bankbuchung nach 14 Tagen, zählt nicht mehr mit</p>
        </section>
      </div>
    </div>`;
}
