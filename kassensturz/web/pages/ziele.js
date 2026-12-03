// Sparziele (design-spec §5.11.2, §7.7): the goal row of the Konten page, the goal sheet
// `openGoalSheet(goal | null, {onSaved, onClose})`, the detail page `#/konten/ziel/:id` and the deep
// link `#/konten/ziel/neu` (the Konten page with the new-goal sheet on top).
//
// A Sparziel only counts: it never moves money. „Auf einem Konto" means the whole balance of that
// account counts for the goal; „Selbst eintragen" keeps a number the owner updates by hand.
// Writes: POST / PATCH / DELETE /api/goals (api-contract §3.10).

import { api } from "../lib/api.js";
import { meter } from "../lib/charts.js";
import {
  $, actionSheet, amountInput, avatar, busy, CHEVRON, chips, emptyState, errorCard, group, hero, html, icon, mount, on, pageHeader, raw, row, segmented,
  sheet, showError, skeleton, submitState, switchRow, tag, toast,
} from "../lib/dom.js";
import { currentMonth, eurWhole, monthLabel, MONTHS, parseEuro, pct, shiftMonth } from "../lib/format.js";
import { accounts as loadAccounts, pickAccount } from "../lib/shared.js";
import { euroField, formatEuroInput, idOk, isCents, list, render as renderKonten } from "./vermoegen.js";

export const css = "vermoegen";
export const shell = 2;

const MAX_CENTS = 100_000_000_00;
const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/;
export const GOAL_ICONS = [["plane", "Reise"], ["house", "Zuhause"], ["car", "Auto"], ["gift", "Geschenk"], ["heart", "Herz"], ["target", "Ziel"]];
const ICON_KEYS = new Set(GOAL_ICONS.map(([key]) => key));
const goalIcon = (value) => (ICON_KEYS.has(value) ? value : "target");
const wholeNumber = (cents) => eurWhole(cents).replace(/\s?€$/, "");
const clamp = (value) => Math.max(0, Math.min(1, value));
let seq = 0;

/** Whole months from this month to the deadline month, both counted, at least 1 (as the server). */
function monthsLeft(month) {
  const [y, m] = month.split("-").map(Number);
  const [cy, cm] = currentMonth().split("-").map(Number);
  return Math.max(1, (y - cy) * 12 + m - cm + 1);
}

function progressOf(goal) {
  const saved = isCents(goal.saved) ? goal.saved : 0;
  return clamp(goal.target > 0 ? saved / goal.target : 0);
}

/** „62 %": rounded down, so a goal never reads 100 % before it is reached. */
function percentText(goal) {
  return goal.status === "done" ? pct(100) : pct(Math.min(99, Math.floor(progressOf(goal) * 100)));
}

/** The „heute"-tick: only with a deadline, and only once there is something to expect (not on day one). */
function tickOf(goal) {
  if (goal.status === "done" || !goal.deadline || !isCents(goal.expected_now) || goal.expected_now <= 0 || goal.target <= 0) return null;
  return clamp(goal.expected_now / goal.target);
}

function pastDeadline(goal) {
  return Boolean(goal.deadline_month) && goal.deadline_month < currentMonth();
}

/**
 * A goal whose deadline month is over and that is not reached (QA-10): the server says `status: "overdue"` and
 * `per_month_needed: null`; an older answer is recognised by the month alone. Its row never shows a rate.
 */
export function goalOverdue(goal) {
  if (!goal || goal.status === "done") return false;
  if (goal.status === "overdue") return true;
  const month = String(goal.deadline_month || goal.deadline || "").slice(0, 7);
  return /^\d{4}-\d{2}$/.test(month) && month < currentMonth();
}

/** „Zieldatum vorbei – noch 1.000 €" (QA-10). */
export function overdueText(goal) {
  const saved = isCents(goal.saved) ? goal.saved : 0;
  return `Zieldatum vorbei – noch ${eurWhole(Math.max(0, goal.target - saved))}`;
}

// ---------------------------------------------------------------------------- row on the Konten page

/**
 * One Sparziel row (§5.11 item 7): avatar, title with the percentage (or the state tag), meter with
 * the „heute"-tick, meta „1.240 von 2.000 € · 109 € pro Monat bis Juni 2027" (W21: not „noch … im Monat").
 */
export function goalRow(goal) {
  const saved = isCents(goal.saved) ? goal.saved : 0;
  const done = goal.status === "done";
  const behind = goal.status === "behind";
  const overdue = goalOverdue(goal);
  const meta = [];
  if (behind) meta.push(percentText(goal));
  meta.push(`${wholeNumber(saved)} von ${eurWhole(goal.target)}`);
  if (overdue) {
    meta.push(overdueText(goal));
  } else if (!done && goal.deadline_month && isCents(goal.per_month_needed) && goal.per_month_needed > 0) {
    meta.push(`${eurWhole(goal.per_month_needed)} pro Monat bis ${monthLabel(goal.deadline_month)}`);
  } else if (!done && !goal.deadline_month) {
    meta.push(`noch ${eurWhole(Math.max(0, goal.target - saved))} bis zum Ziel`);
  }
  // Status words in a tag are lowercase (D17), like „im Plan" and „wird knapp".
  const end = done ? tag("good", "erreicht") : behind ? tag("warning", "hinkt hinterher") : html`<span class="kt-head-value">${percentText(goal)}</span>`;
  return html`<a class="item kt-goal" href="#/konten/ziel/${Number(goal.id)}">
    ${avatar("", goalIcon(goal.icon))}
    <span class="body">
      <span class="kt-head"><span class="title">${goal.name || "Sparziel"}</span>${end}</span>
      ${meter(done ? 1 : progressOf(goal), "ok", tickOf(goal), { dense: true, hidden: true })}
      <span class="meta wrap">${meta.join(" · ")}</span>
    </span>
    ${CHEVRON}
  </a>`;
}

// ---------------------------------------------------------------------------- goal sheet

/**
 * „Neues Sparziel" / „Sparziel bearbeiten" (§5.11.2). Resolves nothing; calls onSaved(goal) after a
 * successful POST/PATCH and onClose(value) when the sheet goes away ("saved" after saving).
 */
export function openGoalSheet(goal, { onSaved, onClose } = {}) {
  const editing = Boolean(goal && idOk(goal.id));
  const uid = ++seq;
  const thisMonth = currentMonth();
  const st = {
    icon: goalIcon(goal?.icon),
    hasDate: Boolean(goal?.deadline_month),
    mode: goal?.account_id ? "konto" : "selbst",
    accountId: goal?.account_id && idOk(goal.account_id) ? Number(goal.account_id) : null,
    accountName: goal?.account_name || "",
    accountBalance: goal?.account_id && isCents(goal.saved) ? goal.saved : null,
  };
  const startMonth = goal?.deadline_month && MONTH.test(goal.deadline_month) ? goal.deadline_month : shiftMonth(thisMonth, 11);
  const firstYear = Math.min(Number(thisMonth.slice(0, 4)), Number(startMonth.slice(0, 4)));
  const years = Array.from({ length: Number(thisMonth.slice(0, 4)) + 31 - firstYear }, (_, i) => firstYear + i);
  const err = (key, text) => html`<p class="field-error" id="kt-g-${key}-err-${uid}" data-err="${key}" hidden>${icon("exclamation-circle", { size: 13 })}<span>${text}</span></p>`;

  const content = html`<form class="kt-goal-form" data-kt-goal novalidate>
    <div class="form-group">
      <div class="form-row"><label for="kt-g-name-${uid}">Name</label>
        <input id="kt-g-name-${uid}" name="name" type="text" maxlength="60" placeholder="z. B. Urlaub Kreta" value="${goal?.name || ""}" autocomplete="off" enterkeyhint="next" aria-describedby="kt-g-name-err-${uid}"></div>
      <div class="form-row"><label for="kt-g-target-${uid}">Ziel</label>${amountInput("target", editing ? goal.target : null, { label: "Ziel", placeholder: "0" })}<span class="kt-unit" aria-hidden="true">€</span></div>
    </div>
    ${err("name", "Bitte gib dem Ziel einen Namen.")}
    ${err("target", "Bitte einen Betrag über 0 € eingeben, z. B. 2.000.")}

    <p class="kt-label" id="kt-g-icon-${uid}">Symbol</p>
    ${chips(GOAL_ICONS.map(([value, label]) => ({ value, label: html`${icon(value, { size: 17 })}<span>${label}</span>`, active: value === st.icon })), { name: `kt-icon-${uid}`, radio: true, label: "Symbol" })}

    <div class="form-group kt-block">
      ${switchRow({ name: "has_date", label: "Mit Zieldatum", checked: st.hasDate })}
      <div class="form-row kt-month-row" data-date-row ${st.hasDate ? "" : "hidden"}><span class="label" id="kt-g-when-${uid}">Bis wann</span>
        <span class="kt-month-pick" role="group" aria-labelledby="kt-g-when-${uid}">
          <select name="deadline_m" aria-label="Monat" aria-describedby="kt-g-month-err-${uid}">${MONTHS.map((label, i) => {
            const value = String(i + 1).padStart(2, "0");
            return html`<option value="${value}" ${value === startMonth.slice(5) ? raw("selected") : ""}>${label}</option>`;
          })}</select>
          <select name="deadline_y" aria-label="Jahr" aria-describedby="kt-g-month-err-${uid}">${years.map((year) => html`<option value="${year}" ${String(year) === startMonth.slice(0, 4) ? raw("selected") : ""}>${year}</option>`)}</select>
        </span></div>
    </div>
    ${err("month", "Bitte einen Monat ab jetzt wählen.")}

    <p class="kt-label">Wo liegt das Geld?</p>
    ${segmented({ fit: true, name: `kt-where-${uid}`, label: "Wo liegt das Geld?", value: st.mode, options: [{ value: "konto", label: "Auf einem Konto" }, { value: "selbst", label: "Selbst eintragen" }] })}
    <div class="kt-where" data-where="konto" ${st.mode === "konto" ? "" : "hidden"}>
      <div class="form-group"><button type="button" class="form-row as-button" data-pick-account aria-describedby="kt-g-account-err-${uid}">
        <span class="label">Konto</span><span class="form-value"><span data-account-name>${st.accountName || "Wählen"}</span>
        ${CHEVRON}</span></button></div>
      ${err("account", "Bitte ein Konto wählen.")}
      <p class="section-foot">Der ganze Kontostand zählt für dieses Ziel.</p>
    </div>
    <div class="kt-where" data-where="selbst" ${st.mode === "selbst" ? "" : "hidden"}>
      <div class="form-group"><div class="form-row"><label for="kt-g-saved-${uid}">Schon gespart</label>${amountInput("saved", goal ? goal.saved_manual ?? null : null, { label: "Schon gespart", placeholder: "0" })}<span class="kt-unit" aria-hidden="true">€</span></div></div>
      ${err("saved", "Bitte einen Betrag eingeben, z. B. 250.")}
      <p class="section-foot">Diesen Betrag trägst du selbst ein, wenn du etwas zurücklegst.</p>
    </div>
    <p class="kt-live" data-live aria-live="polite"></p>
  </form>`;

  let saving = false;
  const s = sheet(editing ? "Sparziel bearbeiten" : "Neues Sparziel", content, {
    detent: "large",
    className: `kt-sheet kt-goal-sheet ${editing ? "" : "kt-new-goal"}`,
    // One pattern for new and edit (design-spec §4.18): „Abbrechen" leading, the action trailing.
    lead: { label: "Abbrechen" },
    // D06: one create verb – „Hinzufügen" for a new goal, „Sichern" for an edit.
    trail: { label: editing ? "Sichern" : "Hinzufügen", strong: true, action: () => save() },
    onClose: (value) => onClose?.(value),
  });
  const form = $("[data-kt-goal]", s.element);
  const field = (name) => $(`[name=${name}]`, form);
  field("target").id = `kt-g-target-${uid}`;
  field("target").setAttribute("aria-describedby", `kt-g-target-err-${uid}`);
  field("saved").id = `kt-g-saved-${uid}`;
  field("saved").setAttribute("aria-describedby", `kt-g-saved-err-${uid}`);
  euroField(field("target"));
  euroField(field("saved"));
  const live = $("[data-live]", form);
  const saveButton = $("[data-sheet-trail]", s.element);

  const showErr = (key, show, input) => {
    const line = $(`[data-err=${key}]`, form);
    if (line) line.hidden = !show;
    if (input) {
      if (show) input.setAttribute("aria-invalid", "true");
      else input.removeAttribute("aria-invalid");
    }
  };
  const targetCents = () => {
    const value = parseEuro(field("target").value);
    return value && value > 0 && value <= MAX_CENTS ? value : null;
  };
  const savedCents = () => {
    const text = field("saved").value.trim();
    if (!text) return 0;
    const value = parseEuro(text);
    return value !== null && value >= 0 && value <= MAX_CENTS ? value : null;
  };
  const monthValue = () => (st.hasDate ? `${field("deadline_y").value}-${field("deadline_m").value}` : "");
  const monthOk = () => {
    if (!st.hasDate) return true;
    const value = monthValue();
    if (!MONTH.test(value)) return false;
    // An unchanged deadline may lie in the past (the server accepts it); a new one may not.
    return value >= thisMonth || (editing && value === goal.deadline_month);
  };

  /** The live line: „Dafür müsstest du etwa 109 € im Monat zurücklegen." (only with a deadline). */
  const updateLive = () => {
    const target = targetCents();
    const saved = st.mode === "konto" ? st.accountBalance : savedCents();
    if (!st.hasDate || !target || !monthOk() || saved === null || (st.mode === "konto" && !st.accountId)) {
      live.textContent = "";
      return;
    }
    const left = Math.max(0, target - Math.max(0, saved));
    live.textContent = left === 0
      ? "Das Ziel ist damit schon erreicht."
      : `Dafür müsstest du etwa ${eurWhole(Math.ceil(left / monthsLeft(monthValue())))} im Monat zurücklegen.`;
  };

  // D06: dimmed while name or target is missing (still tappable: a tap marks what is missing).
  const refreshButton = () => submitState(saveButton, { busy: saving, ready: Boolean(field("name").value.trim() && targetCents()) });
  refreshButton();

  form.addEventListener("submit", (event) => event.preventDefault());
  form.addEventListener("input", (event) => {
    refreshButton();
    const name = event.target?.name;
    if (name === "name" && event.target.value.trim()) showErr("name", false, event.target);
    if (name === "target" && targetCents()) showErr("target", false, event.target);
    if (name === "saved" && savedCents() !== null) showErr("saved", false, event.target);
    if ((name === "deadline_m" || name === "deadline_y") && monthOk()) showErr("month", false, field("deadline_m"));
    updateLive();
  });
  form.addEventListener("change", (event) => {
    if (event.target?.name === "has_date") {
      st.hasDate = event.target.checked;
      $("[data-date-row]", form).hidden = !st.hasDate;
      if (!st.hasDate) showErr("month", false, field("deadline_m"));
      updateLive();
    }
    if (event.target?.name === "deadline_m" || event.target?.name === "deadline_y") {
      showErr("month", !monthOk(), field("deadline_m"));
      updateLive();
    }
  });
  form.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && event.target instanceof HTMLInputElement && event.target.type !== "checkbox") {
      event.preventDefault();
      event.target.blur();
    }
  });
  $(`[data-chips="kt-icon-${uid}"]`, form).addEventListener("change", (event) => {
    st.icon = goalIcon(event.detail?.value);
    s.markDirty();
  });
  $(`[data-seg="kt-where-${uid}"]`, form).addEventListener("change", (event) => {
    st.mode = event.detail?.value === "konto" ? "konto" : "selbst";
    form.querySelectorAll("[data-where]").forEach((box) => (box.hidden = box.dataset.where !== st.mode));
    s.markDirty();
    updateLive();
  });
  on(form, "click", "[data-pick-account]", async (_e, button) => {
    const picked = await pickAccount({ title: "Konto wählen", current: st.accountId, filter: (a) => a.type === "savings" || a.type === "giro" });
    if (!idOk(picked)) return;
    let found = null;
    try {
      found = (await loadAccounts()).find((a) => Number(a.id) === Number(picked)) || null;
    } catch {
      found = null;
    }
    st.accountId = Number(picked);
    st.accountName = found?.name || "Konto";
    st.accountBalance = found && isCents(found.balance_cents) ? found.balance_cents : 0;
    $("[data-account-name]", button).textContent = st.accountName;
    showErr("account", false);
    button.removeAttribute("aria-invalid");
    s.markDirty();
    updateLive();
  });
  updateLive();

  async function save() {
    if (saving) return;
    const name = field("name").value.trim().replace(/\s+/g, " ");
    const target = targetCents();
    const saved = savedCents();
    const problems = [];
    if (!name || name.length > 60) problems.push(["name", field("name")]);
    if (!target) problems.push(["target", field("target")]);
    if (!monthOk()) problems.push(["month", field("deadline_m")]);
    if (st.mode === "konto" && !st.accountId) problems.push(["account", $("[data-pick-account]", form)]);
    if (st.mode === "selbst" && saved === null) problems.push(["saved", field("saved")]);
    ["name", "target", "month", "account", "saved"].forEach((key) => showErr(key, problems.some(([k]) => k === key)));
    problems.forEach(([, input]) => input?.setAttribute("aria-invalid", "true"));
    if (problems.length) {
      problems[0][1]?.focus();
      return;
    }
    const body = {
      name,
      target_cents: target,
      icon: st.icon,
      deadline: st.hasDate ? monthValue() : null,
      account_id: st.mode === "konto" ? st.accountId : null,
    };
    if (st.mode === "selbst") body.saved_cents = saved;
    saving = true;
    let result;
    try {
      result = await busy(saveButton, () => (editing ? api.patch(`/api/goals/${Number(goal.id)}`, body) : api.post("/api/goals", body)));
    } catch (error) {
      saving = false;
      if (!error?.cancelled) showError(error);
      return;
    }
    s.markClean();
    s.close("saved");
    onSaved?.(result);
  }
  return s;
}

// ---------------------------------------------------------------------------- „Schon gespart" sheet

/**
 * „Gesparten Betrag eintragen" (SW-11): „Dazu" (default, an empty field: what was put aside now is added to
 * the current amount) or „Neuer Stand" (the whole amount, prefilled). The field keeps its „€" like the goal
 * and budget sheets; the sentence under it follows the choice.
 */
function openSavedSheet(goal, { onSaved }) {
  const uid = ++seq;
  const current = isCents(goal.saved_manual) ? goal.saved_manual : isCents(goal.saved) ? goal.saved : 0;
  const name = goal.name || "dieses Ziel";
  const TEXTS = {
    add: { label: "Betrag dazu", text: `Trag ein, was du für „${name}“ neu zurückgelegt hast. Es kommt zu den ${eurWhole(current)} dazu.`, error: "Bitte einen Betrag über 0 € eingeben, z. B. 100." },
    set: { label: "Schon gespart", text: `Trag ein, was du für „${name}“ insgesamt schon zurückgelegt hast.`, error: "Bitte einen Betrag eingeben, z. B. 250." },
  };
  let mode = "add";
  // FR4-15: a sheet title that fits on one line between „Abbrechen" and „Sichern" at 390 px („Gespartes eintragen"
  // still wraps there); it names the value it changes, like the card's „Gespart" and the contract's „Betrag".
  // The page button keeps its long label.
  const s = sheet("Gespart", html`<form class="kt-amount-form" data-kt-saved novalidate>
      <div class="kt-seg">${segmented({ fit: true, name: `kt-saved-mode-${uid}`, label: "Wie eintragen", value: mode, options: [{ value: "add", label: "Dazu" }, { value: "set", label: "Neuer Stand" }] })}</div>
      <div class="kt-amount kt-amount-unit">${amountInput("saved", null, { label: TEXTS.add.label, placeholder: "0,00" })}<span class="kt-unit" aria-hidden="true">€</span></div>
      <p class="field-error kt-center" id="kt-saved-err-${uid}" data-err hidden>${icon("exclamation-circle", { size: 13 })}<span data-err-text>${TEXTS.add.error}</span></p>
      <p class="section-foot kt-center" data-kt-saved-text>${TEXTS.add.text}</p>
      <p class="kt-live kt-center" data-live aria-live="polite"></p>
    </form>`, {
    detent: "auto",
    className: "kt-sheet kt-saved-sheet",
    lead: { label: "Abbrechen" },
    trail: { label: "Sichern", strong: true, action: () => save() },
  });
  const form = $("[data-kt-saved]", s.element);
  const input = $("input[name=saved]", form);
  input.setAttribute("aria-describedby", `kt-saved-err-${uid}`);
  euroField(input);
  const errLine = $("[data-err]", form);
  const textLine = $("[data-kt-saved-text]", form);
  const live = $("[data-live]", form);
  const saveButton = $("[data-sheet-trail]", s.element);
  let saving = false;
  /** The field as wide as its text (Safari has no field-sizing), so the amount and its „€" stay centred. */
  const fit = () => {
    input.style.width = `${Math.max(2, (input.value || input.placeholder || "").length) + 0.5}ch`;
  };
  /** The typed amount: „Dazu" needs more than 0, „Neuer Stand" may be 0 (empty = 0). */
  const entered = () => {
    const text = input.value.trim();
    if (!text) return mode === "set" ? 0 : null;
    const value = parseEuro(text);
    if (value === null || value < 0 || value > MAX_CENTS) return null;
    return mode === "add" && value === 0 ? null : value;
  };
  const result = () => {
    const value = entered();
    if (value === null) return null;
    const total = mode === "add" ? current + value : value;
    return total <= MAX_CENTS ? total : null;
  };
  const showErr = (show) => {
    errLine.hidden = !show;
    if (show) input.setAttribute("aria-invalid", "true");
    else input.removeAttribute("aria-invalid");
  };
  /** „Danach: 1.340 €" while „Dazu" has a usable amount. */
  const paintLive = () => {
    const total = result();
    live.textContent = mode === "add" && total !== null ? `Danach: ${eurWhole(total)}` : "";
  };
  const setMode = (next) => {
    mode = next === "set" ? "set" : "add";
    const t = TEXTS[mode];
    input.setAttribute("aria-label", t.label);
    textLine.textContent = t.text;
    $("[data-err-text]", errLine).textContent = t.error;
    if (mode === "set") formatEuroInput(input, current);
    else input.value = "";
    showErr(false);
    fit();
    paintLive();
  };
  fit();
  form.addEventListener("submit", (event) => event.preventDefault());
  $(`[data-seg="kt-saved-mode-${uid}"]`, form).addEventListener("change", (event) => {
    setMode(event.detail?.value);
    s.markDirty();
  });
  input.addEventListener("input", () => {
    if (entered() !== null) showErr(false);
    fit();
    paintLive();
  });
  input.addEventListener("blur", () => fit());
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      save();
    }
  });
  async function save() {
    if (saving) return;
    const value = result();
    if (value === null) {
      showErr(true);
      input.focus();
      return;
    }
    saving = true;
    try {
      await busy(saveButton, () => api.patch(`/api/goals/${Number(goal.id)}`, { saved_cents: value }));
    } catch (error) {
      saving = false;
      if (!error?.cancelled) showError(error);
      return;
    }
    s.markClean();
    s.close("saved");
    onSaved?.();
  }
}

// ---------------------------------------------------------------------------- detail page

function heroFor(goal) {
  const saved = isCents(goal.saved) ? goal.saved : 0;
  const extra = `${percentText(goal)} von ${eurWhole(goal.target)}`;
  const STATUS = { on_track: ["good", "Im Plan"], behind: ["warning", "Hinkt hinterher"], done: ["good", "Erreicht"] };
  const state = STATUS[goal.status];
  const left = Math.max(0, goal.target - saved);
  let explain;
  if (goal.archived) explain = "Dieses Ziel ist archiviert. Mit „Zurückholen“ erscheint es wieder unter Konten.";
  else if (goal.status === "done") explain = "Geschafft. Du kannst das Ziel archivieren oder ein neues anlegen.";
  else if (goal.deadline_month && (pastDeadline(goal) || goalOverdue(goal))) explain = `Noch ${eurWhole(left)}. Das Zieldatum ist vorbei – unter „Bearbeiten“ kannst du es verschieben.`;
  else if (goal.deadline_month && isCents(goal.per_month_needed)) explain = `Noch ${eurWhole(left)} – etwa ${eurWhole(goal.per_month_needed)} pro Monat bis ${monthLabel(goal.deadline_month)}.`;
  else explain = `Noch ${eurWhole(left)} bis zum Ziel.`;
  return hero({
    // The header above already names the goal (W43): the hero only says „Gespart" and follows its centring.
    label: "Gespart",
    cents: saved,
    size: "md",
    status: state ? { tone: state[0], text: state[1], extra } : undefined,
    delta: state ? undefined : { dir: "flat", good: null, text: extra },
    explain,
  });
}

/** Put the meter (and its tick footnote) between the status line and the explain line of the shared hero. */
function placeMeter(view, goal) {
  const heroEl = view.querySelector(".hero");
  const anchor = heroEl?.querySelector(".hero-status, .hero-delta");
  if (!heroEl || !anchor) return;
  const saved = isCents(goal.saved) ? goal.saved : 0;
  const tick = tickOf(goal);
  const box = document.createElement("div");
  box.className = "kt-hero-meter";
  mount(box, meter(goal.status === "done" ? 1 : progressOf(goal), "ok", tick, { label: "Gespart", valuetext: `${wholeNumber(saved)} von ${eurWhole(goal.target)} gespart` }));
  anchor.after(box);
  const explain = heroEl.querySelector(".hero-explain");
  if (tick !== null && explain) {
    const foot = document.createElement("p");
    foot.className = "kt-meter-foot";
    foot.textContent = "Der Strich zeigt, wo du heute stehen solltest.";
    explain.after(foot);
  }
}

function factsGroup(goal) {
  const where = goal.account_id && idOk(goal.account_id) && goal.account_name
    ? row({ title: "Wo liegt das Geld", value: goal.account_name, href: `#/konten/${Number(goal.account_id)}`, kind: "setting" })
    : row({ title: "Wo liegt das Geld", value: "Selbst eingetragen", kind: "setting", cls: "kt-where-own" });
  const own = !(goal.account_id && idOk(goal.account_id) && goal.account_name);
  // D19: a short value; what it means stands in the footer.
  return group([
    where,
    row({ title: "Bis wann", value: goal.deadline_month ? monthLabel(goal.deadline_month) : "Ohne Datum", kind: "setting" }),
    row({ title: "Ziel", value: eurWhole(goal.target), kind: "setting" }),
  ], { cls: "kt-facts", footer: own ? "Das Geld liegt auf keinem Konto in Kassensturz. Was du schon zurückgelegt hast, trägst du selbst ein." : undefined });
}

function actionsBlock(goal) {
  const manual = !goal.account_id;
  const done = goal.status === "done";
  return html`<div class="kt-actions">
    ${manual && !goal.archived ? html`<button type="button" class="btn block" data-kt-amount>Gesparten Betrag eintragen</button>` : ""}
    ${goal.archived ? html`<button type="button" class="btn block" data-kt-unarchive>Zurückholen</button>`
      : done ? html`<button type="button" class="btn block" data-kt-archive>Archivieren</button>` : ""}
    <button type="button" class="btn plain" data-kt-edit>Bearbeiten</button>
    <button type="button" class="btn danger" data-kt-delete>Sparziel löschen</button>
  </div>`;
}

async function renderDetail(view, route, app) {
  mount(view, skeleton("hero"));
  view.classList.add("kt-detail");
  const back = route.parent || { label: "Konten", href: "#/konten" };
  const id = Number(route.params.id);
  let goals;
  try {
    // The whole list (archived too): a goal that was deleted meanwhile is simply not in it.
    goals = await api.get("/api/goals?archived=all");
  } catch (error) {
    if (error?.cancelled) return null;
    mount(view, html`${pageHeader({ title: "Sparziel", back })}${errorCard("Das Sparziel konnte nicht geladen werden.", error)}`);
    on(view, "click", "[data-retry]", () => app.refresh());
    return null;
  }
  const goal = list(goals).find((g) => g && idOk(g.id) && Number(g.id) === id && isCents(g.target) && g.target > 0);
  if (!goal) {
    mount(view, html`${pageHeader({ title: "Sparziel", back })}<div class="kt-empty not-found">${emptyState({
      icon: "target",
      title: "Sparziel nicht gefunden",
      text: "Vielleicht hast du es gelöscht. Deine Sparziele findest du unter Konten.",
      action: { label: "Zu den Konten", href: "#/konten" },
    })}</div>`);
    return null;
  }

  mount(view, html`
    ${pageHeader({ title: goal.name || "Sparziel", back })}
    <div class="kt-goal-top" aria-hidden="true">${avatar("", goalIcon(goal.icon), { size: 56 })}
      <p class="kt-goal-name">${goal.name || "Sparziel"}</p>
      ${goal.archived ? tag("neutral", "archiviert", "check") : ""}</div>
    <div class="kt-goal-hero">${heroFor(goal)}</div>
    ${factsGroup(goal)}
    ${actionsBlock(goal)}`);
  placeMeter(view, goal);

  const patch = (body) => api.patch(`/api/goals/${Number(goal.id)}`, body);
  on(view, "click", "[data-kt-amount]", () => openSavedSheet(goal, {
    onSaved: () => {
      toast("Betrag gesichert.");
      app.refresh();
    },
  }));
  on(view, "click", "[data-kt-edit]", () => openGoalSheet(goal, {
    onSaved: () => {
      toast("Sparziel gesichert.");
      app.refresh();
    },
  }));
  on(view, "click", "[data-kt-archive]", (_e, button) => busy(button, async () => {
    try {
      await patch({ archived: true });
    } catch (error) {
      if (!error?.cancelled) showError(error);
      return;
    }
    toast("Sparziel archiviert.", {
      action: {
        label: "Rückgängig",
        onClick: () => patch({ archived: false }).then(() => app.refresh(), (error) => !error?.cancelled && showError(error)),
      },
    });
    app.navigate("#/konten");
  }));
  on(view, "click", "[data-kt-unarchive]", (_e, button) => busy(button, async () => {
    try {
      await patch({ archived: false });
    } catch (error) {
      if (!error?.cancelled) showError(error);
      return;
    }
    toast("Sparziel ist wieder da.");
    app.refresh();
  }));
  on(view, "click", "[data-kt-delete]", async (_e, button) => {
    const yes = await actionSheet({
      title: "Sparziel löschen?",
      message: "Nur das Ziel verschwindet. Dein Geld bleibt, wo es ist.",
      actions: [{ label: "Sparziel löschen", value: true, danger: true }],
    });
    if (yes !== true) return;
    try {
      await busy(button, () => api.del(`/api/goals/${Number(goal.id)}`));
    } catch (error) {
      if (!error?.cancelled) showError(error);
      return;
    }
    toast("Sparziel gelöscht.");
    app.navigate("#/konten", { replace: true });
  });
  return null;
}

// ---------------------------------------------------------------------------- render

export async function render(view, route, app) {
  if (route.params?.id && idOk(route.params.id)) return renderDetail(view, route, app);
  // #/konten/ziel/neu: the Konten page, then the new-goal sheet on top (§2.3).
  const result = await renderKonten(view, route, app);
  const onRoute = () => /^#\/konten\/ziel\/neu(\?|$)/.test(location.hash);
  setTimeout(() => {
    // Only while this page is still the one being shown (a quick second navigation removes it).
    if (!view.isConnected || !onRoute()) return;
    openGoalSheet(null, {
      onSaved: () => toast("Sparziel angelegt."),
      // Saved or cancelled: the address goes back to the Konten page, without a new history entry.
      onClose: () => {
        if (onRoute()) app.navigate("#/konten", { replace: true });
      },
    });
  }, 0);
  return result;
}
