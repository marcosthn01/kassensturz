// Hinweise `#/start/hinweise` (design-spec §5.4): everything Kassensturz noticed, newest first.
// hintRow() and wireHints() are shared with the Übersicht (§5.2, block „Hinweise").
//
// Security (security-model §3.23): a Hinweis title is fixed wording from the server; the name it is
// about (merchant, contract, account, goal) comes only in `subject` and is shown as data,
// „Betrifft: …", never inside the title. Every text goes through html`` (escaped). The target
// `url` is used only when it is an in-app route (`#/…`); anything else opens nothing.

import { api } from "../lib/api.js";
import { emptyState, GLYPH, group, groupHead, html, icon, iconTile, mount, on, pageHeader, row, section, sheet, showError, skeleton, toast } from "../lib/dom.js";
import { parseISO, todayISO } from "../lib/format.js";
import { errorNotice } from "./prognose.js";

export const css = "start";
export const shell = 2;

const BACK = { label: "Übersicht", href: "#/start" };
const LIST = "#/start/hinweise";
const ROUTE = /^#\/[A-Za-z0-9/_?=&.%-]*$/;
const SEVERITIES = new Set(["alert", "warn", "good", "info"]);
// The price increase and the Rückblick use the one glyph of their concept everywhere (D09, lib/dom.js GLYPH).
const KIND_ICONS = {
  salary: "banknote", salary_missing: "clock", forecast: "trend", overdrawn: "exclamation-circle", low_balance: "bell",
  unusual: "receipt", duplicate: "copy", refund: "arrow-down", contract_new: "doc", price: GLYPH.priceUp, overdue: "clock",
  notice: "calendar", review: GLYPH.review, budget: "target", goal: "flag", weekend: "calendar", consent_expiry: "lock",
  new_creditor: "shield", mini_transfer: "triangle", insight: "info",
};

const idOk = (value) => /^\d{1,9}$/.test(String(value ?? ""));

/** Only in-app routes are followed; anything else falls back to the Hinweise list. */
export function hintTarget(url) {
  const text = String(url ?? "");
  return ROUTE.test(text) ? text : LIST;
}

/** A usable Hinweis from the API (id and title present); everything else is dropped. */
export function validHint(item) {
  return Boolean(item && idOk(item.id) && typeof item.title === "string" && item.title.trim());
}

/**
 * One Hinweis row (§4.21): tile by severity and kind, fixed title, „Betrifft: <subject>" as data,
 * the body clamped to 2 lines, and a separate ✕ (a sibling of the link, so the markup stays valid).
 * inList: on the Hinweise page a row without its own target opens the full text in a sheet.
 */
export function hintRow(item, { inList = false } = {}) {
  let severity = SEVERITIES.has(item.severity) ? item.severity : "info";
  // A budget that runs short is a warning like the others: the amber tile (W18).
  if (item.kind === "budget" && severity === "info") severity = "warn";
  const glyph = KIND_ICONS[item.kind] || "info";
  const subject = typeof item.subject === "string" ? item.subject.trim() : "";
  const target = hintTarget(item.url);
  const inner = html`<span class="hint-tile ${severity}" aria-hidden="true">${icon(glyph)}</span>
    <span class="body">
      <span class="title">${item.title}</span>
      ${subject ? html`<span class="subject">Betrifft: ${subject}</span>` : ""}
      ${item.body ? html`<span class="text">${item.body}</span>` : ""}
    </span>`;
  const main = inList && target.split("?")[0] === LIST
    ? html`<button type="button" class="item hint" data-hint-open="${item.id}">${inner}</button>`
    : html`<a class="item hint" href="${target}">${inner}</a>`;
  return html`<div class="hint-wrap" data-hint="${item.id}">${main}
    <button type="button" class="hint-x" data-dismiss="${item.id}" aria-label="Hinweis ausblenden">${icon("close")}</button></div>`;
}

/** Height collapse over --dur-base (instant under reduced motion), then the element is removed. */
export function collapse(element) {
  return new Promise((resolve) => {
    if (!element || !element.isConnected) return resolve();
    let finished = false;
    const done = () => {
      if (finished) return;
      finished = true;
      element.remove();
      resolve();
    };
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return done();
    element.style.height = `${element.offsetHeight}px`;
    element.classList.add("is-collapsing");
    element.addEventListener("transitionend", (event) => event.propertyName === "height" && done());
    requestAnimationFrame(() => requestAnimationFrame(() => {
      element.style.height = "0px";
      element.style.opacity = "0";
    }));
    setTimeout(done, 600);
  });
}

/** Full text of one Hinweis (rows on the Hinweise page that have no target of their own). */
function openHint(item) {
  const subject = typeof item.subject === "string" ? item.subject.trim() : "";
  sheet(item.title, html`
    ${subject ? html`<p class="sheet-sub hint-subject">Betrifft: ${subject}</p>` : ""}
    <p class="hint-body">${item.body || ""}</p>`, { detent: "auto" });
}

/**
 * ✕ on a Hinweis: POST dismiss, collapse the row, toast „Ausgeblendet" with „Rückgängig" (restore).
 * onChange() runs after both (the page re-reads its data).
 */
export function wireHints(root, { items = [], onChange } = {}) {
  const byId = new Map(items.filter(validHint).map((item) => [String(item.id), item]));
  on(root, "click", "[data-hint-open]", (_event, button) => {
    const item = byId.get(button.dataset.hintOpen);
    if (item) openHint(item);
  });
  on(root, "click", "[data-dismiss]", async (event, button) => {
    event.preventDefault();
    const id = button.dataset.dismiss;
    if (!idOk(id) || button.disabled) return;
    button.disabled = true;
    try {
      await api.post(`/api/insights/${id}/dismiss`);
    } catch (error) {
      button.disabled = false;
      if (!error?.cancelled) showError(error);
      return;
    }
    // The focused ✕ goes with its row: the focus moves to the next Hinweis, else the one before, else the
    // heading of the list (W10), so it never falls back to the page.
    const wrap = button.closest("[data-hint]");
    const sibling = wrap?.nextElementSibling?.matches?.("[data-hint]") ? wrap.nextElementSibling
      : wrap?.previousElementSibling?.matches?.("[data-hint]") ? wrap.previousElementSibling : null;
    const next = sibling?.querySelector(".item.hint")
      || wrap?.closest(".section")?.querySelector(".section-head h2")
      || wrap?.closest(".hn-list, .page")?.querySelector("h1");
    await collapse(wrap);
    if (next?.isConnected) {
      if (/^H[12]$/.test(next.tagName) && !next.hasAttribute("tabindex")) next.setAttribute("tabindex", "-1");
      next.focus({ preventScroll: true });
    }
    toast("Ausgeblendet", {
      action: {
        label: "Rückgängig",
        onClick: async () => {
          try {
            await api.post(`/api/insights/${id}/restore`);
          } catch (error) {
            if (!error?.cancelled) showError(error);
            return;
          }
          onChange?.("restore");
        },
      },
    });
    onChange?.("dismiss");
  });
}

function ageDays(iso) {
  const today = parseISO(todayISO());
  return Math.round((today - parseISO(iso)) / 86400000);
}

export async function render(view, route, app) {
  mount(view, skeleton("list"));
  const back = route.parent || BACK;
  let items;
  try {
    items = await api.get("/api/insights");
  } catch (error) {
    if (error?.cancelled) return null;
    mount(view, html`${pageHeader({ title: "Hinweise", back })}${errorNotice("Die Hinweise konnten nicht geladen werden.", error)}`);
    on(view, "click", "[data-retry]", () => app.refresh());
    return null;
  }
  const list = (Array.isArray(items) ? items : []).filter(validHint);
  const n = list.length;
  const fresh = list.filter((item) => /^\d{4}-\d{2}-\d{2}/.test(item.date || "") && ageDays(item.date) <= 7);
  const older = list.filter((item) => !fresh.includes(item));
  const block = (title, rows) => (rows.length
    ? html`${groupHead(title)}${group(rows.map((item) => hintRow(item, { inList: true })), { cls: "hints" })}`
    : "");

  mount(view, html`
    ${pageHeader({
      title: "Hinweise", back,
      subtitle: { key: "hinweise", explain: "Was Kassensturz in deinen Buchungen bemerkt hat.", context: n ? `${n} ${n === 1 ? "Hinweis" : "Hinweise"}` : "" },
    })}
    ${n ? html`<div class="hn-list">${block("Neu", fresh)}${block("Früher", older)}</div>` : emptyState({
      icon: "check-circle", title: "Alles erledigt",
      text: "Kassensturz meldet sich, wenn etwas passiert – zum Beispiel wenn dein Gehalt da ist oder ein Abo teurer wird.",
    })}
    ${section({ body: group([row({ lead: iconTile("bell"), title: "Mitteilungen einstellen", href: "#/einstellungen/mitteilungen", kind: "setting" })]) })}
  `);
  wireHints(view, { items: list, onChange: () => app.refresh() });
  return null;
}
