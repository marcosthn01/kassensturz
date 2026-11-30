// Mehr: the menu plus the sub-pages Konten, Kategorien & Regeln, Import & Export and Einstellungen.
// (Verbindungen and Apple Pay live in pages/verbindungen.js.)
//
// Event handlers are delegated to the page's own root element (not to `view`), so they disappear
// with the markup when the page is re-rendered or left.

import { api, qs } from "../lib/api.js";
import { $, avatar, busy, confirmDialog, copyText, emptyState, formData, html, icon, mount, on, sheet, showError, skeleton, toast } from "../lib/dom.js";
import { ACCOUNT_TYPES, centsToInput, dateDE, dateShort, eur, parseEuro } from "../lib/format.js";
import { disablePush, enablePush, PUSH_HELP, pushStatus } from "../lib/push.js";
import { accounts as loadAccounts, categories as loadCategories, invalidateCaches, pickCategory } from "../lib/shared.js";

export const css = true;

export async function render(view, route, app) {
  const sub = route.parts[1] || "";
  const page = PAGES[sub];
  if (!page) {
    mount(view, html`<div class="mehr">${backLink()}${emptyState("alert", "Seite nicht gefunden", "Diesen Bereich gibt es nicht.", html`<a class="btn" href="#/mehr">Zur Übersicht</a>`)}</div>`);
    return null;
  }
  return page(view, route, app);
}

// ---------------------------------------------------------------------------- shared bits

function backLink() {
  return html`<a class="mehr-back" href="#/mehr">${icon("left")}<span>Mehr</span></a>`;
}

function pageHead(title, sub = "", actions = "") {
  return html`${backLink()}
    <div class="page-head"><div><h1>${title}</h1>${sub ? html`<div class="sub">${sub}</div>` : ""}</div>
      ${actions ? html`<div class="actions">${actions}</div>` : ""}</div>`;
}

/** Mount the page into `view` and return its root element (the target for delegated events). */
function page(view, content) {
  mount(view, html`<div class="mehr">${content}</div>`);
  return view.firstElementChild;
}

function loading(view, title) {
  mount(view, html`<div class="mehr">${pageHead(title)}${skeleton(4)}</div>`);
}

function field(label, control, { help = "", id = "" } = {}) {
  return html`<div class="field">${id ? html`<label for="${id}">${label}</label>` : html`<span>${label}</span>`}${control}${help ? html`<small class="help">${help}</small>` : ""}</div>`;
}

function accountIcon(a) {
  return { depot: "wealth", credit: "card", savings: "landmark", cash: "banknote" }[a.type] || (a.shared ? "shared" : "bank");
}

function plural(n, one, many) {
  return `${n.toLocaleString("de-DE")} ${n === 1 ? one : many}`;
}

function currentTheme() {
  const set = document.documentElement.dataset.theme;
  if (set) return set;
  return matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

async function logout(button) {
  await busy(button, async () => {
    try {
      await api.post("/api/auth/logout");
      location.reload();
    } catch (error) {
      showError(error);
    }
  });
}

const SHARED_EXPLAINED = "Jede Ausgabe von diesem Konto zählt voll als deine Ausgabe. Einzahlungen deiner Partnerin oder deines Partners zählen als Einnahme „Beitrag Partner/in“.";

// ---------------------------------------------------------------------------- menu

const MENU = [
  {
    title: "Planen",
    mobileOnly: true, // on desktop these two are in the sidebar
    items: [
      { href: "#/budgets", icon: "budget", label: "Budgets", text: "Ausgabengrenzen pro Kategorie" },
      { href: "#/vermoegen", icon: "wealth", label: "Vermögen", text: "Alle Konten, Depot und Notgroschen" },
    ],
  },
  {
    title: "Konten & Daten",
    items: [
      { href: "#/mehr/verbindungen", icon: "link", label: "Verbindungen", text: "Banken, Trade Republic, E-Mail", slot: "connections" },
      { href: "#/mehr/konten", icon: "bank", label: "Konten", text: "Namen, Gemeinschaftskonto, was mitzählt" },
      { href: "#/mehr/applepay", icon: "wallet", label: "Apple Pay", text: "Kartenzahlungen sofort sehen" },
      { href: "#/mehr/import", icon: "upload", label: "Import & Export", text: "CSV hochladen, Daten sichern" },
    ],
  },
  {
    title: "Einrichten",
    items: [
      { href: "#/mehr/kategorien", icon: "tag", label: "Kategorien & Regeln", text: "Eigene Kategorien, feste Zuordnungen" },
      { href: "#/mehr/einstellungen", icon: "settings", label: "Einstellungen", text: "Zeitraum, Puffer, Namen, Passwort" },
      { kind: "theme" },
      { kind: "logout" },
    ],
  },
];

function themeItem() {
  const dark = currentTheme() === "dark";
  return html`<div class="item mehr-link mehr-theme">
    <span class="mehr-ico">${icon(dark ? "moon" : "sun")}</span>
    <span class="body"><span class="title">Darstellung</span><span class="meta">Hell oder dunkel</span></span>
    <span class="segmented" role="group" aria-label="Darstellung">
      <button type="button" data-theme-set="light" class="${dark ? "" : "active"}" aria-pressed="${dark ? "false" : "true"}">Hell</button>
      <button type="button" data-theme-set="dark" class="${dark ? "active" : ""}" aria-pressed="${dark ? "true" : "false"}">Dunkel</button>
    </span>
  </div>`;
}

function menuItem(m) {
  if (m.kind === "theme") return themeItem();
  if (m.kind === "logout") {
    return html`<button class="item mehr-link mehr-logout" data-action="logout">
      <span class="mehr-ico">${icon("logout")}</span>
      <span class="body"><span class="title">Abmelden</span><span class="meta">Auf diesem Gerät abmelden</span></span>
      ${icon("right", "mehr-chev")}
    </button>`;
  }
  return html`<a class="item mehr-link" href="${m.href}">
    <span class="mehr-ico">${icon(m.icon)}</span>
    <span class="body"><span class="title">${m.label}</span><span class="meta">${m.text}</span></span>
    ${m.slot ? html`<span class="end mehr-slot" data-slot="${m.slot}"></span>` : ""}
    ${icon("right", "mehr-chev")}
  </a>`;
}

async function renderMenu(view, _route, app) {
  const root = page(view, html`
    <div class="page-head"><div>
      <h1>Mehr</h1>
      <div class="sub">Konten, Regeln, Import und alles rund um die App</div>
    </div></div>
    ${MENU.map((section) => html`<section class="mehr-section ${section.mobileOnly ? "m-only" : ""}">
      <div class="section-title">${section.title}</div>
      <div class="mehr-menu">${section.items.map(menuItem)}</div>
    </section>`)}`);

  on(root, "click", "[data-theme-set]", (_e, button) => {
    const theme = button.dataset.themeSet;
    if (theme === currentTheme() && document.documentElement.dataset.theme) return;
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem("ks-theme", theme);
    } catch {
      /* storage unavailable (private mode): the choice lasts until reload */
    }
    app.refresh();
  });
  on(root, "click", "[data-action=logout]", (_e, button) => logout(button));

  // A live hint next to "Verbindungen" (problems first); the menu works without it.
  api.get("/api/connections").catch(() => null).then((connections) => {
    if (!root.isConnected) return;
    const connectionSlot = $("[data-slot=connections]", root);
    if (connections && connectionSlot) {
      const errors = connections.filter((c) => c.status === "error").length;
      const logins = connections.filter((c) => c.status === "needs_login").length;
      mount(connectionSlot, errors
        ? html`<span class="badge alert">${icon("alert")} Fehler</span>`
        : logins
          ? html`<span class="badge warn">${icon("alert")} Anmeldung nötig</span>`
          : connections.length
            ? html`<span class="meta">${connections.length} verbunden</span>`
            : "");
    }
  });
  return null;
}

// ---------------------------------------------------------------------------- Konten

// Accounts without a connection come from a CSV import or were created by hand.
const fromCsv = (a) => a.manual && String(a.external_id || "").startsWith("csv:");
const sourceText = (a) => (fromCsv(a) ? "per CSV-Import" : a.manual ? "manuell gepflegt" : a.connection_name ? `über ${a.connection_name}` : "");

function accountRow(a) {
  const badges = [];
  if (a.shared) badges.push(html`<span class="badge accent">${icon("shared")} Gemeinschaftskonto</span>`);
  if (a.manual) badges.push(html`<span class="badge">${fromCsv(a) ? "CSV-Import" : "manuell"}</span>`);
  if (a.hidden) badges.push(html`<span class="badge">${icon("eyeoff")} ausgeblendet</span>`);
  if (!a.hidden && !a.include_networth) badges.push(html`<span class="badge">nicht im Vermögen</span>`);
  if (a.connection_status === "needs_login") badges.push(html`<span class="badge warn">Anmeldung nötig</span>`);
  if (a.connection_status === "error") badges.push(html`<span class="badge alert">Abruf-Fehler</span>`);
  const source = sourceText(a);
  const meta = [a.institution && a.institution !== "Manuell" ? a.institution : "", source].filter(Boolean).join(" · ") || ACCOUNT_TYPES[a.type] || "";
  const balance = a.balance_cents ?? null;
  return html`<button class="item acc-row" data-account="${a.id}">
    <span class="avatar sm">${icon(accountIcon(a))}</span>
    <span class="body">
      <span class="title">${a.name}</span>
      <span class="meta">${meta}</span>
      ${badges.length ? html`<span class="acc-badges">${badges}</span>` : ""}
    </span>
    <span class="end">
      <span class="amount ${balance < 0 ? "neg" : ""}">${balance === null ? "–" : eur(balance)}</span>
      <span class="meta">${a.balance_date ? `Stand ${dateShort(a.balance_date)}` : "kein Stand"}</span>
    </span>
  </button>`;
}

function sharedBlock(checked, holders) {
  return html`
    <label class="check"><input type="checkbox" name="shared" ${checked ? "checked" : ""}><span><b>Gemeinschaftskonto</b><br>
      <span class="small muted">Ein Konto, das du mit deiner Partnerin oder deinem Partner teilst.</span></span></label>
    <div class="shared-box ${checked ? "" : "hidden"}" data-shared-box>
      ${field("Kontoinhaber", html`<input class="input" id="acc-holders" name="holders" value="${holders || ""}" maxlength="120" placeholder="z. B. Max Mustermann und Lena Schneider">`, { id: "acc-holders", help: "Namen wie auf dem Kontoauszug, mit „und“ getrennt." })}
      <div class="callout info">${icon("shared")}<div class="text">${SHARED_EXPLAINED} Die anderen Kontoinhaber erkennt Kassensturz dabei automatisch; weitere Namen kannst du unter <a href="#/mehr/einstellungen" data-close>Einstellungen</a> eintragen.</div></div>
    </div>`;
}

function typeOptions(selected) {
  return Object.entries(ACCOUNT_TYPES).map(([value, label]) => html`<option value="${value}" ${value === selected ? "selected" : ""}>${label}</option>`);
}

function wireSharedToggle(sheetElement) {
  on(sheetElement, "change", "input[name=shared]", (_e, box) => {
    $("[data-shared-box]", sheetElement).classList.toggle("hidden", !box.checked);
  });
}

function editAccount(a, app) {
  const s = sheet(a.name, html`
    <form data-account-form novalidate>
      <div class="acc-facts small">
        <span class="avatar sm">${icon(accountIcon(a))}</span>
        <span class="muted">${[a.institution, a.iban ? a.iban.replace(/(.{4})/g, "$1 ").trim() : "", sourceText(a)].filter(Boolean).join(" · ")}</span>
      </div>
      ${field("Name", html`<input class="input" id="acc-name" name="name" value="${a.name}" maxlength="60" required>`, { id: "acc-name" })}
      ${field("Art", html`<select class="input" id="acc-type" name="type">${typeOptions(a.type)}</select>`, { id: "acc-type" })}
      ${a.manual ? field("Kontostand heute", html`<div class="input-suffix"><input class="input" id="acc-balance" name="balance" inputmode="decimal" value="${centsToInput(a.balance_cents ?? 0)}"><span>€</span></div>`,
        { id: "acc-balance", help: fromCsv(a)
          ? `Kommt beim nächsten CSV-Import wieder aus der Datei. Stand: ${a.balance_date ? dateDE(a.balance_date) : "unbekannt"}.`
          : `Manuelle Konten aktualisierst du selbst. Zuletzt eingetragen: ${a.balance_date ? dateDE(a.balance_date) : "noch nie"}.` }) : ""}
      <div class="sheet-sub">Was zählt mit</div>
      <label class="check"><input type="checkbox" name="include_liquid" ${a.include_liquid ? "checked" : ""}><span><b>Zählt zum frei verfügbaren Geld</b><br>
        <span class="small muted">Für Konten, von denen du im Alltag bezahlst. Fließt in „frei verfügbar“ und die Prognose ein.</span></span></label>
      <label class="check"><input type="checkbox" name="include_networth" ${a.include_networth ? "checked" : ""}><span><b>Zählt zum Vermögen</b><br>
        <span class="small muted">Erscheint in der Vermögensübersicht.</span></span></label>
      <label class="check"><input type="checkbox" name="hidden" ${a.hidden ? "checked" : ""}><span><b>Ausblenden</b><br>
        <span class="small muted">Für alte oder doppelte Konten: Das Konto und seine Buchungen zählen nirgends mehr mit, bleiben aber gespeichert.</span></span></label>
      ${sharedBlock(a.shared, a.holders)}
      <div class="sheet-actions">
        <button type="button" class="btn danger" data-action="delete">${icon("trash")} Löschen</button>
        <span class="spacer"></span>
        <button class="btn primary">Speichern</button>
      </div>
    </form>`);
  wireSharedToggle(s.element);

  $("[data-account-form]", s.element).addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = formData(event.target);
    const body = {};
    const name = data.name.trim();
    if (!name) return toast("Bitte gib dem Konto einen Namen.", { error: true });
    if (name !== a.name) body.name = name;
    if (data.type !== a.type) body.type = data.type;
    for (const key of ["include_liquid", "include_networth", "hidden", "shared"]) {
      if (Boolean(data[key]) !== Boolean(a[key])) body[key] = data[key] ? 1 : 0;
    }
    if (data.shared && data.holders.trim() !== (a.holders || "")) body.holders = data.holders.trim();
    if (a.manual && data.balance.trim()) {
      const cents = parseEuro(data.balance);
      if (cents === null) return toast("Den Kontostand bitte als Betrag eingeben, z. B. 250,00.", { error: true });
      if (cents !== a.balance_cents) body.balance = centsToInput(cents);
    }
    if (!Object.keys(body).length) return s.close();
    await busy(event.submitter, async () => {
      try {
        await api.patch(`/api/accounts/${a.id}`, body);
        toast("Konto gespeichert.");
        s.close();
        app.refresh();
      } catch (error) {
        showError(error);
      }
    });
  });

  on(s.element, "click", "[data-action=delete]", async () => {
    let count = null;
    try {
      count = (await api.get(`/api/transactions${qs({ account: a.id, limit: 1 })}`)).total;
    } catch {
      /* the question works without the number */
    }
    const what = count === null ? "alle Buchungen darauf" : count === 0 ? "es hat keine Buchungen" : count === 1 ? "die eine Buchung darauf" : `alle ${count.toLocaleString("de-DE")} Buchungen darauf`;
    const text = `„${a.name}“ und ${what} werden endgültig gelöscht.` +
      (a.manual ? "" : " Gehört es zu einer Verbindung, taucht es beim nächsten Abruf wieder auf – dann lieber „Ausblenden“.");
    const ok = await confirmDialog("Konto löschen?", count === 0 ? `„${a.name}“ wird gelöscht. Es hat keine Buchungen.` : text, { confirm: "Konto löschen", danger: true });
    if (!ok) return;
    try {
      await api.del(`/api/accounts/${a.id}`);
      toast("Konto gelöscht.");
      s.close();
      app.refresh();
    } catch (error) {
      showError(error);
    }
  });
}

function addAccount(app) {
  const s = sheet("Konto anlegen", html`
    <form data-new-account novalidate>
      <p class="muted small">Für Geld ohne Bankverbindung, z. B. Bargeld, ein Sparbuch oder die Urlaubskasse. Den Stand trägst du selbst ein.</p>
      ${field("Name", html`<input class="input" id="new-name" name="name" maxlength="60" required placeholder="z. B. Bargeld">`, { id: "new-name" })}
      ${field("Art", html`<select class="input" id="new-type" name="type">${typeOptions("cash")}</select>`, { id: "new-type" })}
      ${field("Kontostand heute", html`<div class="input-suffix"><input class="input" id="new-balance" name="balance" inputmode="decimal" placeholder="0,00"><span>€</span></div>`,
        { id: "new-balance", help: "Schulden mit Minus eintragen, z. B. −120,00." })}
      ${sharedBlock(false, "")}
      <div class="sheet-actions">
        <button type="button" class="btn" data-close>Abbrechen</button>
        <button class="btn primary">${icon("plus")} Konto anlegen</button>
      </div>
    </form>`);
  wireSharedToggle(s.element);
  $("[data-new-account]", s.element).addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = formData(event.target);
    const name = data.name.trim();
    if (!name) return toast("Bitte gib dem Konto einen Namen.", { error: true });
    const cents = data.balance.trim() ? parseEuro(data.balance) : 0;
    if (cents === null) return toast("Den Kontostand bitte als Betrag eingeben, z. B. 250,00.", { error: true });
    const body = { name, type: data.type, balance: centsToInput(cents), institution: "Manuell", shared: Boolean(data.shared) };
    if (data.shared) body.holders = data.holders.trim();
    await busy(event.submitter, async () => {
      try {
        await api.post("/api/accounts", body);
        toast("Konto angelegt.");
        s.close();
        app.refresh();
      } catch (error) {
        showError(error);
      }
    });
  });
}

async function renderKonten(view, _route, app) {
  loading(view, "Konten");
  const list = await api.get("/api/accounts");
  const groups = [
    { title: "Alltagskonten", items: list.filter((a) => !a.hidden && a.include_liquid), sum: true },
    { title: "Rücklagen & Depots", items: list.filter((a) => !a.hidden && !a.include_liquid), sum: true },
    { title: "Ausgeblendet", items: list.filter((a) => a.hidden), sum: false },
  ].filter((g) => g.items.length);
  const visible = list.filter((a) => !a.hidden).length;
  const addButton = html`<button class="btn primary" data-action="add-account">${icon("plus")} Konto</button>`;

  const root = page(view, html`
    ${pageHead("Konten", list.length ? `${plural(visible, "Konto", "Konten")}${list.length > visible ? ` · ${list.length - visible} ausgeblendet` : ""} · Tippe auf ein Konto, um es anzupassen` : "", addButton)}
    ${list.length ? html`<div class="mehr-split">
      <div>${groups.map((g) => html`<section>
        <div class="sec-head"><span class="section-title">${g.title}</span>${g.sum ? html`<span class="sum num">${eur(g.items.reduce((s, a) => s + (a.balance_cents || 0), 0))}</span>` : html`<span class="sum">${plural(g.items.length, "Konto", "Konten")}</span>`}</div>
        <div class="card tight"><div class="list">${g.items.map(accountRow)}</div></div>
      </section>`)}</div>
      <aside class="card mehr-aside">
        <h3>So zählen deine Konten</h3>
        <dl class="explain">
          <dt>Alltagskonten</dt><dd>Girokonten und Kreditkarten, von denen du bezahlst. Daraus berechnet Kassensturz „frei verfügbar“ und die Prognose.</dd>
          <dt>Rücklagen & Depots</dt><dd>Tagesgeld und Depots zählen zum Vermögen und zum Notgroschen, aber nicht zum Alltagsgeld.</dd>
          <dt>Gemeinschaftskonto</dt><dd>${SHARED_EXPLAINED} <a href="#/mehr/einstellungen">Partnername einstellen</a></dd>
          <dt>Ausgeblendet</dt><dd>Zählt nirgends mehr mit. Die Buchungen bleiben gespeichert.</dd>
        </dl>
        <a class="btn small mt-1" href="#/mehr/verbindungen">${icon("link")} Bank verbinden</a>
      </aside>
    </div>`
    : html`<div class="card">${emptyState("bank", "Noch keine Konten", "Verbinde deine Bank, lade eine CSV-Datei hoch oder lege ein manuelles Konto an, z. B. für Bargeld.",
      html`<div class="row wrap empty-actions"><a class="btn primary" href="#/mehr/verbindungen">${icon("link")} Bank verbinden</a><a class="btn" href="#/mehr/import">${icon("upload")} CSV importieren</a><button class="btn" data-action="add-account">${icon("plus")} Konto anlegen</button></div>`)}</div>`}`);

  on(root, "click", "[data-account]", (_e, row) => {
    const account = list.find((a) => a.id === Number(row.dataset.account));
    if (account) editAccount(account, app);
  });
  on(root, "click", "[data-action=add-account]", () => addAccount(app));
  return null;
}

// ---------------------------------------------------------------------------- Kategorien & Regeln

const KIND_SECTIONS = [
  [["expense"], "Ausgaben"],
  [["income", "neutral"], "Einnahmen & Umbuchungen"],
];

const EXAMPLES = {
  wohnen: "Garten", lebensmittel: "Getränkemarkt", essen: "Kantine", mobilitaet: "Fahrrad", shopping: "Möbel", freizeit: "Verein",
  reisen: "Camping", gesundheit: "Brille", versicherungen: "Kfz-Versicherung", finanzen: "Kontoführung", bildung: "Sprachkurs",
  familie: "Kita", geschenke: "Patenkind", einnahmen: "Flohmarkt", umbuchungen: "Bausparvertrag",
};

function groupCard(g) {
  const custom = g.children.filter((c) => !c.builtin).length;
  return html`<section class="card cat-group">
    <div class="cat-head">${avatar(g.key, g.icon)}
      <div class="body"><h3>${g.name}</h3><span class="small muted">${plural(g.children.length, "Unterkategorie", "Unterkategorien")}${custom ? ` · ${custom} eigene` : ""}</span></div>
    </div>
    <div class="cat-tags">
      ${g.children.map((c) => (c.builtin
        ? html`<span class="cat-tag">${c.name}</span>`
        : html`<button type="button" class="cat-tag custom" data-edit-cat="${c.id}" aria-label="${c.name} bearbeiten">${c.name}${icon("edit")}</button>`))}
      <button type="button" class="cat-tag add" data-add-cat="${g.id}">${icon("plus")} Eigene</button>
    </div>
  </section>`;
}

function categoriesView(groups) {
  return html`
    <p class="small muted tab-intro">Eingebaute Kategorien sind fest. Eigene Unterkategorien (grün) kannst du umbenennen und löschen.</p>
    ${KIND_SECTIONS.map(([kinds, title]) => {
      const list = groups.filter((g) => kinds.includes(g.kind));
      return list.length ? html`<div class="section-title">${title}</div><div class="cat-columns">${list.map(groupCard)}</div>` : "";
    })}`;
}

function ruleLabel(rule) {
  if (rule.field === "merchant") return rule.merchant || rule.pattern;
  if (rule.field === "iban") return `IBAN ${rule.pattern}`;
  return `enthält „${rule.pattern}“`;
}

function rulesView(rules, info) {
  const intro = html`<div class="callout rules-intro">${icon("info")}<div class="text">Regeln ordnen Buchungen automatisch einer Kategorie zu – auch alle künftigen.
    Änderst du bei einer Buchung die Kategorie und wählst „Für alle übernehmen“, entsteht automatisch eine Regel für diesen Händler. Was du von Hand einordnest, überschreibt keine Regel.</div></div>`;
  if (!rules.length) {
    return html`<div class="rules-wrap">${intro}<div class="card mt-2">${emptyState("tag", "Noch keine Regeln", "Lege eine Regel an, z. B. „enthält Edeka → Supermarkt“, oder ändere bei einer Buchung die Kategorie für alle Buchungen eines Händlers.",
      html`<button class="btn primary" data-action="add-rule">${icon("plus")} Regel anlegen</button>`)}</div></div>`;
  }
  return html`<div class="rules-wrap">${intro}
    <div class="card tight mt-2"><div class="list">${rules.map((rule) => {
      const target = info.get(rule.category_id);
      const parts = [rule.field === "merchant" ? "Händler" : rule.field === "iban" ? "Konto" : "Text"];
      if (rule.amount_sign < 0) parts.push("nur Ausgaben");
      if (rule.amount_sign > 0) parts.push("nur Einnahmen");
      return html`<div class="item rule-row">
        ${avatar(target?.group.key, target?.group.icon, true)}
        <span class="body">
          <span class="title">${ruleLabel(rule)}</span>
          <span class="meta"><span class="rule-target">→ ${rule.category || target?.name || "Kategorie gelöscht"}</span> · ${parts.join(" · ")}</span>
        </span>
        <button type="button" class="btn ghost icon small" data-del-rule="${rule.id}" aria-label="Regel löschen" title="Regel löschen">${icon("trash")}</button>
      </div>`;
    })}</div></div></div>`;
}

function addSubcategory(group, app) {
  const s = sheet(`Neue Kategorie in ${group.name}`, html`
    <form data-new-cat novalidate>
      ${field("Name", html`<input class="input" id="cat-name" name="name" maxlength="40" required placeholder="z. B. ${EXAMPLES[group.key] || "Garten"}">`,
        { id: "cat-name", help: `Erscheint unter „${group.name}“ und lässt sich bei jeder Buchung auswählen.` })}
      <div class="sheet-actions"><button type="button" class="btn" data-close>Abbrechen</button><button class="btn primary">Anlegen</button></div>
    </form>`);
  $("[data-new-cat]", s.element).addEventListener("submit", async (event) => {
    event.preventDefault();
    const name = event.target.name.value.trim();
    if (!name) return toast("Bitte einen Namen eingeben.", { error: true });
    await busy(event.submitter, async () => {
      try {
        await api.post("/api/categories", { parent_id: group.id, name });
        toast(`„${name}“ angelegt.`);
        s.close();
        app.refresh();
      } catch (error) {
        showError(error);
      }
    });
  });
}

function editCategory(category, group, app) {
  const s = sheet("Kategorie bearbeiten", html`
    <form data-edit-cat-form novalidate>
      ${field("Name", html`<input class="input" id="cat-rename" name="name" maxlength="40" required value="${category.name}">`, { id: "cat-rename", help: `Eigene Unterkategorie in „${group.name}“.` })}
      <div class="row wrap cat-links small">
        <a href="#/buchungen?category=${category.id}" data-close>Buchungen ansehen</a>
        <a href="#/analyse/kategorie/${category.id}" data-close>Auswertung</a>
      </div>
      <div class="sheet-actions">
        <button type="button" class="btn danger" data-action="delete">${icon("trash")} Löschen</button>
        <span class="spacer"></span>
        <button class="btn primary">Speichern</button>
      </div>
    </form>`);
  $("[data-edit-cat-form]", s.element).addEventListener("submit", async (event) => {
    event.preventDefault();
    const name = event.target.name.value.trim();
    if (!name) return toast("Bitte einen Namen eingeben.", { error: true });
    if (name === category.name) return s.close();
    await busy(event.submitter, async () => {
      try {
        await api.patch(`/api/categories/${category.id}`, { name });
        toast("Umbenannt.");
        s.close();
        app.refresh();
      } catch (error) {
        showError(error);
      }
    });
  });
  on(s.element, "click", "[data-action=delete]", async () => {
    const ok = await confirmDialog("Kategorie löschen?",
      `„${category.name}“ wird gelöscht, ebenso Regeln und ein Budget dafür. Die Buchungen darin ordnet Kassensturz automatisch neu ein.`,
      { confirm: "Löschen", danger: true });
    if (!ok) return;
    try {
      await api.del(`/api/categories/${category.id}`);
      toast("Kategorie gelöscht.");
      s.close();
      app.refresh();
    } catch (error) {
      showError(error);
    }
  });
}

function addRule(info, onSaved) {
  let categoryId = null;
  let sign = 0;
  let previewTimer = 0;
  const s = sheet("Regel anlegen", html`
    <form data-rule-form novalidate>
      ${field("Suchtext", html`<input class="input" id="rule-pattern" name="pattern" maxlength="80" required placeholder="z. B. Edeka, Miete, Spotify" autocomplete="off">`,
        { id: "rule-pattern", help: "Gesucht wird in Empfänger bzw. Auftraggeber, Verwendungszweck und Buchungstext. Groß- und Kleinschreibung ist egal." })}
      <p class="small faint rule-preview" data-preview aria-live="polite"></p>
      <div class="field"><span>Kategorie</span>
        <button type="button" class="btn rule-pick" data-pick-cat><span class="avatar sm">${icon("tag")}</span><span class="label">Kategorie wählen</span>${icon("right")}</button>
      </div>
      <div class="field"><span>Gilt für</span>
        <div class="segmented full" role="group" aria-label="Gilt für">
          <button type="button" data-sign="0" class="active" aria-pressed="true">Alle</button>
          <button type="button" data-sign="-1" aria-pressed="false">Nur Ausgaben</button>
          <button type="button" data-sign="1" aria-pressed="false">Nur Einnahmen</button>
        </div>
      </div>
      <p class="small muted">Tipp: Ändere bei einer Buchung die Kategorie und wähle „Für alle übernehmen“ – dann legt Kassensturz die Regel für den Händler selbst an.</p>
      <div class="sheet-actions"><button type="button" class="btn" data-close>Abbrechen</button><button class="btn primary">Regel speichern</button></div>
    </form>`, { onClose: () => clearTimeout(previewTimer) });
  const form = $("[data-rule-form]", s.element);
  const preview = $("[data-preview]", s.element);

  form.pattern.addEventListener("input", () => {
    clearTimeout(previewTimer);
    const term = form.pattern.value.trim();
    if (term.length < 2) {
      preview.textContent = "";
      return;
    }
    previewTimer = setTimeout(async () => {
      try {
        const result = await api.get(`/api/transactions${qs({ q: term, limit: 1 })}`);
        if (form.pattern.value.trim() !== term) return;
        preview.textContent = result.total ? `Passt bisher auf etwa ${plural(result.total, "Buchung", "Buchungen")}.` : "Bisher passt keine Buchung – die Regel greift dann bei künftigen.";
      } catch {
        preview.textContent = "";
      }
    }, 300);
  });

  on(s.element, "click", "[data-sign]", (_e, button) => {
    sign = Number(button.dataset.sign);
    s.element.querySelectorAll("[data-sign]").forEach((b) => {
      b.classList.toggle("active", b === button);
      b.setAttribute("aria-pressed", String(b === button));
    });
  });

  on(s.element, "click", "[data-pick-cat]", async (_e, button) => {
    const picked = await pickCategory({ current: categoryId, title: "Kategorie für die Regel" });
    if (!picked) return;
    categoryId = picked;
    const target = info.get(picked);
    mount(button, html`${avatar(target?.group.key, target?.group.icon, true)}<span class="label"><b>${target?.name || "Kategorie"}</b>${target && target.group.name !== target.name ? html` <span class="faint">· ${target.group.name}</span>` : ""}</span>${icon("right")}`);
    button.classList.add("chosen");
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const pattern = form.pattern.value.trim();
    if (!pattern) return toast("Bitte einen Suchtext eingeben.", { error: true });
    if (!categoryId) return toast("Bitte eine Kategorie wählen.", { error: true });
    await busy(event.submitter, async () => {
      try {
        await api.post("/api/rules", { pattern, category_id: categoryId, amount_sign: sign });
        toast("Regel gespeichert. Buchungen wurden neu eingeordnet.");
        s.close();
        onSaved();
      } catch (error) {
        showError(error);
      }
    });
  });
}

async function renderKategorien(view, route, app) {
  loading(view, "Kategorien & Regeln");
  const [groups, rules] = await Promise.all([loadCategories(true), api.get("/api/rules")]);
  const info = new Map();
  for (const g of groups) {
    info.set(g.id, { name: g.name, group: g });
    for (const c of g.children) info.set(c.id, { name: c.name, group: g, category: c });
  }
  let tab = route.query.tab === "regeln" ? "regeln" : "kategorien";
  const customCount = groups.reduce((n, g) => n + g.children.filter((c) => !c.builtin).length, 0);

  const root = page(view, html`
    ${pageHead("Kategorien & Regeln", `${plural(groups.length, "Hauptkategorie", "Hauptkategorien")}${customCount ? ` · ${customCount} eigene` : ""} · ${plural(rules.length, "Regel", "Regeln")}`,
      html`<button class="btn primary" data-action="add-rule">${icon("plus")} Regel</button>`)}
    <div class="segmented mehr-tabs" role="tablist" aria-label="Ansicht">
      <button type="button" role="tab" data-tab="kategorien">Kategorien</button>
      <button type="button" role="tab" data-tab="regeln">Regeln${rules.length ? html` <span class="tab-count">${rules.length}</span>` : ""}</button>
    </div>
    <div data-tab-body></div>`);
  const body = $("[data-tab-body]", root);

  const paint = () => {
    root.querySelectorAll("[data-tab]").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tab);
      b.setAttribute("aria-selected", String(b.dataset.tab === tab));
    });
    mount(body, tab === "regeln" ? rulesView(rules, info) : categoriesView(groups));
  };
  paint();

  on(root, "click", "[data-tab]", (_e, button) => {
    tab = button.dataset.tab;
    app.setQuery({ tab: tab === "regeln" ? "regeln" : "" });
    paint();
  });
  on(root, "click", "[data-add-cat]", (_e, button) => {
    const group = groups.find((g) => g.id === Number(button.dataset.addCat));
    if (group) addSubcategory(group, app);
  });
  on(root, "click", "[data-edit-cat]", (_e, button) => {
    const entry = info.get(Number(button.dataset.editCat));
    if (entry?.category) editCategory(entry.category, entry.group, app);
  });
  on(root, "click", "[data-action=add-rule]", () => addRule(info, () => {
    app.setQuery({ tab: "regeln" });
    app.refresh();
  }));
  on(root, "click", "[data-del-rule]", async (_e, button) => {
    const rule = rules.find((r) => r.id === Number(button.dataset.delRule));
    if (!rule) return;
    const what = rule.field === "merchant" ? `Buchungen von ${rule.merchant || rule.pattern}` : rule.field === "iban" ? `Buchungen mit der IBAN ${rule.pattern}` : `Buchungen mit „${rule.pattern}“`;
    const ok = await confirmDialog("Regel löschen?", `${what} landen dann nicht mehr automatisch in „${rule.category}“. Kassensturz ordnet sie neu ein.`, { confirm: "Löschen", danger: true });
    if (!ok) return;
    try {
      await api.del(`/api/rules/${rule.id}`);
      toast("Regel gelöscht.");
      app.refresh();
    } catch (error) {
      showError(error);
    }
  });
  return null;
}

// ---------------------------------------------------------------------------- Import & Export

function importResult(file, result, accountName) {
  const warnings = result.warnings || [];
  const tone = warnings.length ? "warn" : result.inserted ? "good" : "info";
  const headline = result.inserted
    ? `${plural(result.inserted, "neue Buchung", "neue Buchungen")} übernommen`
    : "Keine neuen Buchungen – alles war schon da";
  return html`<div class="callout ${tone} import-result">${icon(warnings.length ? "alert" : "check")}
    <div class="body">
      <div class="title">${headline}</div>
      <div class="text">
        <span class="file-name">${file.name}</span><br>
        Erkannt: ${result.format} · Konto: <b>${accountName}</b>${result.skipped ? html`<br>${plural(result.skipped, "Buchung", "Buchungen")} übersprungen (schon vorhanden)` : ""}
      </div>
      ${warnings.length ? html`<ul class="warnings small">${warnings.map((w) => html`<li>${w}</li>`)}</ul>` : ""}
      <a class="btn small mt-1" href="#/buchungen?account=${result.account_id}">Buchungen ansehen ${icon("right")}</a>
    </div></div>`;
}

function importFailure(file, error) {
  return html`<div class="callout alert import-result">${icon("alert")}<div class="body">
    <div class="title">Nicht importiert</div>
    <div class="text"><span class="file-name">${file.name}</span><br>${error?.message || "Die Datei konnte nicht gelesen werden."}</div>
  </div></div>`;
}

function accountSelectOptions(list, selected = "") {
  return html`<option value="">Automatisch erkennen</option>${list.filter((a) => !a.hidden).map((a) => html`<option value="${a.id}" ${String(selected) === String(a.id) ? "selected" : ""}>${a.name}</option>`)}`;
}

async function renderImport(view, _route, app) {
  loading(view, "Import & Export");
  let list = await loadAccounts(true);

  const root = page(view, html`
    ${pageHead("Import & Export", "Umsätze aus dem Online-Banking übernehmen und deine Daten sichern")}
    <div class="import-grid">
      <section class="card import-card">
        <div class="card-head"><h2>${icon("upload")} CSV importieren</h2></div>
        ${field("Zielkonto", html`<select class="input" id="import-account" data-import-account>${accountSelectOptions(list)}</select>`,
          { id: "import-account", help: "Kassensturz erkennt das Konto an IBAN oder Kartennummer in der Datei. Passt keins, entsteht ein neues." })}
        <label class="dropzone" data-dropzone>
          <input type="file" class="sr-only" accept=".csv,.txt,text/csv,text/plain" multiple data-file>
          <span class="drop-icon">${icon("upload")}</span>
          <span class="drop-title">CSV-Datei auswählen</span>
          <span class="small muted drop-hint">oder hierher ziehen · .csv oder .txt, auch mehrere</span>
        </label>
        <div class="stack import-results" data-results></div>
        <p class="small muted mt-2 import-note">${icon("check")}<span>Doppelte Buchungen erkennt Kassensturz und überspringt sie. Überlappende Zeiträume sind also kein Problem.</span></p>
      </section>

      <section class="card steps-card">
        <div class="card-head"><h2>So bekommst du die CSV-Datei</h2></div>
        <h3 class="bank-title"><span class="bank-mark">DKB</span> Girokonto, Gemeinschaftskonto, Kreditkarte</h3>
        <ol class="steps">
          <li>Auf <b>banking.dkb.de</b> anmelden.</li>
          <li>Das Konto öffnen und zu <b>Umsätze</b> wechseln.</li>
          <li><b>Zeitraum wählen</b>, z. B. die letzten 12 Monate.</li>
          <li><b>Download</b> bzw. <b>Exportieren</b> antippen und <b>CSV</b> wählen.</li>
          <li>Für die Kreditkarte genauso – direkt bei der Karte unter Umsätze.</li>
        </ol>
        <h3 class="bank-title"><span class="bank-mark tr">TR</span> Trade Republic</h3>
        <ol class="steps">
          <li>In der App auf <b>Profil</b> tippen.</li>
          <li><b>Kontoauszüge</b> bzw. <b>Transaktionsexport</b> öffnen und <b>CSV</b> wählen.</li>
          <li>Die Datei sichern (z. B. in „Dateien“) und hier hochladen.</li>
        </ol>
        <h3 class="bank-title"><span class="bank-mark other">${icon("bank")}</span> Andere Banken</h3>
        <p class="small muted">Jede CSV-Datei mit Datum und Betrag funktioniert, z. B. von ING, Sparkasse, N26 oder comdirect. Die Spalten erkennt Kassensturz selbst – im Online-Banking meist unter Umsätze → Export.</p>
      </section>

      <section class="card export-card">
        <div class="card-head"><h2>${icon("download")} Exportieren</h2></div>
        <div class="list export-list">
          <a class="item" href="/api/export/transactions.csv" download>
            <span class="mehr-ico">${icon("file")}</span>
            <span class="body"><span class="title">Alle Buchungen als CSV (Excel)</span><span class="meta wrap">Mit Kategorien, Notizen und Tags. Öffnet sich direkt in Excel oder Numbers.</span></span>
            ${icon("download")}
          </a>
          <a class="item" href="/api/export/backup" download>
            <span class="mehr-ico">${icon("shield")}</span>
            <span class="body"><span class="title">Komplette Sicherung</span><span class="meta wrap">Die ganze Datenbank als eine Datei. Bank-Zugangsdaten bleiben darin verschlüsselt.</span></span>
            ${icon("download")}
          </a>
        </div>
        <p class="tiny faint mt-2">Wiederherstellen: Kassensturz beenden und die Sicherung als <code>kassensturz.sqlite</code> in den Datenordner legen (siehe <a href="#/mehr/einstellungen">Einstellungen</a>).</p>
      </section>
    </div>`);

  const zone = $("[data-dropzone]", root);
  const input = $("[data-file]", root);
  const select = $("[data-import-account]", root);
  const results = $("[data-results]", root);
  let running = false;

  async function upload(files) {
    files = [...files].filter(Boolean);
    if (!files.length || running) return;
    running = true;
    zone.classList.add("busy");
    const title = $(".drop-title", zone);
    const before = title.textContent;
    let imported = false;
    try {
      for (const [index, file] of files.entries()) {
        mount(title, html`<span class="spinner"></span> Wird importiert${files.length > 1 ? ` (${index + 1} von ${files.length})` : ""} …`);
        const accountId = select.value;
        const slot = document.createElement("div");
        results.prepend(slot);
        try {
          const form = new FormData();
          form.append("file", file);
          if (accountId) form.append("account_id", accountId);
          const result = await api.upload("/api/import/csv", form);
          imported = true;
          invalidateCaches();
          list = await loadAccounts(true).catch(() => list);
          const account = list.find((a) => a.id === result.account_id);
          mount(slot, importResult(file, result, account?.name || "Neues Konto"));
        } catch (error) {
          mount(slot, importFailure(file, error));
        }
      }
    } finally {
      running = false;
      zone.classList.remove("busy", "drag");
      title.textContent = before;
      input.value = "";
    }
    if (imported) {
      const keep = select.value;
      mount(select, accountSelectOptions(list, keep));
      toast("Import fertig.");
    }
  }

  input.addEventListener("change", () => upload(input.files));
  const stop = (event) => {
    event.preventDefault();
    event.stopPropagation();
  };
  zone.addEventListener("dragenter", (event) => {
    stop(event);
    zone.classList.add("drag");
  });
  zone.addEventListener("dragover", (event) => {
    stop(event);
    if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
    zone.classList.add("drag");
  });
  zone.addEventListener("dragleave", (event) => {
    if (!zone.contains(event.relatedTarget)) zone.classList.remove("drag");
  });
  zone.addEventListener("drop", (event) => {
    stop(event);
    zone.classList.remove("drag");
    upload(event.dataTransfer?.files || []);
  });
  // A file dropped next to the zone must not replace the app with the file's contents.
  const guard = (event) => {
    if (event.dataTransfer?.types?.includes("Files")) event.preventDefault();
  };
  window.addEventListener("dragover", guard);
  window.addEventListener("drop", guard);
  return () => {
    window.removeEventListener("dragover", guard);
    window.removeEventListener("drop", guard);
  };
}

// ---------------------------------------------------------------------------- Einstellungen

function periodHelp(mode, day) {
  if (mode === "calendar") return "Vom 1. bis zum Letzten des Monats.";
  if (mode === "day") {
    return day <= 1 ? "Vom 1. bis zum Monatsende." : `Vom ${day}. eines Monats bis zum ${day - 1}. des nächsten – praktisch, wenn dein Geld immer am selben Tag kommt.`;
  }
  return "Von einem Gehaltseingang bis zum nächsten. Den Tag erkennt Kassensturz an deinen Buchungen.";
}

async function renderEinstellungen(view, _route, app) {
  loading(view, "Einstellungen");
  const [settings, accountList] = await Promise.all([api.get("/api/settings"), loadAccounts(true)]);
  const demo = accountList.some((a) => a.demo);
  const realAccounts = accountList.some((a) => !a.demo);
  const rawMode = String(settings.period_mode || "salary");
  let mode = rawMode.startsWith("day:") ? "day" : rawMode === "calendar" ? "calendar" : "salary";
  let day = rawMode.startsWith("day:") ? Number(rawMode.slice(4)) || 1 : 1;

  const root = page(view, html`
    ${pageHead("Einstellungen", "Änderungen werden sofort gespeichert")}
    <div class="settings-grid">
      <div class="stack">
        <section class="card">
          <div class="card-head"><h2>${icon("calendar")} Frei verfügbar</h2></div>
          <div class="field"><span>Zeitraum für „frei verfügbar“</span>
            <div class="segmented full" role="group" aria-label="Zeitraum">
              <button type="button" data-period="salary">Gehaltsmonat</button>
              <button type="button" data-period="calendar">Kalendermonat</button>
              <button type="button" data-period="day">Ab Tag …</button>
            </div>
            <div class="day-row ${mode === "day" ? "" : "hidden"}" data-day-row>
              <label for="set-day">Ab dem</label>
              <input class="input day-input" id="set-day" type="number" inputmode="numeric" min="1" max="28" value="${day}" data-day>
              <span>. des Monats</span>
            </div>
            <small class="help" data-period-help>${periodHelp(mode, day)}</small>
          </div>
          ${field("Puffer", html`<div class="input-suffix"><input class="input" id="set-buffer" inputmode="decimal" placeholder="0,00" value="${settings.buffer_cents ? centsToInput(settings.buffer_cents) : ""}" data-setting="buffer_cents" data-kind="euro"><span>€</span></div>`,
            { id: "set-buffer", help: "Diesen Betrag rechnet Kassensturz nie als frei verfügbar – deine Reserve für Unvorhergesehenes." })}
        </section>

        <section class="card">
          <div class="card-head"><h2>${icon("users")} Namen</h2></div>
          ${field("Dein Name", html`<input class="input" id="set-owner" autocomplete="name" maxlength="80" placeholder="z. B. Max Mustermann" value="${settings.owner_name || ""}" data-setting="owner_name">`,
            { id: "set-owner", help: "Damit erkennt Kassensturz Überweisungen an dich selbst und setzt ihn in Kündigungsschreiben ein." })}
          ${field("Name deiner Partnerin / deines Partners", html`<input class="input" id="set-partner" maxlength="80" placeholder="z. B. Lena Schneider" value="${settings.partner_name || ""}" data-setting="partner_name">`,
            { id: "set-partner", help: "Einzahlungen dieser Person zählen als Einnahme „Beitrag Partner/in“ – etwa ihr Anteil aufs Gemeinschaftskonto. Mehrere Namen mit Komma trennen." })}
        </section>

        <section class="card">
          <div class="card-head"><h2>${icon("shield")} Notgroschen & Abruf</h2></div>
          ${field("Notgroschen-Ziel", html`<div class="input-suffix short"><input class="input" id="set-emergency" type="number" inputmode="numeric" min="1" max="24" step="1" value="${settings.emergency_months ?? 3}" data-setting="emergency_months" data-kind="months"><span>Monate</span></div>`,
            { id: "set-emergency", help: "So viele Monatsausgaben sollen als Rücklage auf Giro- und Sparkonten liegen. Üblich sind 3 bis 6." })}
          ${field("Automatisch abrufen alle", html`<div class="input-suffix short"><input class="input" id="set-sync" type="number" inputmode="decimal" min="1" max="168" step="1" placeholder="Standard" value="${settings.sync_hours ?? ""}" data-setting="sync_hours" data-kind="hours"><span>Stunden</span></div>`,
            { id: "set-sync", help: "Leer lassen für den Standard der jeweiligen Verbindung. Gilt nur für Verbindungen, die ohne Freigabe in der Bank-App abrufen können." })}
        </section>

        <section class="card push-card">
          <div class="card-head"><h2>${icon("bell")} Mitteilungen</h2><span data-push-badge></span></div>
          <div data-push-body>${skeleton(1)}</div>
        </section>
      </div>

      <div class="stack">
        <section class="card">
          <div class="card-head"><h2>${icon("lock")} Sicherheit</h2></div>
          <label class="check"><input type="checkbox" ${settings.auto_unlock ? "checked" : ""} data-auto-unlock><span><b>Automatisch entsperren</b><br>
            <span class="small muted">Nach einem Neustart ruft Kassensturz sofort wieder automatisch ab, ohne dass du dich erst anmelden musst.</span></span></label>
          <div class="callout tradeoff">${icon("info")}<div class="text"><b>Die Abwägung:</b> Dafür liegt der Schlüssel zu deinen Bank-Zugangsdaten als Datei im Datenordner. Wer an diesen Ordner kommt, kann die Zugangsdaten auch ohne dein Passwort entschlüsseln.
            Ausgeschaltet bleibt alles gesperrt, bis du dich nach einem Neustart einmal anmeldest. Zum Einschalten fragt Kassensturz einmal nach deinem Passwort.</div></div>

          <form data-password class="pw-form" novalidate>
            <div class="sheet-sub">Passwort ändern</div>
            ${field("Aktuelles Passwort", html`<input class="input" id="pw-old" type="password" name="old" autocomplete="current-password" required>`, { id: "pw-old" })}
            ${field("Neues Passwort", html`<input class="input" id="pw-new" type="password" name="new" autocomplete="new-password" minlength="8" required>`, { id: "pw-new", help: "Mindestens 8 Zeichen." })}
            ${field("Neues Passwort wiederholen", html`<input class="input" id="pw-repeat" type="password" name="repeat" autocomplete="new-password" required>`, { id: "pw-repeat" })}
            <p class="small neg hidden" data-pw-error role="alert"></p>
            <div class="row wrap pw-actions"><button class="btn">${icon("lock")} Passwort ändern</button><span class="tiny faint">Danach sind alle anderen Geräte abgemeldet, dieses bleibt angemeldet.</span></div>
          </form>
        </section>

        <section class="card">
          <div class="card-head"><h2>${icon("sparkle")} Beispieldaten</h2>${demo ? html`<span class="badge accent">geladen</span>` : ""}</div>
          <p class="small muted">Ein ausgedachter Haushalt mit DKB-Konten, Gemeinschaftskonto, Kreditkarte und Trade Republic – zum Ausprobieren, bevor echte Daten drin sind.</p>
          ${realAccounts && !demo ? html`<p class="small faint">Geht nur, solange keine echten Konten verbunden sind.</p>` : ""}
          <div class="row wrap">
            <button class="btn" data-action="demo-load">${icon("sparkle")} ${demo ? "Beispieldaten neu laden" : "Beispieldaten laden"}</button>
            ${demo ? html`<button class="btn danger" data-action="demo-remove">${icon("trash")} Beispieldaten entfernen</button>` : ""}
          </div>
        </section>

        <section class="card">
          <div class="card-head"><h2>${icon("file")} Daten</h2></div>
          <div class="field"><span>Deine Daten liegen in</span>
            <div class="copybox"><code>${settings.data_dir}</code><button type="button" class="btn ghost icon small" data-copy aria-label="Pfad kopieren" title="Kopieren">${icon("copy")}</button></div>
            <small class="help">Datenbank und Schlüssel bleiben auf diesem Rechner. Eine Sicherung bekommst du unter <a href="#/mehr/import">Import & Export</a>.</small>
          </div>
          <div class="setting-action">
            <div><b>Alles neu auswerten</b><div class="small muted">Kategorien, Umbuchungen, Verträge und Hinweise neu aus allen Buchungen berechnen – hilfreich, wenn etwas falsch zugeordnet wirkt.</div></div>
            <button class="btn" data-action="refresh">${icon("refresh")} Neu auswerten</button>
          </div>
          <div class="setting-action">
            <div><b>Abmelden</b><div class="small muted">Meldet dich auf diesem Gerät ab.</div></div>
            <button class="btn" data-action="logout">${icon("logout")} Abmelden</button>
          </div>
          <div class="setting-action">
            <div><b>Auf allen Geräten abmelden</b><div class="small muted">Etwa wenn ein Handy weg ist: Alle Geräte, auch dieses, müssen sich danach neu anmelden.</div></div>
            <button class="btn danger" data-action="logout-everywhere">${icon("logout")} Überall abmelden</button>
          </div>
        </section>
      </div>
    </div>`);

  const saved = { ...settings };
  async function save(patch, message = "Gespeichert.") {
    try {
      await api.patch("/api/settings", patch);
      Object.assign(saved, patch);
      invalidateCaches();
      toast(message);
      return true;
    } catch (error) {
      showError(error);
      return false;
    }
  }

  const paintPeriod = () => {
    root.querySelectorAll("[data-period]").forEach((b) => {
      b.classList.toggle("active", b.dataset.period === mode);
      b.setAttribute("aria-pressed", String(b.dataset.period === mode));
    });
    $("[data-day-row]", root).classList.toggle("hidden", mode !== "day");
    $("[data-period-help]", root).textContent = periodHelp(mode, day);
  };
  paintPeriod();
  const periodValue = () => (mode === "day" ? `day:${day}` : mode);

  on(root, "click", "[data-period]", async (_e, button) => {
    if (button.dataset.period === mode) return;
    const previous = mode;
    mode = button.dataset.period;
    paintPeriod();
    if (!(await save({ period_mode: periodValue() }, "Zeitraum gespeichert."))) {
      mode = previous;
      paintPeriod();
    }
    if (mode === "day") $("[data-day]", root).focus();
  });

  on(root, "change", "[data-day]", async (_e, input) => {
    const value = Number(input.value);
    if (!Number.isInteger(value) || value < 1 || value > 28) {
      toast("Bitte einen Tag von 1 bis 28 wählen.", { error: true });
      input.value = day;
      return;
    }
    if (value === day && saved.period_mode === periodValue()) return;
    day = value;
    paintPeriod();
    await save({ period_mode: periodValue() }, "Zeitraum gespeichert.");
  });

  on(root, "change", "[data-setting]", async (_e, input) => {
    const key = input.dataset.setting;
    const kind = input.dataset.kind || "text";
    let value;
    if (kind === "euro") {
      const cents = input.value.trim() ? parseEuro(input.value) : 0;
      if (cents === null || cents < 0) {
        toast("Bitte einen Betrag wie 200 oder 150,50 eingeben.", { error: true });
        input.value = saved[key] ? centsToInput(saved[key]) : "";
        return;
      }
      value = cents;
      input.value = cents ? centsToInput(cents) : "";
    } else if (kind === "months") {
      value = Number(input.value);
      if (!Number.isInteger(value) || value < 1 || value > 24) {
        toast("Bitte 1 bis 24 Monate eingeben.", { error: true });
        input.value = saved[key] ?? 3;
        return;
      }
    } else if (kind === "hours") {
      const text = input.value.trim().replace(",", ".");
      value = text ? Number(text) : null;
      if (value !== null && (!Number.isFinite(value) || value < 1 || value > 168)) {
        toast("Bitte 1 bis 168 Stunden eingeben oder leer lassen.", { error: true });
        input.value = saved[key] ?? "";
        return;
      }
    } else if (kind === "check") {
      value = input.checked;
    } else {
      value = input.value.trim();
      input.value = value;
    }
    if (value === saved[key]) return;
    const names = key === "owner_name" || key === "partner_name";
    const message = names ? "Gespeichert und Buchungen neu ausgewertet." : "Gespeichert.";
    input.disabled = true;
    const ok = await save({ [key]: value }, message);
    input.disabled = false;
    if (!ok && kind === "check") input.checked = !value;
  });

  on(root, "change", "[data-auto-unlock]", async (_e, input) => {
    if (input.checked) {
      input.checked = false; // only on once the password is confirmed
      input.checked = await enableAutoUnlock();
      return;
    }
    input.disabled = true;
    const ok = await save({ auto_unlock: false }, "Automatisches Entsperren ist aus.");
    input.disabled = false;
    if (!ok) input.checked = true;
  });

  paintPush(root);
  on(root, "change", "[data-push-toggle]", async (_e, input) => {
    const wanted = input.checked;
    input.disabled = true;
    try {
      if (wanted) {
        await enablePush();
        toast("Mitteilungen sind auf diesem Gerät an.");
      } else {
        await disablePush();
        toast("Mitteilungen sind auf diesem Gerät aus.");
      }
    } catch (error) {
      // Browser errors (permission, push service) come in English: say it in German.
      const fromBrowser = error instanceof DOMException || !error?.status && /registration|permission denied|push service|not supported|failed|abort/i.test(error?.message || "");
      showError(fromBrowser ? new Error("Der Browser hat Mitteilungen nicht zugelassen. Prüfe die Mitteilungs-Einstellungen für diese Seite.") : error);
    }
    paintPush(root);
  });
  on(root, "click", "[data-push-test]", (_e, button) =>
    busy(button, async () => {
      try {
        const result = await api.post("/api/push/test");
        toast(result?.sent > 1 ? `Testmitteilung an ${result.sent} Geräte gesendet.` : "Testmitteilung gesendet.");
      } catch (error) {
        showError(error);
      }
    }));

  // Enter in a text field saves it (fields are not inside a form).
  on(root, "keydown", "[data-setting], [data-day]", (event, input) => {
    if (event.key === "Enter" && input.type !== "checkbox") {
      event.preventDefault();
      input.blur();
    }
  });

  const pwForm = $("[data-password]", root);
  pwForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const error = $("[data-pw-error]", root);
    const data = formData(pwForm);
    const fail = (text) => {
      error.textContent = text;
      error.classList.remove("hidden");
    };
    error.classList.add("hidden");
    if (!data.old) return fail("Bitte dein aktuelles Passwort eingeben.");
    if (data.new.length < 8) return fail("Das neue Passwort braucht mindestens 8 Zeichen.");
    if (data.new !== data.repeat) return fail("Die neuen Passwörter stimmen nicht überein.");
    await busy(event.submitter, async () => {
      try {
        await api.post("/api/password", { old: data.old, new: data.new });
        pwForm.reset();
        toast("Passwort geändert. Andere Geräte wurden abgemeldet.");
      } catch (e) {
        fail(e.message || "Das hat nicht geklappt.");
      }
    });
  });

  on(root, "click", "[data-copy]", () => copyText(settings.data_dir));
  on(root, "click", "[data-action=refresh]", (_e, button) =>
    busy(button, async () => {
      try {
        await api.post("/api/refresh");
        invalidateCaches();
        toast("Fertig – alles neu ausgewertet.");
      } catch (error) {
        showError(error);
      }
    }));
  on(root, "click", "[data-action=demo-load]", (_e, button) =>
    busy(button, async () => {
      try {
        await api.post("/api/demo/load");
        toast("Beispieldaten geladen.");
        app.refresh();
      } catch (error) {
        showError(error);
      }
    }));
  on(root, "click", "[data-action=demo-remove]", async (_e, button) => {
    const ok = await confirmDialog("Beispieldaten entfernen?", "Alle Beispielkonten und -buchungen werden gelöscht. Echte Daten bleiben unberührt.", { confirm: "Entfernen", danger: true });
    if (!ok) return;
    await busy(button, async () => {
      try {
        await api.post("/api/demo/remove");
        toast("Beispieldaten entfernt.");
        app.refresh();
      } catch (error) {
        showError(error);
      }
    });
  });
  on(root, "click", "[data-action=logout]", (_e, button) => logout(button));
  on(root, "click", "[data-action=logout-everywhere]", async (_e, button) => {
    const ok = await confirmDialog("Auf allen Geräten abmelden?",
      "Alle Geräte, auch dieses, werden abgemeldet und müssen sich mit dem Passwort neu anmelden. Deine Daten und Bank-Zugänge bleiben erhalten.",
      { confirm: "Überall abmelden", danger: true });
    if (!ok) return;
    await busy(button, async () => {
      try {
        await api.post("/api/logout-everywhere");
        location.reload();
      } catch (error) {
        showError(error);
      }
    });
  });
  return null;
}

/** Ask for the app password, then switch automatic unlocking on. Resolves true when it is on. */
function enableAutoUnlock() {
  const s = sheet("Automatisch entsperren", html`
    <form data-unlock-form novalidate>
      <p class="muted small">Der Schlüssel zu deinen Bank-Zugangsdaten wird dann als Datei im Datenordner gespeichert.
        Wer Zugriff auf diesen Ordner hat, kann die Zugangsdaten ohne dein Passwort entschlüsseln. Bestätige das mit deinem Passwort.</p>
      ${field("Dein Kassensturz-Passwort", html`<input class="input" id="unlock-pw" type="password" name="password" autocomplete="current-password" required>`, { id: "unlock-pw" })}
      <p class="small neg hidden" data-unlock-error role="alert"></p>
      <div class="sheet-actions"><button type="button" class="btn" data-close>Abbrechen</button><button class="btn primary">${icon("lock")} Einschalten</button></div>
    </form>`);
  const form = $("[data-unlock-form]", s.element);
  const error = $("[data-unlock-error]", s.element);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.classList.add("hidden");
    const password = form.password.value;
    if (!password) {
      error.textContent = "Bitte dein Passwort eingeben.";
      error.classList.remove("hidden");
      return;
    }
    await busy(event.submitter, async () => {
      try {
        await api.patch("/api/settings", { auto_unlock: true, password });
        toast("Automatisches Entsperren ist an.");
        s.close(true);
      } catch (e) {
        error.textContent = e.message || "Das hat nicht geklappt.";
        error.classList.remove("hidden");
        form.password.value = "";
        form.password.focus();
      }
    });
  });
  return s.done.then((value) => value === true);
}

async function currentPushEndpoint() {
  try {
    const registration = await navigator.serviceWorker?.getRegistration();
    const subscription = registration && (await registration.pushManager?.getSubscription());
    return subscription?.endpoint || null;
  } catch {
    return null;
  }
}

const PUSH_TEXT = {
  on: "Dieses Gerät bekommt Mitteilungen bei wichtigen Hinweisen.",
  off: "Bekomme wichtige Hinweise als Mitteilung: Gehalt ist da, es wird knapp, ein Vertrag wird teurer, doppelte Abbuchung. Freitags dazu, was fürs Wochenende noch frei ist.",
};

const PUSH_BADGE = {
  on: html`<span class="badge good">${icon("check")} an</span>`,
  off: html`<span class="badge">aus</span>`,
  denied: html`<span class="badge warn">blockiert</span>`,
  "needs-install": html`<span class="badge">nicht verfügbar</span>`,
  unsupported: html`<span class="badge">nicht verfügbar</span>`,
};

/** Fill the "Mitteilungen" card: status of this device, switch, test and the registered devices. */
async function paintPush(root) {
  const [status, server, endpoint] = await Promise.all([
    pushStatus().catch(() => "unsupported"),
    api.get("/api/push").catch(() => null),
    currentPushEndpoint(),
  ]);
  const body = $("[data-push-body]", root);
  if (!body || !root.isConnected) return;
  const devices = server?.devices || [];
  const missing = server && !server.available;
  const canSwitch = (status === "on" || status === "off") && !missing;
  mount($("[data-push-badge]", root), PUSH_BADGE[status] || "");
  mount(body, html`
    <p class="small muted">${PUSH_TEXT[status] || PUSH_HELP[status] || ""}</p>
    ${status === "needs-install" ? html`<ol class="steps small"><li>Kassensturz über https öffnen, z. B. über Tailscale.</li>
      <li>In Safari: Teilen → „Zum Home-Bildschirm“.</li><li>Kassensturz vom Home-Bildschirm öffnen und hier einschalten.</li></ol>` : ""}
    ${missing ? html`<div class="callout warn small">${icon("alert")}<div class="text">Auf dem Server fehlt das Paket für Mitteilungen (pywebpush). Ohne es kann Kassensturz nichts senden.</div></div>` : ""}
    <label class="check push-switch ${canSwitch ? "" : "disabled"}"><input type="checkbox" data-push-toggle ${status === "on" ? "checked" : ""} ${canSwitch ? "" : "disabled"}>
      <span><b>Mitteilungen auf diesem Gerät</b><br><span class="small muted">Du kannst sie jederzeit wieder ausschalten.</span></span></label>
    <div class="sheet-sub">Angemeldete Geräte</div>
    ${devices.length ? html`<div class="list push-devices">${devices.map((d) => html`<div class="item">
        <span class="avatar sm">${icon(/iphone|android/i.test(d.label || "") ? "phone" : "bell")}</span>
        <span class="body"><span class="title">${d.label || "Gerät"}${endpoint && d.endpoint === endpoint ? html` <span class="badge accent">dieses Gerät</span>` : ""}</span>
          <span class="meta">angemeldet am ${d.created ? dateDE(d.created) : "–"}</span></span>
      </div>`)}</div>
      <button type="button" class="btn small mt-2" data-push-test>${icon("bell")} Testmitteilung senden</button>`
    : html`<p class="small faint">Noch kein Gerät angemeldet.</p>`}`);
}

const PAGES = {
  "": renderMenu,
  konten: renderKonten,
  kategorien: renderKategorien,
  import: renderImport,
  einstellungen: renderEinstellungen,
};
