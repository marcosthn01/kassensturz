// Pieces several pages use: booking rows and day groups, the booking sheet (design-spec §5.5.2),
// the category and account pickers, attention rows (§4.22) and the account menu.

import { api } from "./api.js";
import {
  $, actionSheet, avatar, busy, CHEVRON, copyText, disclosure, esc, focusKey, html, icon, iconTile, menu, mount, on, raw, refocus, searchField, sheet, showError,
  switchRow, tag, toast,
} from "./dom.js";
import { ACCOUNT_TYPES, agoShort, dateShortDE, dayHead, eur, eurParts, eurShort, eurWhole, maskIban, MONTHS, parseEuro, timeHM } from "./format.js";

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

/**
 * The words of one budget, the same on every page (whole euros in sentences, design-spec §1.5):
 * budgetWords({available, spent, left, carry}) → {left, leftText: „noch 122 € übrig" | „33 € drüber",
 * ofText: „487 von 650 €", meta: „noch 122 € übrig · 487 von 650 €"}.
 * A refund never shows more left than the budget: „übrig" stops at the budget and the refund goes into
 * the meta („60 € erstattet"). A budget the past periods' overspending used up (available 0 with a
 * negative carry, B05) says so instead of „von 0 €" (W18).
 */
export function budgetWords(b) {
  const available = isInt(b?.available) ? b.available : 0;
  const spent = isInt(b?.spent) ? b.spent : 0;
  const raw = isInt(b?.left) ? b.left : available - spent;
  const refund = spent < 0 ? -spent : 0;
  const left = available >= 0 ? Math.min(raw, available) : raw;
  const usedUp = available === 0 && isInt(b?.carry) && b.carry < 0;
  if (usedUp) {
    const leftText = spent > 0 ? `${eurWhole(spent)} drüber` : "nichts übrig";
    const ofText = "Durch die Vormonate schon aufgebraucht";
    return { left: Math.min(0, -Math.max(0, spent)), leftText, ofText, meta: spent > 0 ? `${ofText} · ${eurWhole(spent)} ausgegeben` : ofText, refund, usedUp };
  }
  const leftText = left >= 0 ? `noch ${eurWhole(left)} übrig` : `${eurWhole(-left)} drüber`;
  const ofText = `${eurWhole(Math.max(0, spent)).replace(/\s?€$/, "")} von ${eurWhole(available)}`;
  const meta = `${leftText} · ${ofText}${refund ? ` · ${eurWhole(refund)} erstattet` : ""}`;
  return { left, leftText, ofText, meta, refund, usedUp };
}

// The short word of a bank for a row meta („DKB", „TR"); a name that does not shorten is left out rather
// than ending in „…" (W17).
const BANK_WORDS = [
  [/trade\s*republic/i, "TR"], [/\bdkb\b/i, "DKB"], [/\bing\b|ing-diba/i, "ING"], [/sparkasse/i, "Sparkasse"], [/comdirect/i, "comdirect"],
  [/\bn26\b/i, "N26"], [/volksbank|raiffeisen/i, "Volksbank"], [/commerzbank/i, "Commerzbank"], [/postbank/i, "Postbank"],
  [/deutsche\s*bank/i, "Deutsche Bank"], [/consors/i, "Consorsbank"], [/paypal/i, "PayPal"], [/\bbar(geld)?\b|portemonnaie|kasse/i, "Bargeld"],
];

/** „DKB Girokonto" → „DKB"; a short own name (≤ 12 letters) stays; anything else → "". */
export function bankWord(name) {
  const text = String(name || "").trim();
  if (!text) return "";
  for (const [re, word] of BANK_WORDS) if (re.test(text)) return word;
  return text.length <= 12 ? text : "";
}

const RECEIPT_GLYPH = () => html`<span class="meta tx-receipt" role="img" aria-label="Beleg vorhanden">${icon("receipt", { size: 13 })}</span>`;
const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/;
const validId = (id) => (typeof id === "number" && Number.isSafeInteger(id) && id > 0) || (typeof id === "string" && /^\d{1,12}$/.test(id) && Number(id) > 0);

/**
 * One booking as a list row (§5.5): button with data-tx. Lead avatar, title (merchant, else
 * counterparty, else "Unbekannt"), meta with state prefix · category · account (only with
 * showAccount: several accounts in one unfiltered list, then the short bank word „DKB", W17; the word „Gemeinsam"
 * instead of a joint account's name: never a symbol alone, design-spec §1.3), signed amount (income
 * green with „+"; transfers and not-counted grey, without „+"), and a 13 px receipt glyph („Beleg
 * vorhanden") under the amount when receipts are linked (tx.emails > 0). A split booking (§3.4
 * `split`) shows the split glyph and „aufgeteilt" instead of a category; in a list about one category
 * (`part_amount_cents`) the row shows the part and „Teil von …" under it. No chevron: it opens a sheet.
 */
export function txRow(tx, { showDate = false, showAccount = false } = {}) {
  const pending = Boolean(tx.status && tx.status !== "booked");
  const name = tx.merchant || tx.counterparty || "Unbekannt";
  const split = tx.split === true || tx.split === 1;
  const part = Number.isSafeInteger(tx.part_amount_cents) ? tx.part_amount_cents : null;
  const rest = [];
  if (showDate && tx.booking_date) rest.push(dateShortDE(tx.booking_date));
  let lead = "";
  if (tx.is_transfer) {
    lead = icon("arrows-left-right", { size: 13 });
    rest.push("Zwischen deinen Konten");
  } else if (split) {
    lead = icon("split", { size: 13 });
    rest.push("aufgeteilt");
  } else {
    if (pending) lead = icon("clock", { size: 13 });
    if (tx.category) rest.push(tx.category);
  }
  if (tx.account_shared) rest.push("Gemeinsam");
  else if (showAccount && bankWord(tx.account_name)) rest.push(bankWord(tx.account_name));
  const prefix = tx.is_transfer ? "" : pending ? "vorgemerkt · " : tx.excluded ? "nicht mitgezählt · " : "";
  const muted = Boolean(tx.is_transfer || tx.excluded);
  const shown = part !== null ? part : tx.amount_cents;
  const tone = muted ? "muted" : shown > 0 ? "pos" : "";
  const receipts = typeof tx.emails === "number" ? tx.emails : Array.isArray(tx.emails) ? tx.emails.length : 0;
  return html`<button type="button" class="item tx-row" data-tx="${tx.id}">
    ${avatar(tx.group_key, split ? "split" : tx.icon)}
    <span class="body">
      <span class="title">${name}</span>
      <span class="meta">${lead}<span>${prefix}${rest.join(" · ")}</span></span>
    </span>
    <span class="end"><span class="amount ${tone}">${eur(shown, { sign: !muted })}</span>${part !== null ? html`<span class="meta">Teil von ${eur(Math.abs(tx.amount_cents))}</span>` : ""}${receipts > 0 ? RECEIPT_GLYPH() : ""}</span>
  </button>`;
}

/**
 * Day groups (§5.5): a .group-head ("Heute, Di. 1. Dez." + day sum, a level-3 heading) and a .group of
 * rows per day. showAccount: see txRow().
 */
export function txListByDay(items, { showAccount = false } = {}) {
  const days = new Map();
  for (const tx of items || []) {
    if (!days.has(tx.booking_date)) days.set(tx.booking_date, []);
    days.get(tx.booking_date).push(tx);
  }
  return html`${[...days.entries()].map(([day, txs]) => {
    const sum = txs.filter((t) => !t.is_transfer && !t.excluded).reduce((s, t) => s + t.amount_cents, 0);
    return html`<div class="group-head day-head" role="heading" aria-level="2"><span>${dayHead(day)}</span><span>${sum ? eur(sum, { sign: true }) : ""}</span></div>
      <div class="group list">${txs.map((tx) => txRow(tx, { showAccount }))}</div>`;
  })}`;
}

/** The booking sheet's amount like the page heroes: whole euros big, the cents small and grey (W17). */
function amountHero(cents, income) {
  const [euros, rest] = eurParts(cents);
  return html`<p class="sheet-amount ${income ? "pos" : ""}"><span class="sr-only">${eur(cents, { sign: true })}</span><span aria-hidden="true">${income ? "+" : ""}${euros}<span class="cents">${rest}</span></span></p>`;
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
        <div class="group-head" role="heading" aria-level="3">${g.name}</div>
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
 * server's fixed German text (`error` / `error_text`, e.g. „Einmal am Mac einrichten.").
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
 * app sentence; meta „E-Mail von {sender_domain} · {date}" (the source first). Everything as escaped text.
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
      // The source first, so the receipt never reads like the bank's text below it.
      const meta = [domain ? `E‑Mail von ${domain}` : "E‑Mail", date].filter(Boolean).join(" · ");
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
    const splits = splitParts(tx);
    // „Aufteilen" only where the server allows it (`can_split`: not between own accounts, not vorgemerkt).
    const canSplit = tx.can_split === true && !tx.is_transfer && !pending;
    // „Als Vertrag merken": an outgoing, counted booking that is not between own accounts and has no contract yet.
    const canContract = !tx.contract && tx.amount_cents < 0 && !tx.is_transfer && !tx.excluded && !pending;
    const switches = html`<div class="group tx-switches">
      ${switchRow({ name: "transfer", label: "Zwischen deinen Konten", help: "Zählt weder als Einnahme noch als Ausgabe.", checked: Boolean(tx.is_transfer) })}
      ${switchRow({ name: "excluded", label: "Nicht mitzählen", help: "Zählt nicht zu Ausgaben, Budgets und Prognose – z. B. eine Auslage, die du zurückbekommst.", checked: Boolean(tx.excluded) })}
    </div>`;
    const categoryRow = splits.length
      ? html`<button type="button" class="form-row as-button" data-tx-action="split"><span class="label">Kategorie</span>
          <span class="form-value">${avatar("", "split", { size: 29 })}<span>Aufgeteilt auf ${splits.length}</span>${CHEVRON}</span></button>
        ${splits.map((p) => html`<div class="form-row tx-part-row"><span class="label">${avatar(p.group_key, p.icon, { size: 29 })}<span>${p.category || "Ohne Kategorie"}</span></span><span class="amount">${eur(p.amount_cents, { sign: p.amount_cents > 0 })}</span></div>`)}`
      : html`<button type="button" class="form-row as-button" data-tx-action="category"><span class="label">Kategorie</span>
          <span class="form-value">${avatar(tx.group_key, tx.icon, { size: 29 })}<span>${tx.category || "Ohne Kategorie"}</span>${CHEVRON}</span></button>
        ${canSplit ? html`<button type="button" class="form-row as-button" data-tx-action="split"><span class="label tint">Aufteilen</span></button>` : ""}`;
    let contractRow;
    if (tx.contract) contractRow = html`<a class="form-row as-button" href="#/vertraege/${tx.contract.id}" data-tx-close><span class="label">Vertrag</span><span class="form-value"><span>${tx.contract.user_name || tx.contract.name}</span>${CHEVRON}</span></a>`;
    else if (canContract) contractRow = html`<button type="button" class="form-row as-button" data-tx-action="contract"><span class="label tint">Als Vertrag merken</span></button>`;
    else contractRow = html`<div class="form-row"><span class="label">Vertrag</span><span class="form-value"><span>–</span></span></div>`;
    const options = html`
      <button type="button" class="item no-lead setting" data-tx-action="rename"><span class="body"><span class="title tint">Händler umbenennen</span></span></button>
      ${tx.merchant_key ? html`<a class="item no-lead setting" href="#/buchungen?merchant=${encodeURIComponent(tx.merchant_key)}" data-tx-close><span class="body"><span class="title">Alle Buchungen bei ${name()}</span></span>${CHEVRON}</a>` : ""}
      ${deletable ? html`<button type="button" class="item no-lead danger" data-tx-action="delete"><span class="body"><span class="title">Buchung löschen</span></span></button>` : ""}`;
    return html`
      <div class="sheet-hero">
        ${avatar(tx.group_key, tx.icon, { size: 56 })}
        <p class="merchant">${name()}</p>
        ${amountHero(tx.amount_cents, income)}
        <p class="meta">${dayHead(tx.booking_date)}${tx.account_name ? ` · ${tx.account_name}` : ""}</p>
        ${states.length ? html`<div class="tag-row">${states}</div>` : ""}
      </div>
      <div class="form-group tx-form">
        ${categoryRow}
        ${contractRow}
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
      ${switches}
      ${receiptGroup(tx.emails)}
      ${purpose ? html`<div class="sender-text"><p class="label">Verwendungszweck (Text des Absenders)</p><p class="text ${ui.purposeOpen ? "" : "clamp"}">${purpose}</p>${!ui.purposeOpen && purpose.length > 80 ? html`<button type="button" class="btn plain" data-tx-action="purpose">Mehr</button>` : ""}</div>` : ""}
      ${details.length ? html`<div class="group tx-more">${disclosure({ title: "Details", body: details, id: `tx-details-${tx.id}`, open: ui.detailsOpen })}</div>` : ""}
      <div class="group tx-more">${disclosure({ title: "Weitere Optionen", body: options, id: `tx-options-${tx.id}`, open: ui.optionsOpen })}</div>`;
  };

  const paint = () => {
    const note = root.querySelector('input[name="note"]');
    if (note) savedNote = note.value;
    // The switch, row or chip that had the focus gets it back after the re-render (W10).
    const key = root.contains(document.activeElement) ? focusKey(document.activeElement) : null;
    mount(root, view());
    if (key) refocus(root, key);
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
    } else if (action === "split") {
      openSplit();
    } else if (action === "contract") {
      rememberAsContract();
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
    const rename = sheet("Umbenennen", html`
      <div class="form-group"><div class="form-row"><label for="tx-merchant-${tx.id}" class="sr-only">Name</label>
        <input id="tx-merchant-${tx.id}" name="merchant" value="${current}" maxlength="80" autocomplete="off" enterkeyhint="done" autofocus style="text-align:left"></div></div>
      <p class="section-foot">Nur diese Buchung heißt dann so.</p>`, {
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

  /**
   * „Aufteilen" (api-contract §3.4 PUT/DELETE /api/transactions/{id}/split): the parts with a category
   * picker and an amount each; the last part takes the rest (shown live); „Sichern" only when every part
   * has a category and the rest is above zero. Only Kassensturz's own evaluation changes, nothing at the bank.
   */
  async function openSplit() {
    let groups = [];
    try {
      groups = await categories();
    } catch {
      /* the picker loads them again */
    }
    const total = Number(tx.amount_cents) || 0;
    const sign = total < 0 ? -1 : 1;
    const whole = Math.abs(total);
    const existing = splitParts(tx);
    const parts = existing.length >= 2
      ? existing.map((p) => ({ categoryId: p.category_id, text: centsText(Math.abs(p.amount_cents)) }))
      : [{ categoryId: validId(tx.category_id) ? Number(tx.category_id) : null, text: "" }, { categoryId: null, text: "" }];
    const findCategory = (cid) => {
      for (const g of Array.isArray(groups) ? groups : []) {
        if (String(g.id) === String(cid)) return { name: g.name, key: g.key, icon: g.icon };
        const child = (g.children || []).find((c) => String(c.id) === String(cid));
        if (child) return { name: child.name, key: g.key, icon: g.icon };
      }
      return null;
    };
    const amountOf = (p) => {
      const cents = parseEuro(p.text);
      return Number.isSafeInteger(cents) && cents > 0 ? cents : null;
    };
    const rest = () => whole - parts.slice(0, -1).reduce((sum, p) => sum + (amountOf(p) || 0), 0);
    const ready = () => parts.every((p) => validId(p.categoryId)) && parts.slice(0, -1).every((p) => amountOf(p) !== null) && rest() > 0;

    const partMarkup = (p, i) => {
      const last = i === parts.length - 1;
      const cat = validId(p.categoryId) ? findCategory(p.categoryId) : null;
      return html`<div class="form-group tx-part" data-part="${i}">
        <button type="button" class="form-row as-button" data-part-pick="${i}"><span class="label">Teil ${i + 1}</span>
          <span class="form-value">${cat ? html`${avatar(cat.key, cat.icon, { size: 29 })}<span>${cat.name}</span>` : html`<span>Kategorie wählen</span>`}${CHEVRON}</span></button>
        <div class="form-row">${last
          ? html`<span class="label">Rest</span><span class="amount" data-split-last></span>`
          : html`<label for="tx-part-${tx.id}-${i}">Betrag</label><input id="tx-part-${tx.id}-${i}" data-part-amount="${i}" value="${p.text}" inputmode="decimal" placeholder="0,00" autocomplete="off" enterkeyhint="next"><span class="tx-part-unit" aria-hidden="true">€</span>`}
          ${parts.length > 2 ? html`<button type="button" class="btn plain icon tx-part-x" data-part-remove="${i}" aria-label="Teil ${i + 1} entfernen">${icon("close", { size: 16 })}</button>` : ""}</div>
      </div>`;
    };
    const body = () => html`
      <p class="sheet-sub">Verteile ${eur(whole)} auf mehrere Kategorien. Der letzte Teil bekommt den Rest.</p>
      ${parts.map(partMarkup)}
      ${parts.length < 10 ? html`<button type="button" class="btn plain tx-part-add" data-part-add>${icon("plus", { size: 16 })}Teil hinzufügen</button>` : ""}
      <p class="tx-split-state" data-split-state aria-live="polite"></p>
      ${existing.length ? html`<div class="group tx-more"><button type="button" class="item no-lead danger center" data-split-remove><span class="body"><span class="title">Aufteilung entfernen</span></span></button></div>` : ""}
      <p class="section-foot">Kassensturz zählt dann die Teile in ihren Kategorien – an der Buchung bei der Bank ändert sich nichts.</p>`;

    let saving = false;
    const split = sheet("Aufteilen", html`<div class="tx-split" data-split></div>`, {
      detent: "large",
      lead: { label: "Abbrechen" },
      trail: { label: "Sichern", strong: true, disabled: true, action: () => save() },
    });
    const box = split.body.querySelector("[data-split]");
    const saveButton = split.element.querySelector("[data-sheet-trail]");
    const update = () => {
      const left = rest();
      const last = box.querySelector("[data-split-last]");
      if (last) last.textContent = eur(Math.max(0, left) * sign, { sign: sign > 0 });
      const state = box.querySelector("[data-split-state]");
      if (state) {
        const missing = parts.some((p) => !validId(p.categoryId));
        state.classList.toggle("bad", left <= 0);
        state.textContent = left <= 0 ? "Die Teile sind zusammen größer als die Buchung."
          : missing ? "Wähle für jeden Teil eine Kategorie." : `Zusammen ${eur(whole)} – passt.`;
      }
      if (saveButton) saveButton.disabled = saving || !ready();
    };
    const draw = () => {
      mount(box, body());
      update();
    };
    draw();

    box.addEventListener("input", (event) => {
      const input = event.target.closest("[data-part-amount]");
      if (!input) return;
      parts[Number(input.dataset.partAmount)].text = input.value;
      split.markDirty();
      update();
    });
    on(box, "click", "[data-part-pick]", async (_e, button) => {
      const i = Number(button.dataset.partPick);
      const picked = await pickCategory({ title: `Teil ${i + 1}`, current: parts[i]?.categoryId ?? null, kind: total > 0 ? "income" : "expense" });
      if (!picked || !parts[i]) return;
      parts[i].categoryId = picked;
      split.markDirty();
      draw();
      box.querySelector(`[data-part-pick="${i}"]`)?.focus({ preventScroll: true });
    });
    on(box, "click", "[data-part-add]", () => {
      if (parts.length >= 10) return;
      parts.push({ categoryId: null, text: "" });
      split.markDirty();
      draw();
      box.querySelector(`[data-part-pick="${parts.length - 1}"]`)?.focus({ preventScroll: true });
    });
    on(box, "click", "[data-part-remove]", (_e, button) => {
      if (parts.length <= 2) return;
      parts.splice(Number(button.dataset.partRemove), 1);
      split.markDirty();
      draw();
    });
    on(box, "click", "[data-split-remove]", async (_e, button) => {
      const yes = await actionSheet({ title: "Aufteilung entfernen?", message: "Die Buchung zählt dann wieder ganz in einer Kategorie.", actions: [{ label: "Aufteilung entfernen", value: true, danger: true }] });
      if (yes !== true) return;
      try {
        await busy(button, () => api.del(`/api/transactions/${id}/split`));
      } catch (error) {
        if (!error?.cancelled) showError(error);
        return;
      }
      split.markClean();
      split.close();
      await reload();
      paint();
      toast("Aufteilung entfernt.");
      changed();
    });

    async function save() {
      if (saving || !ready()) return;
      const left = rest();
      const body = {
        parts: parts.map((p, i) => ({ category_id: Number(p.categoryId), amount_cents: sign * (i === parts.length - 1 ? left : amountOf(p)) })),
      };
      saving = true;
      update();
      try {
        await busy(saveButton, () => api.put(`/api/transactions/${id}/split`, body));
      } catch (error) {
        saving = false;
        update();
        if (!error?.cancelled) showError(error);
        return;
      }
      split.markClean();
      split.close();
      await reload();
      paint();
      toast("Aufgeteilt.");
      changed();
    }
  }

  /**
   * „Als Vertrag merken" (api-contract §3.7 POST /api/contracts {from_transaction}): the „Vertrag
   * hinzufügen" sheet of the Verträge page, filled from this booking; afterwards the row shows the contract.
   */
  async function rememberAsContract() {
    let mod;
    try {
      mod = await import("../pages/vertraege.js");
    } catch (error) {
      showError(error);
      return;
    }
    // The sheet's own layout lives in the Verträge stylesheet (the shell loads it only on that page).
    if (!document.querySelector('link[href="pages/vertraege.css"]')) {
      const link = document.createElement("link");
      link.rel = "stylesheet";
      link.href = "pages/vertraege.css";
      document.head.append(link);
    }
    await mod.addContract(null, {
      fromTransaction: {
        id: Number(tx.id), name: name(), amount: tx.amount_cents, account: tx.account_name || "", category: tx.category || "",
        group_key: tx.group_key, icon: tx.icon, date: tx.booking_date,
      },
      onSaved: async () => {
        await reload();
        paint();
        changed();
      },
    });
  }

  return s.done;
}

/** The parts of a split booking (api-contract §3.4 `splits`), only well-formed ones. */
function splitParts(tx) {
  return (Array.isArray(tx?.splits) ? tx.splits : []).filter((p) => p && validId(p.category_id) && Number.isSafeInteger(p.amount_cents) && p.amount_cents !== 0);
}

/** 1234 → „12,34" (the look of an amount field). */
function centsText(cents) {
  return (Math.abs(Number(cents) || 0) / 100).toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

// ---------------------------------------------------------------------------- Mac commands (lead decision 6)
//
// Some steps exist only on the Mac (security: the app can never change them). Every place shows them the
// same way: one plain sentence, the command copyable in one row, and „So geht das am Mac" for the three
// steps in the Terminal. Only plain `kassensturz …` words are ever shown or copied; nothing runs here.

const MAC_COMMAND = /^kassensturz(?: [a-z0-9-]{1,24}){1,4}$/;
export const MAC_LEAD = "Das machst du einmal am Mac. Aus Sicherheitsgründen geht das nur dort.";

/** The command when it is a plain `kassensturz …` command, else null. */
export function macCommand(value) {
  const text = typeof value === "string" ? value.trim() : "";
  return MAC_COMMAND.test(text) ? text : null;
}

let commandClicks = false;
function listenForCommands() {
  if (commandClicks) return;
  commandClicks = true;
  // One delegated listener for pages, sheets and the shell's full-screen notices.
  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    const copy = target?.closest("[data-cmd-copy]");
    if (copy) {
      const cmd = macCommand(copy.getAttribute("data-cmd-copy"));
      if (cmd) copyText(cmd, { message: "Befehl kopiert." });
      return;
    }
    if (target?.closest("[data-cmd-help]")) macHelpSheet();
  });
}

/**
 * The one look for a Mac command (lead decision 6): `lead` (one plain sentence; "" leaves it out), the
 * command in monospace on --fill with „Kopieren" in the same row, and the plain button „So geht das am Mac".
 * Returns "" for anything that is not a plain `kassensturz …` command.
 */
export function commandBlock(value, { lead = MAC_LEAD, help = true, cls = "" } = {}) {
  const cmd = macCommand(value);
  if (!cmd) return "";
  listenForCommands();
  return html`<div class="cmd-block ${cls}">
    ${lead ? html`<p class="cmd-lead">${lead}</p>` : ""}
    <div class="cmd-row"><code class="cmd-text">${cmd.split(" ").map((word, i) => html`${i ? " " : ""}<span class="cmd-word">${word}</span>`)}</code><button type="button" class="btn small cmd-copy" data-cmd-copy="${cmd}" aria-label="Befehl ${cmd} kopieren">Kopieren</button></div>
    ${help ? macHelpButton() : ""}
  </div>`;
}

/** The plain „So geht das am Mac" button on its own (for a row that already shows the command block). */
export function macHelpButton() {
  listenForCommands();
  return html`<button type="button" class="btn plain cmd-help" data-cmd-help>So geht das am Mac</button>`;
}

/** „So geht das am Mac": the three Terminal steps of docs/mac-einrichtung.md (line „Terminal:"). */
export function macHelpSheet() {
  const steps = ["⌘ + Leertaste drücken, „Terminal“ tippen, Enter.", "Den Befehl einfügen (⌘ + V), Enter.", "Fertig, wenn Kassensturz es meldet."];
  return sheet("So geht das am Mac", html`<p class="cmd-sheet-lead">Am Mac, auf dem Kassensturz läuft:</p>
    <ol class="group cmd-steps">${steps.map((step, i) => html`<li class="item cmd-step"><span class="cmd-step-n" aria-hidden="true">${i + 1}</span><span class="body"><span class="title">${step}</span></span></li>`)}</ol>
    <p class="section-foot">Fragt das Terminal nach deinem Kassensturz-Passwort: eintippen, Enter. Es erscheint beim Tippen nicht; das ist richtig so.</p>`, { detent: "auto", className: "cmd-sheet" });
}

/** Account selector options (for legacy <select> filters). */
export function accountOptions(list, selected = "") {
  return html`<option value="">Alle Konten</option>
    ${list.some((a) => a.shared) ? html`<option value="shared" ${selected === "shared" ? "selected" : ""}>Nur Gemeinschaftskonto</option>
    <option value="private" ${selected === "private" ? "selected" : ""}>Nur private Konten</option>` : ""}
    ${list.filter((a) => !a.hidden).map((a) => html`<option value="${a.id}" ${String(selected) === String(a.id) ? "selected" : ""}>${a.name}</option>`)}`;
}

export { agoShort, esc, eurShort, MONTHS, raw };
