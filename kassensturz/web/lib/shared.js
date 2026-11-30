// Pieces several pages use: transaction rows, the transaction detail sheet, the category picker.

import { api } from "./api.js";
import { $, avatar, busy, confirmDialog, esc, formData, html, icon, on, raw, sheet, showError, toast } from "./dom.js";
import { dateDE, dayLabel, eur, eurShort, MONTHS } from "./format.js";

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

/** One booking as a list row (button with data-tx). */
export function txRow(tx, { showDate = false, showAccount = true } = {}) {
  const pending = tx.status && tx.status !== "booked";
  const name = tx.merchant || tx.counterparty || "Unbekannt";
  const metaParts = [tx.category];
  if (showAccount && tx.account_name) metaParts.push(tx.account_name);
  if (showDate) metaParts.unshift(dateDE(tx.booking_date));
  return html`<button class="item" data-tx="${tx.id}">
    ${avatar(tx.group_key, tx.icon)}
    <span class="body">
      <span class="title">${name}${tx.account_shared ? html` <span class="badge" title="Gemeinschaftskonto">${icon("shared")}</span>` : ""}</span>
      <span class="meta">${metaParts.filter(Boolean).join(" · ")}</span>
    </span>
    <span class="end">
      <span class="amount ${tx.amount_cents > 0 ? "pos" : ""}" style="${tx.is_transfer || tx.excluded ? "color:var(--ink-3)" : ""}">${eur(tx.amount_cents, { sign: true })}</span>
      <span class="meta">${pending ? html`<span class="badge warn">vorgemerkt</span>` : tx.is_transfer ? "Umbuchung" : tx.excluded ? "ausgeschlossen" : tx.contract_id ? "Vertrag" : tx.emails ? html`${icon("receipt")}` : ""}</span>
    </span>
  </button>`;
}

/** Group bookings by day with a day header and the day's sum. */
export function txListByDay(items) {
  const days = new Map();
  for (const tx of items) {
    if (!days.has(tx.booking_date)) days.set(tx.booking_date, []);
    days.get(tx.booking_date).push(tx);
  }
  return html`${[...days.entries()].map(([day, txs]) => {
    const sum = txs.filter((t) => !t.is_transfer && !t.excluded).reduce((s, t) => s + t.amount_cents, 0);
    return html`<div class="list-day"><span>${dayLabel(day)}</span><span class="num">${sum ? eur(sum, { sign: true }) : ""}</span></div>
      <div class="list">${txs.map((tx) => txRow(tx))}</div>`;
  })}`;
}

/** Category picker sheet. Resolves with a category id or undefined. */
export async function pickCategory({ title = "Kategorie wählen", current = null, kind = null } = {}) {
  const groups = await categories();
  const visible = groups.filter((g) => !kind || g.kind === kind || g.kind === "neutral");
  const s = sheet(title, html`
    <div class="search mb-2">${icon("search")}<input class="input" placeholder="Kategorie suchen" data-filter></div>
    <div data-groups>${visible.map((group) => html`
      <div class="section-title" data-group-title="${group.id}">${group.name}</div>
      <div class="card tight flat"><div class="list">
        ${group.children.map((c) => html`<button class="item ${c.id === current ? "current" : ""}" data-pick="${c.id}" data-name="${c.name.toLowerCase()} ${group.name.toLowerCase()}" ${c.id === current ? raw('aria-current="true"') : ""}>
          ${avatar(group.key, group.icon, true)}<span class="body"><span class="title">${c.name}</span></span>
          ${c.id === current ? icon("check") : ""}</button>`)}
      </div></div>`)}</div>`);
  const filter = $("[data-filter]", s.element);
  filter.addEventListener("input", () => {
    const term = filter.value.trim().toLowerCase();
    s.element.querySelectorAll("[data-pick]").forEach((b) => b.classList.toggle("hidden", term && !b.dataset.name.includes(term)));
  });
  on(s.element, "click", "[data-pick]", (_e, target) => s.close(Number(target.dataset.pick)));
  setTimeout(() => s.element.querySelector("[aria-current]")?.scrollIntoView({ block: "center" }), 80);
  return s.done;
}

/**
 * Booking detail sheet. onChange() is called after anything was saved.
 */
export async function openTransaction(id, { onChange } = {}) {
  let tx;
  try {
    tx = await api.get(`/api/transactions/${id}`);
  } catch (error) {
    return showError(error);
  }
  const name = tx.merchant || tx.counterparty || "Buchung";
  const pending = tx.status !== "booked";
  const emails = tx.emails || [];
  const s = sheet(name, html`
    <div class="row" style="align-items:flex-start">
      ${avatar(tx.group_key, tx.icon)}
      <div class="body" style="flex:1;min-width:0">
        <div class="hero-value num" style="font-size:2rem;margin:0" >${eur(tx.amount_cents, { sign: true })}</div>
        <div class="muted small">${dayLabel(tx.booking_date)} · ${tx.account_name}${tx.account_shared ? " (Gemeinschaftskonto)" : ""}</div>
        <div class="row wrap mt-1" style="gap:6px">
          ${pending ? html`<span class="badge warn">vorgemerkt</span>` : ""}
          ${tx.is_transfer ? html`<span class="badge">${icon("repeat")} Umbuchung${tx.peer ? ` ↔ ${tx.peer.account_name}` : ""}</span>` : ""}
          ${tx.excluded ? html`<span class="badge">${icon("eyeoff")} nicht in Auswertungen</span>` : ""}
          ${tx.contract ? html`<a class="badge accent" href="#/vertraege/${tx.contract.id}">${icon("contract")} ${tx.contract.user_name || tx.contract.name}</a>` : ""}
          ${tx.wallet ? html`<span class="badge info">${icon("wallet")} Apple Pay ${tx.wallet.card || ""}</span>` : ""}
        </div>
      </div>
    </div>

    <div class="card flat tight mt-2"><div class="list">
      <button class="item" data-action="category">${avatar(tx.group_key, tx.icon, true)}
        <span class="body"><span class="meta">Kategorie</span><span class="title">${tx.category}${tx.group && tx.group !== tx.category ? html` <span class="faint small">· ${tx.group}</span>` : ""}</span></span>${icon("right")}</button>
      <button class="item" data-action="merchant">${icon("edit")}<span class="body"><span class="meta">Händler</span><span class="title">${name}</span></span>${icon("right")}</button>
    </div></div>

    <div class="mt-2 small">
      ${tx.counterparty && tx.counterparty !== name ? html`<div class="row between"><span class="muted">${tx.amount_cents < 0 ? "Empfänger" : "Auftraggeber"}</span><span class="ellipsis" style="max-width:65%;text-align:right">${tx.counterparty}</span></div>` : ""}
      ${tx.purpose ? html`<div class="mt-1"><span class="muted">Verwendungszweck</span><div style="overflow-wrap:anywhere">${tx.purpose}</div></div>` : ""}
      ${tx.booking_text ? html`<div class="row between mt-1"><span class="muted">Buchungsart</span><span>${tx.booking_text}</span></div>` : ""}
      ${tx.counterparty_iban ? html`<div class="row between mt-1"><span class="muted">IBAN</span><span class="mono">${tx.counterparty_iban}</span></div>` : ""}
      ${tx.mandate_ref ? html`<div class="row between mt-1"><span class="muted">Mandatsreferenz</span><span class="mono">${tx.mandate_ref}</span></div>` : ""}
    </div>

    ${emails.length ? html`<div class="section-title">Belege aus dem Postfach</div>
      <div class="card flat tight"><div class="list">${emails.map((m) => html`<div class="item">${icon("receipt")}<span class="body">
        <span class="title">${m.subject}</span><span class="meta">${m.sender_name || m.sender_addr} · ${dateDE(m.date)}</span></span></div>`)}</div></div>` : ""}

    <form data-form class="mt-3">
      <label class="field"><span>Notiz</span><input class="input" name="note" value="${tx.note || ""}" placeholder="z. B. Geschenk für Lena"></label>
      <label class="field"><span>Stichwörter</span><input class="input" name="tags" value="${tx.tags || ""}" placeholder="z. B. Urlaub Kreta, Hochzeit"></label>
      <label class="check"><input type="checkbox" name="excluded" ${tx.excluded ? "checked" : ""}><span><b>Nicht in Auswertungen</b><br><span class="small muted">Zählt nicht zu Ausgaben, Budgets und Prognose (z. B. Auslage, die erstattet wird).</span></span></label>
      <label class="check"><input type="checkbox" name="transfer" ${tx.is_transfer ? "checked" : ""}><span><b>Umbuchung zwischen eigenen Konten</b><br><span class="small muted">Weder Einnahme noch Ausgabe.</span></span></label>
      <div class="sheet-actions">
        ${["manual", "wallet", "csv"].includes(tx.source) ? html`<button type="button" class="btn danger" data-action="delete">${icon("trash")} Löschen</button>` : ""}
        <span class="spacer"></span>
        ${tx.merchant_key ? html`<a class="btn" href="#/buchungen?merchant=${encodeURIComponent(tx.merchant_key)}" title="Alle Buchungen von ${name}">Alle Buchungen</a>` : ""}
        <button class="btn primary">Speichern</button>
      </div>
    </form>
    ${tx.similar?.length ? html`<div class="section-title">Weitere Buchungen bei ${name}</div>
      <div class="small">${tx.similar.map((o) => html`<div class="row between" style="padding:4px 0"><span class="muted">${dateDE(o.booking_date)}</span><span class="num ${o.amount_cents > 0 ? "pos" : ""}">${eur(o.amount_cents, { sign: true })}</span></div>`)}</div>` : ""}`);

  const changed = () => {
    invalidateCaches();
    onChange?.();
  };
  on(s.element, "click", "a[href]", () => s.close());

  on(s.element, "click", "[data-action=category]", async () => {
    const category = await pickCategory({ current: tx.category_id, kind: tx.amount_cents > 0 ? "income" : "expense" });
    if (!category) return;
    let learn = false;
    if (tx.merchant_key && tx.similar_count > 0) {
      learn = await confirmDialog("Für alle übernehmen?", `Sollen alle ${tx.similar_count} weiteren Buchungen von „${name}“ und künftige Buchungen auch in diese Kategorie?`, { confirm: "Ja, für alle" });
    }
    try {
      const result = await api.patch(`/api/transactions/${id}`, { category_id: category, learn });
      toast(result.changed_others ? `Gespeichert, ${result.changed_others} weitere angepasst.` : "Kategorie geändert.");
      s.close();
      changed();
    } catch (error) {
      showError(error);
    }
  });

  on(s.element, "click", "[data-action=merchant]", async () => {
    const value = prompt("Händlername", name);
    if (value === null) return;
    try {
      await api.patch(`/api/transactions/${id}`, { merchant: value });
      s.close();
      changed();
    } catch (error) {
      showError(error);
    }
  });

  on(s.element, "click", "[data-action=delete]", async () => {
    if (!(await confirmDialog("Buchung löschen?", "Die Buchung wird endgültig entfernt.", { confirm: "Löschen", danger: true }))) return;
    try {
      await api.del(`/api/transactions/${id}`);
      s.close();
      changed();
    } catch (error) {
      showError(error);
    }
  });

  $("[data-form]", s.element).addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = formData(event.target);
    const body = { note: data.note, tags: data.tags, excluded: data.excluded };
    if (Boolean(data.transfer) !== Boolean(tx.is_transfer)) body.transfer = data.transfer;
    await busy(event.submitter, async () => {
      try {
        await api.patch(`/api/transactions/${id}`, body);
        toast("Gespeichert.");
        s.close();
        changed();
      } catch (error) {
        showError(error);
      }
    });
  });
}

/** Account selector options (for filters). */
export function accountOptions(list, selected = "") {
  return html`<option value="">Alle Konten</option>
    ${list.some((a) => a.shared) ? html`<option value="shared" ${selected === "shared" ? "selected" : ""}>Nur Gemeinschaftskonten</option>
    <option value="private" ${selected === "private" ? "selected" : ""}>Nur private Konten</option>` : ""}
    ${list.filter((a) => !a.hidden).map((a) => html`<option value="${a.id}" ${String(selected) === String(a.id) ? "selected" : ""}>${a.name}</option>`)}`;
}

export { esc, eurShort, MONTHS, raw };
