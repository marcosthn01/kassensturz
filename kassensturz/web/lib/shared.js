// Pieces several pages use: booking rows and day groups, the booking sheet (design-spec §5.5.2),
// the category and account pickers, attention rows (§4.22) and the account menu.

import { api } from "./api.js";
import {
  $, actionSheet, avatar, CHEVRON, disclosure, esc, html, icon, iconTile, menu, mount, on, raw, searchField, sheet, showError, switchRow, tag, toast,
} from "./dom.js";
import { ACCOUNT_TYPES, agoShort, dateShortDE, dayHead, eur, eurShort, maskIban, MONTHS, timeHM, weekdayShort } from "./format.js";

let categoryCache = null;
let accountCache = null;

export async function categories(force = false) {
  if (!categoryCache || force) categoryCache = await api.get("/api/categories");
  return categoryCache;
}

export async function accounts(force = false) {
  if (!accountCache || force) accountCache = await api.get("/api/accounts");
  return accountCache;
}

export function invalidateCaches() {
  categoryCache = null;
  accountCache = null;
}

const isInt = (value) => typeof value === "number" && Number.isSafeInteger(value);

/**
 * The sum over all budgets (api-contract §3.6): GET /api/budgets → `total` exactly as the server gives
 * it – every booking once, because a sub-category budget inside a main-category budget (`nested_in`)
 * is not added again. Only when `total` is missing or malformed are the budgets that stand on their
 * own added up here, by the same rule. → {available, spent, left, count}
 */
export function budgetTotal(data) {
  const t = data && typeof data === "object" ? data.total : null;
  if (t && typeof t === "object" && isInt(t.available) && isInt(t.spent) && isInt(t.left) && isInt(t.count) && t.count >= 0) {
    return { available: t.available, spent: t.spent, left: t.left, count: t.count };
  }
  const own = (Array.isArray(data?.items) ? data.items : [])
    .filter((b) => b && isInt(b.available) && isInt(b.spent) && (b.nested_in === null || b.nested_in === undefined));
  const available = own.reduce((sum, b) => sum + b.available, 0);
  const spent = own.reduce((sum, b) => sum + b.spent, 0);
  const left = own.reduce((sum, b) => sum + (isInt(b.left) ? b.left : b.available - b.spent), 0);
  return { available, spent, left, count: own.length };
}

const SHARED_GLYPH = () => html`<span class="shared-glyph" role="img" aria-label="Gemeinschaftskonto">${icon("shared", { size: 14 })}</span>`;
const RECEIPT_GLYPH = () => html`<span class="meta tx-receipt" role="img" aria-label="Beleg vorhanden">${icon("receipt", { size: 13 })}</span>`;
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
const validId = (id) => (typeof id === "number" && Number.isSafeInteger(id) && id > 0) || (typeof id === "string" && /^\d{1,12}$/.test(id) && Number(id) > 0);

/**
 * One booking as a list row (§5.5): button with data-tx. Lead avatar, title (merchant, else
 * counterparty, else "Unbekannt") + shared glyph, meta with state prefix · category · account,
 * signed amount (income green with „+"; transfers and not-counted grey, without „+"), and a 13 px
 * receipt glyph („Beleg vorhanden") under the amount when receipts are linked (tx.emails > 0).
 * No chevron: it opens a sheet.
 */
export function txRow(tx, { showDate = false, showAccount = true } = {}) {
  const pending = Boolean(tx.status && tx.status !== "booked");
  const name = tx.merchant || tx.counterparty || "Unbekannt";
  const rest = [];
  if (showDate && tx.booking_date) rest.push(dateShortDE(tx.booking_date));
  let lead = "";
  if (tx.is_transfer) {
    lead = icon("arrows-left-right", { size: 13 });
    rest.push("Zwischen deinen Konten");
  } else {
    if (pending) lead = icon("clock", { size: 13 });
    if (tx.category) rest.push(tx.category);
  }
  if (showAccount && tx.account_name) rest.push(tx.account_name);
  const prefix = tx.is_transfer ? "" : pending ? "vorgemerkt · " : tx.excluded ? "nicht mitgezählt · " : "";
  const muted = Boolean(tx.is_transfer || tx.excluded);
  const tone = muted ? "muted" : tx.amount_cents > 0 ? "pos" : "";
  const receipts = typeof tx.emails === "number" ? tx.emails : Array.isArray(tx.emails) ? tx.emails.length : 0;
  return html`<button type="button" class="item tx-row" data-tx="${tx.id}">
    ${avatar(tx.group_key, tx.icon)}
    <span class="body">
      <span class="title">${tx.account_shared ? html`<span class="title-text">${name}</span>${SHARED_GLYPH()}` : name}</span>
      <span class="meta">${lead}<span>${prefix}${rest.join(" · ")}</span></span>
    </span>
    <span class="end"><span class="amount ${tone}">${eur(tx.amount_cents, { sign: !muted })}</span>${receipts > 0 ? RECEIPT_GLYPH() : ""}</span>
  </button>`;
}

/** Day groups (§5.5): a .group-head ("Heute, Di. 1. Dez." + day sum) and a .group of rows per day. */
export function txListByDay(items) {
  const days = new Map();
  for (const tx of items || []) {
    if (!days.has(tx.booking_date)) days.set(tx.booking_date, []);
    days.get(tx.booking_date).push(tx);
  }
  return html`${[...days.entries()].map(([day, txs]) => {
    const sum = txs.filter((t) => !t.is_transfer && !t.excluded).reduce((s, t) => s + t.amount_cents, 0);
    return html`<div class="group-head day-head"><span>${dayHead(day)}</span><span>${sum ? eur(sum, { sign: true }) : ""}</span></div>
      <div class="group list">${txs.map((tx) => txRow(tx))}</div>`;
  })}`;
}

// ---------------------------------------------------------------------------- pickers

/**
 * Category picker sheet (large). Resolves with a category id or undefined.
 * pickCategory({title, current, kind, groups, strict})
 *   kind: "expense" | "income" | null (all groups).
 *   strict (default: the value of groups): only groups of exactly that kind. Without it the neutral
 *     groups (Sparen & Umbuchungen) are listed too, as a booking may belong there.
 *   groups: true adds a selectable „Ganze Kategorie" row per group, so a main category can be picked
 *     (budgets); it implies strict unless strict: false is given.
 */
export async function pickCategory({ title = "Kategorie wählen", current = null, kind = null, groups: pickGroups = false, strict = pickGroups } = {}) {
  let groups;
  try {
    groups = await categories();
  } catch (error) {
    showError(error);
    return undefined;
  }
  const list = Array.isArray(groups) ? groups.filter((g) => g && typeof g === "object") : [];
  const visible = list.filter((g) => !kind || g.kind === kind || (!strict && g.kind === "neutral"));
  const same = (id) => current !== null && current !== undefined && String(id) === String(current);
  const pickRow = (id, name, searchName, g, cls = "") => html`<button type="button" class="item pick ${cls}" data-pick="${id}" data-name="${searchName.toLowerCase()}" ${same(id) ? raw('aria-current="true"') : ""}>
          ${avatar(g.key, g.icon, { size: 29 })}<span class="body"><span class="title">${name}</span></span>${same(id) ? icon("check", { size: 20, stroke: 2.4, cls: "check-glyph" }) : ""}</button>`;
  const s = sheet(title, html`
    <div class="pick-search">${searchField({ name: "category-search", placeholder: "Kategorie suchen", cancel: false })}</div>
    <div class="pick-list" data-groups>${visible.map((g) => html`
      <div data-pick-group>
        <div class="group-head">${g.name}</div>
        <div class="group">${pickGroups && validId(g.id) ? pickRow(g.id, "Ganze Kategorie", `${g.name} ganze kategorie`, g, "pick-whole") : ""}${(g.children || []).map((c) => pickRow(c.id, c.name, `${c.name} ${g.name}`, g))}</div>
      </div>`)}
      <p class="pick-none" hidden>Keine passende Kategorie.</p>
    </div>`, { detent: "large" });
  const input = $(".pick-search input", s.element);
  input.addEventListener("input", () => {
    const term = input.value.trim().toLowerCase();
    let any = false;
    s.element.querySelectorAll("[data-pick-group]").forEach((block) => {
      let shown = 0;
      block.querySelectorAll("[data-pick]").forEach((b) => {
        const match = !term || b.dataset.name.includes(term);
        b.hidden = !match;
        if (match) shown += 1;
      });
      block.hidden = shown === 0;
      any = any || shown > 0;
    });
    s.element.querySelector(".pick-none").hidden = any;
  });
  on(s.element, "click", "[data-pick]", (_e, target) => s.close(Number(target.dataset.pick)));
  setTimeout(() => s.element.querySelector("[aria-current]")?.scrollIntoView({ block: "center" }), 120);
  return s.done;
}

const ACCOUNT_ICONS = { giro: "bank", credit: "card", savings: "piggy", depot: "trend", cash: "banknote", other: "wallet" };

/** Account picker sheet: pickAccount({title, current, filter(account)}) → Promise<id | undefined>. */
export async function pickAccount({ title = "Konto wählen", current = null, filter = null } = {}) {
  let list;
  try {
    list = (await accounts()).filter((a) => !a.hidden && (!filter || filter(a)));
  } catch (error) {
    showError(error);
    return undefined;
  }
  const s = sheet(title, list.length
    ? html`<div class="group pick-list">${list.map((a) => html`<button type="button" class="item setting pick" data-pick="${a.id}" ${String(a.id) === String(current) ? raw('aria-current="true"') : ""}>
        ${iconTile(ACCOUNT_ICONS[a.type] || "wallet", { tint: false })}<span class="body"><span class="title">${a.name}</span><span class="meta">${ACCOUNT_TYPES[a.type] || "Konto"}${a.shared ? " · Gemeinsam" : ""}</span></span>
        ${String(a.id) === String(current) ? icon("check", { size: 20, stroke: 2.4, cls: "check-glyph" }) : ""}</button>`)}</div>`
    : html`<p class="sheet-sub">Noch kein Konto vorhanden.</p>`, { detent: "auto" });
  on(s.element, "click", "[data-pick]", (_e, target) => s.close(Number(target.dataset.pick)));
  return s.done;
}

/**
 * Account filter menu (§4.29): „Alle Konten", „Nur Gemeinschaftskonto", „Nur private Konten" and
 * each visible account. Resolves with "" | "shared" | "private" | "<id>" | undefined (dismissed).
 */
export async function accountMenu(anchorEl, current = "") {
  let list = [];
  try {
    list = (await accounts()).filter((a) => !a.hidden);
  } catch (error) {
    showError(error);
    return undefined;
  }
  const value = current === null || current === undefined ? "" : String(current);
  const items = [{ value: "", label: "Alle Konten", checked: value === "" }];
  if (list.some((a) => a.shared)) {
    items.push({ value: "shared", label: "Nur Gemeinschaftskonto", checked: value === "shared" });
    items.push({ value: "private", label: "Nur private Konten", checked: value === "private" });
  }
  list.forEach((a, i) => items.push({ value: String(a.id), label: a.name, checked: value === String(a.id), separatorBefore: i === 0 }));
  return menu(anchorEl, items, { label: "Konten" });
}

/** Attention kinds (api-contract §5.5 `status_kind`) and their row titles. Nothing here asks for a login. */
export const ATTENTION_TITLES = Object.freeze({ auth_needed: "Freigabe nötig", error: "Abruf fehlgeschlagen", setup: "Einrichtung fehlt" });

/** true for a connection that needs the owner: status_kind auth_needed, error or setup, with a valid id. */
export function needsAttention(connection) {
  return Boolean(connection && typeof connection === "object" && validId(connection.id)
    && Object.prototype.hasOwnProperty.call(ATTENTION_TITLES, connection.status_kind));
}

const SYNC_STAMP = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:?\d{2})?$/;
const dayStart = (date) => new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();

/**
 * How old the bookings of a connection are, from its last successful fetch (`last_sync_at`, UTC):
 * „Umsätze seit 3 Tagen nicht aktualisiert." (design-spec §4.22), „… seit gestern …", from 30 days
 * on „… seit dem 3. Okt. …", and on the same day „Zuletzt aktualisiert: heute, 9:12." Calendar days in
 * local time. "" for no, a malformed or a future time (then the caller shows the server's own text).
 */
export function staleText(lastSyncAt, now = new Date()) {
  const text = typeof lastSyncAt === "string" ? lastSyncAt.trim() : "";
  if (!SYNC_STAMP.test(text)) return "";
  const iso = text.replace(" ", "T");
  const when = new Date(/(?:Z|[+-]\d{2}:?\d{2})$/.test(iso) ? iso : `${iso}Z`);
  if (Number.isNaN(when.getTime()) || when.getTime() > now.getTime() + 5 * 60000) return "";
  const days = Math.round((dayStart(now) - dayStart(when)) / 86400000);
  if (days <= 0) return `Zuletzt aktualisiert: heute, ${timeHM(when.toISOString())}.`;
  if (days === 1) return "Umsätze seit gestern nicht aktualisiert.";
  if (days < 30) return `Umsätze seit ${days} Tagen nicht aktualisiert.`;
  const p = (n) => String(n).padStart(2, "0");
  return `Umsätze seit dem ${dateShortDE(`${when.getFullYear()}-${p(when.getMonth() + 1)}-${p(when.getDate())}`)} nicht aktualisiert.`;
}

/**
 * Meta line of an attention row (§4.22): how old the bookings are (`last_sync_at`), else the
 * server's fixed German text (`error` / `error_text`, e.g. „Am Mac einrichten: kassensturz bank").
 */
export function attentionMeta(connection, now = new Date()) {
  const c = connection && typeof connection === "object" ? connection : {};
  return staleText(c.last_sync_at, now) || [c.error, c.error_text].find((v) => typeof v === "string" && v.trim())?.trim() || "";
}

/**
 * Attention rows (§4.22): one row per connection whose `status_kind` is auth_needed, error or setup
 * (GET /api/overview `attention` or GET /api/connections items). Title „{name}: Freigabe nötig |
 * Abruf fehlgeschlagen | Einrichtung fehlt" (the name as text), meta = attentionMeta() („Umsätze seit
 * 3 Tagen nicht aktualisiert.", else the server's fixed German text), button „Ansehen" →
 * #/konten/verbindungen?login={id}. "" when none.
 */
export function attentionRows(attention) {
  const list = (Array.isArray(attention) ? attention : []).filter(needsAttention);
  if (!list.length) return "";
  return html`<div class="group attention" role="region" aria-label="Bankverbindungen mit Problemen">${list.map((c) => {
    const name = [c.name, c.bank].find((v) => typeof v === "string" && v.trim()) || "Bankverbindung";
    const meta = attentionMeta(c);
    return html`<div class="item">
      ${iconTile("triangle", { tone: "warning" })}
      <span class="body"><span class="title">${name}: ${ATTENTION_TITLES[c.status_kind]}</span>${meta ? html`<span class="meta">${meta}</span>` : ""}</span>
      <a class="btn small" href="#/konten/verbindungen?login=${Number(c.id)}">Ansehen</a>
    </div>`;
  })}</div>`;
}

// ---------------------------------------------------------------------------- booking sheet

const RECEIPT_KINDS = { receipt: "Beleg", invoice: "Rechnung", paypal: "PayPal-Beleg" };

/**
 * „Belege aus dem Postfach" (§5.5.2 item 4; api-contract §3.4 `emails`): one row per linked receipt.
 * The subject is third-party text: only under the label „Betreff (Text des Absenders)", never in an
 * app sentence; meta „{sender_domain} · {date}". Everything as escaped text.
 */
function receiptGroup(emails) {
  const list = (Array.isArray(emails) ? emails : []).filter((e) => e && typeof e === "object");
  if (!list.length) return "";
  return html`<div class="tx-receipts">
    <h3 class="group-head">Belege aus dem Postfach</h3>
    <div class="group">${list.map((e) => {
      const subject = typeof e.subject_text === "string" ? e.subject_text.trim() : "";
      const domain = typeof e.sender_domain === "string" ? e.sender_domain.trim() : "";
      const date = typeof e.date === "string" && ISO_DATE.test(e.date) ? dateShortDE(e.date) : "";
      const meta = [domain, date].filter(Boolean).join(" · ");
      const kind = Object.prototype.hasOwnProperty.call(RECEIPT_KINDS, e.kind) ? RECEIPT_KINDS[e.kind] : "Beleg";
      return html`<div class="item receipt-row">
        ${iconTile("receipt")}
        <span class="body">
          ${subject
            ? html`<span class="receipt-label">Betreff (Text des Absenders)</span><span class="title receipt-subject">${subject}</span>`
            : html`<span class="title">${kind} ohne Betreff</span>`}
          ${meta ? html`<span class="meta">${meta}</span>` : ""}
        </span>
      </div>`;
    })}</div>
  </div>`;
}

const splitTags = (text) => String(text || "").split(",").map((t) => t.trim()).filter(Boolean);
let tagSuggestions = null;

async function loadTagSuggestions() {
  if (tagSuggestions) return tagSuggestions;
  try {
    const data = await api.get("/api/tags");
    const items = Array.isArray(data) ? data : data?.items || [];
    tagSuggestions = items.map((t) => (typeof t === "string" ? t : t.tag || t.name)).filter(Boolean);
  } catch {
    tagSuggestions = [];
  }
  return tagSuggestions;
}

/**
 * Booking sheet (§5.5.2): medium detent, title „Buchung", trail „Fertig". Category and switches
 * save at once, note and tags on blur and on „Fertig". onChange() runs after every save.
 */
export async function openTransaction(id, { onChange } = {}) {
  let tx;
  try {
    tx = await api.get(`/api/transactions/${id}`);
  } catch (error) {
    return showError(error);
  }
  const ui = { learn: null, purposeOpen: false, addingTag: false };
  let savedNote = tx.note || "";
  const changed = () => {
    invalidateCaches();
    onChange?.();
  };
  const name = () => tx.merchant || tx.counterparty || "Unbekannt";

  const s = sheet("Buchung", html`<div class="tx-sheet" data-tx-body></div>`, {
    detent: "medium",
    trail: {
      label: "Fertig",
      strong: true,
      action: async (sheetApi) => {
        await saveNote();
        sheetApi.close();
      },
    },
  });
  const root = s.body.querySelector("[data-tx-body]");

  const reload = async () => {
    tx = await api.get(`/api/transactions/${id}`);
  };

  const view = () => {
    const pending = Boolean(tx.status && tx.status !== "booked");
    const income = tx.amount_cents > 0 && !tx.is_transfer;
    const states = [
      pending ? tag("neutral", "vorgemerkt", "clock") : "",
      tx.account_shared ? tag("shared", "Gemeinsam") : "",
      tx.wallet ? tag("neutral", `Apple Pay${tx.wallet.card ? ` ${tx.wallet.card}` : ""}`, "wallet") : "",
      tx.is_transfer ? tag("neutral", "Zwischen deinen Konten", "arrows-left-right") : "",
      tx.excluded ? tag("neutral", "nicht mitgezählt", "eye-off") : "",
    ].filter(Boolean);
    const tags = splitTags(tx.tags);
    const purpose = tx.sender_text ?? tx.purpose ?? "";
    const counterpartyLabel = tx.amount_cents < 0 ? "Empfänger" : "Auftraggeber";
    const details = [
      tx.counterparty ? html`<div class="form-row"><span class="label">${counterpartyLabel}</span><span class="form-value"><span>${tx.counterparty}</span></span></div>` : "",
      tx.counterparty_iban ? html`<div class="form-row"><span class="label">IBAN</span><span class="form-value mono"><span>${maskIban(tx.counterparty_iban)}</span></span></div>` : "",
      tx.mandate_ref ? html`<div class="form-row"><span class="label">Mandatsreferenz</span><span class="form-value mono"><span>${tx.mandate_ref}</span></span></div>` : "",
      tx.booking_text ? html`<div class="form-row"><span class="label">Buchungsart</span><span class="form-value"><span>${tx.booking_text}</span></span></div>` : "",
    ].filter(Boolean);
    const deletable = ["manual", "csv", "wallet"].includes(tx.source);
    const options = html`
      ${switchRow({ name: "transfer", label: "Zwischen deinen Konten", help: "Zählt weder als Einnahme noch als Ausgabe.", checked: Boolean(tx.is_transfer) })}
      ${switchRow({ name: "excluded", label: "Nicht mitzählen", help: "Zählt nicht zu Ausgaben, Budgets und Prognose – z. B. eine Auslage, die du zurückbekommst.", checked: Boolean(tx.excluded) })}
      <button type="button" class="item no-lead setting" data-tx-action="rename"><span class="body"><span class="title tint">Händler umbenennen</span></span></button>
      ${tx.merchant_key ? html`<a class="item no-lead setting" href="#/buchungen?merchant=${encodeURIComponent(tx.merchant_key)}" data-tx-close><span class="body"><span class="title">Alle Buchungen bei ${name()}</span></span>${CHEVRON}</a>` : ""}
      ${deletable ? html`<button type="button" class="item no-lead danger" data-tx-action="delete"><span class="body"><span class="title">Buchung löschen</span></span></button>` : ""}`;
    return html`
      <div class="sheet-hero">
        ${avatar(tx.group_key, tx.icon, { size: 56 })}
        <p class="merchant">${name()}</p>
        <p class="sheet-amount ${income ? "pos" : ""}">${eur(tx.amount_cents, { sign: true })}</p>
        <p class="meta">${weekdayShort(tx.booking_date)}, ${dateShortDE(tx.booking_date)}${tx.account_name ? ` · ${tx.account_name}` : ""}</p>
        ${states.length ? html`<div class="tag-row">${states}</div>` : ""}
      </div>
      <div class="form-group tx-form">
        <button type="button" class="form-row as-button" data-tx-action="category"><span class="label">Kategorie</span>
          <span class="form-value">${avatar(tx.group_key, tx.icon, { size: 29 })}<span>${tx.category || "Ohne Kategorie"}</span>${CHEVRON}</span></button>
        ${tx.contract
          ? html`<a class="form-row as-button" href="#/vertraege/${tx.contract.id}" data-tx-close><span class="label">Vertrag</span><span class="form-value"><span>${tx.contract.user_name || tx.contract.name}</span>${CHEVRON}</span></a>`
          : html`<div class="form-row"><span class="label">Vertrag</span><span class="form-value"><span>–</span></span></div>`}
        <div class="form-row"><label for="tx-note-${tx.id}">Notiz</label><input id="tx-note-${tx.id}" name="note" value="${savedNote}" placeholder="Hinzufügen …" maxlength="500" autocomplete="off" enterkeyhint="done"></div>
        <div class="form-row tags-row"><span class="label">Stichwörter</span>
          <div class="tx-tags">
            ${tags.map((t) => html`<span class="chip tagchip removable"><a class="chip-main" href="#/buchungen?tag=${encodeURIComponent(t)}" data-tx-close>${icon("tag", { size: 14 })}<span>${t}</span></a><button type="button" class="chip-x" data-tag-remove="${t}" aria-label="Stichwort entfernen: ${t}">${icon("close", { size: 12, stroke: 2.4 })}</button></span>`)}
            ${ui.addingTag
              ? html`<input class="tx-tag-input" data-tag-input list="tx-tag-list-${tx.id}" placeholder="Stichwort" aria-label="Neues Stichwort" autocomplete="off" enterkeyhint="done" maxlength="40"><datalist id="tx-tag-list-${tx.id}">${(tagSuggestions || []).filter((t) => !tags.includes(t)).slice(0, 30).map((t) => html`<option value="${t}"></option>`)}</datalist>`
              : html`<button type="button" class="chip tagchip add" data-tx-action="add-tag" aria-label="Stichwort hinzufügen">${icon("plus", { size: 14, stroke: 2.2 })}</button>`}
          </div>
        </div>
      </div>
      ${ui.learn ? html`<div class="card learn-card" role="group" aria-label="Für alle übernehmen?">
        <p>Auch die anderen ${ui.learn.n} Buchungen von ${name()} auf ‚${ui.learn.category}‘ setzen – und alle künftigen?</p>
        <div class="actions"><button type="button" class="btn small" data-tx-action="learn-all">Für alle ${ui.learn.n}</button><button type="button" class="btn plain" data-tx-action="learn-one">Nur diese</button></div>
      </div>` : ""}
      ${receiptGroup(tx.emails)}
      ${purpose ? html`<div class="sender-text"><p class="label">Text des Absenders</p><p class="text ${ui.purposeOpen ? "" : "clamp"}">${purpose}</p>${!ui.purposeOpen && purpose.length > 80 ? html`<button type="button" class="btn plain" data-tx-action="purpose">Mehr</button>` : ""}</div>` : ""}
      ${details.length ? html`<div class="group tx-more">${disclosure({ title: "Details", body: details, id: `tx-details-${tx.id}`, open: ui.detailsOpen })}</div>` : ""}
      <div class="group tx-more">${disclosure({ title: "Weitere Optionen", body: options, id: `tx-options-${tx.id}`, open: ui.optionsOpen })}</div>`;
  };

  const paint = () => {
    const note = root.querySelector('input[name="note"]');
    if (note) savedNote = note.value;
    mount(root, view());
  };
  // Remember the disclosure state the user chose. This listener runs before the document-level
  // toggle in dom.js, so the new state is the opposite of the current attribute.
  root.addEventListener("click", (event) => {
    const disc = event.target.closest(".item[aria-controls]");
    if (!disc) return;
    const open = disc.getAttribute("aria-expanded") !== "true";
    if (disc.getAttribute("aria-controls").startsWith("tx-details")) ui.detailsOpen = open;
    else ui.optionsOpen = open;
  });
  paint();

  async function saveNote() {
    const input = root.querySelector('input[name="note"]');
    if (!input) return;
    const value = input.value.trim();
    if (value === (tx.note || "")) return;
    try {
      await api.patch(`/api/transactions/${id}`, { note: value });
      tx.note = value;
      savedNote = value;
      toast("Gespeichert.");
      changed();
    } catch (error) {
      showError(error);
    }
  }

  async function saveTags(list) {
    try {
      await api.patch(`/api/transactions/${id}`, { tags: list.join(", ") });
      tx.tags = list.join(", ");
      changed();
    } catch (error) {
      showError(error);
    }
  }

  async function addTags(text) {
    const add = splitTags(text).map((t) => t.slice(0, 40));
    if (!add.length) return;
    const current = splitTags(tx.tags);
    const next = [...current, ...add.filter((t) => !current.includes(t))];
    if (next.length !== current.length) await saveTags(next);
  }

  async function patch(body, message = "Gespeichert.") {
    try {
      await api.patch(`/api/transactions/${id}`, body);
      await reload();
      paint();
      if (message) toast(message);
      changed();
      return true;
    } catch (error) {
      showError(error);
      return false;
    }
  }

  root.addEventListener("change", async (event) => {
    const input = event.target;
    if (!(input instanceof HTMLInputElement)) return;
    if (input.name === "note") return saveNote();
    if (input.name === "transfer") return patch({ transfer: input.checked });
    if (input.name === "excluded") return patch({ excluded: input.checked });
  });

  root.addEventListener("keydown", async (event) => {
    const input = event.target;
    if (!(input instanceof HTMLInputElement)) return;
    if (input.name === "note" && event.key === "Enter") {
      event.preventDefault();
      input.blur();
    }
    if (input.matches("[data-tag-input]")) {
      if (event.key === "Enter" || event.key === ",") {
        event.preventDefault();
        const value = input.value;
        input.value = "";
        await addTags(value);
        ui.addingTag = true;
        paint();
        root.querySelector("[data-tag-input]")?.focus();
      } else if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        ui.addingTag = false;
        paint();
      }
    }
  });

  root.addEventListener("focusout", async (event) => {
    const input = event.target;
    if (!(input instanceof HTMLInputElement) || !input.matches("[data-tag-input]")) return;
    setTimeout(async () => {
      if (!input.isConnected || root.contains(document.activeElement) && document.activeElement === input) return;
      const value = input.value;
      ui.addingTag = false;
      if (value.trim()) await addTags(value);
      if (root.isConnected) paint();
    }, 150);
  });

  on(root, "click", "[data-tx-close]", () => s.close());

  on(root, "click", "[data-tag-remove]", async (_e, target) => {
    const next = splitTags(tx.tags).filter((t) => t !== target.dataset.tagRemove);
    await saveTags(next);
    paint();
  });

  on(root, "click", "[data-tx-action]", async (_e, target) => {
    const action = target.dataset.txAction;
    if (action === "add-tag") {
      ui.addingTag = true;
      await loadTagSuggestions();
      paint();
      root.querySelector("[data-tag-input]")?.focus();
    } else if (action === "purpose") {
      ui.purposeOpen = true;
      paint();
    } else if (action === "category") {
      const category = await pickCategory({ current: tx.category_id, kind: tx.amount_cents > 0 ? "income" : "expense" });
      if (!category || category === tx.category_id) return;
      const similar = Number(tx.similar_count) || 0;
      const ok = await patch({ category_id: category, learn: false });
      if (ok && tx.merchant_key && similar > 0) {
        ui.learn = { n: similar, category: tx.category, categoryId: category };
        paint();
        const reduce = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
        requestAnimationFrame(() => root.querySelector(".learn-card")?.scrollIntoView({ block: "nearest", behavior: reduce ? "auto" : "smooth" }));
      }
    } else if (action === "learn-all") {
      const learn = ui.learn;
      if (!learn) return;
      try {
        const result = await api.patch(`/api/transactions/${id}`, { category_id: learn.categoryId, learn: true });
        ui.learn = null;
        await reload();
        paint();
        const n = Number(result?.changed_others) || 0;
        toast(n ? `Gespeichert, ${n} weitere angepasst.` : "Gespeichert.");
        changed();
      } catch (error) {
        showError(error);
      }
    } else if (action === "learn-one") {
      ui.learn = null;
      paint();
    } else if (action === "rename") {
      renameMerchant();
    } else if (action === "delete") {
      const ok = await actionSheet({ title: "Buchung löschen?", message: "Die Buchung wird endgültig entfernt.", actions: [{ label: "Löschen", value: true, danger: true }] });
      if (ok !== true) return;
      try {
        await api.del(`/api/transactions/${id}`);
        s.close();
        toast("Buchung gelöscht.");
        changed();
      } catch (error) {
        showError(error);
      }
    }
  });

  function renameMerchant() {
    const current = name();
    const save = async (sheetApi) => {
      const input = sheetApi.body.querySelector("input");
      const value = input.value.trim();
      if (!value || value === current) return sheetApi.close();
      sheetApi.close();
      await patch({ merchant: value });
    };
    const rename = sheet("Händler umbenennen", html`
      <div class="form-group"><div class="form-row"><label for="tx-merchant-${tx.id}" class="sr-only">Name</label>
        <input id="tx-merchant-${tx.id}" name="merchant" value="${current}" maxlength="80" autocomplete="off" enterkeyhint="done" autofocus style="text-align:left"></div></div>
      <p class="section-foot">So heißt ${current} ab jetzt in deinen Buchungen.</p>`, {
      detent: "medium",
      lead: { label: "Abbrechen" },
      trail: { label: "Sichern", strong: true, action: save },
    });
    rename.body.querySelector("input").addEventListener("keydown", (event) => {
      if (event.key === "Enter") {
        event.preventDefault();
        save(rename);
      }
    });
  }

  return s.done;
}

/** Account selector options (for legacy <select> filters). */
export function accountOptions(list, selected = "") {
  return html`<option value="">Alle Konten</option>
    ${list.some((a) => a.shared) ? html`<option value="shared" ${selected === "shared" ? "selected" : ""}>Nur Gemeinschaftskonto</option>
    <option value="private" ${selected === "private" ? "selected" : ""}>Nur private Konten</option>` : ""}
    ${list.filter((a) => !a.hidden).map((a) => html`<option value="${a.id}" ${String(selected) === String(a.id) ? "selected" : ""}>${a.name}</option>`)}`;
}

export { agoShort, esc, eurShort, MONTHS, raw };
