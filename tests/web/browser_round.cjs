// Browser test of the second review round (web items W01–W23), in Chromium with the server's real CSP.
// Started by tests/test_web_shell.py:
//   node tests/web/browser_round.cjs <port> <password>
// Prints one JSON object {checks: {name: true|"reason"}, csp: [...], errors: [...]} and exits 0.
//
// Where the demo household lacks a state (a late salary, a minimum term), the test rewrites one API answer
// in the browser (page.route) or sets it through the API, and checks what the page makes of it.
const { chromium } = require("playwright");

const [port, password] = process.argv.slice(2);
const base = `http://localhost:${port}`;
const checks = {};
const csp = [];
const errors = [];

/** No-break spaces as plain spaces, for comparing texts. */
const norm = (value) => JSON.parse(JSON.stringify(value ?? null).replace(/ /g, " ").replace(/‑/g, "-"));

function check(name, ok, detail = "") {
  checks[name] = ok ? true : (typeof detail === "string" ? detail : JSON.stringify(detail)) || "nicht erfüllt";
}

const INIT = () => {
  window.__csp = [];
  document.addEventListener("securitypolicyviolation", (e) => window.__csp.push(`${e.violatedDirective} ${e.blockedURI}`));
  try {
    localStorage.setItem("ks-intro-seen", "1");
  } catch {
    /* ignore */
  }
};

const PHONE = { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true };

async function newPage(browser, options = {}) {
  const context = await browser.newContext({ ...PHONE, ...options });
  await context.addInitScript(INIT);
  const page = await context.newPage();
  page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
  page.on("console", (m) => {
    if (m.type() === "error" && !/Failed to load resource/.test(m.text())) errors.push(`console: ${m.text()}`);
  });
  return { context, page };
}

async function collectCsp(page) {
  csp.push(...(await page.evaluate(() => window.__csp || []).catch(() => [])));
}

/** The view shows `selector`, no transition runs. */
async function ready(page, hash, selector) {
  try {
    await page.waitForFunction((sel) => {
      const view = document.getElementById("view");
      return view && !view.classList.contains("is-pending") && !document.documentElement.dataset.nav && view.querySelector(sel);
    }, selector, { timeout: 15000 });
  } catch {
    const shown = await page.evaluate(() => (document.getElementById("view")?.innerText || document.body.innerText).slice(0, 300)).catch(() => "");
    throw new Error(`${hash}: ${selector} fehlt. Angezeigt: ${shown}`);
  }
  await page.waitForTimeout(250);
}

let loads = 0;
/** A fresh start of the app on `hash` (new modules, new answers). */
async function open(page, hash, selector) {
  loads += 1;
  await page.goto(`${base}/?r=${loads}${hash}`);
  await ready(page, hash, selector);
}

/** A navigation inside the running app (same modules). */
async function go(page, hash, selector) {
  await page.evaluate((h) => {
    location.hash = h;
  }, hash);
  await ready(page, hash, selector);
}

/** Rewrite the JSON of GET answers whose path is `path` (exact, query ignored). */
async function rewrite(page, path, edit) {
  const matcher = (url) => new URL(url).pathname === path;
  const handler = async (route) => {
    if (route.request().method() !== "GET") return route.continue();
    const response = await route.fetch();
    const json = await response.json();
    const out = (await edit(json)) ?? json;
    return route.fulfill({ response, json: out });
  };
  await page.route(matcher, handler);
  return () => page.unroute(matcher, handler);
}

const api = (page, method, path, body) => page.evaluate(async ({ method, path, body }) => {
  const r = await fetch(path, {
    method, credentials: "same-origin",
    headers: { "X-Kassensturz": "1", ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  return { status: r.status, json: await r.json().catch(() => null) };
}, { method, path, body });

/** Local ISO date `days` from today. */
const isoIn = (page, days) => page.evaluate((n) => {
  const d = new Date();
  d.setDate(d.getDate() + n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}, days);

/** Everything a person or a screen reader gets from #view: visible text plus every aria-label. */
const viewWords = (page) => page.evaluate(() => {
  const view = document.getElementById("view");
  return `${view.innerText} ${[...view.querySelectorAll("[aria-label]")].map((el) => el.getAttribute("aria-label")).join(" ")}`;
}).then(norm);

const heroOf = (page) => page.evaluate(() => {
  const view = document.getElementById("view");
  const hero = view.querySelector(".hero");
  return {
    label: hero?.querySelector(".hero-label")?.textContent.replace(/\s+/g, " ").trim(),
    value: hero?.querySelector(".hero-value [aria-hidden=true]")?.textContent.replace(/\s+/g, " ").trim(),
    word: hero?.querySelector(".hero-status .status-word")?.textContent.trim(),
    extra: hero?.querySelector(".hero-status .status-extra")?.textContent.trim() || "",
    dot: hero?.querySelector(".hero-status .status-dot")?.className || "",
    explain: hero?.querySelector(".hero-explain")?.textContent.replace(/\s+/g, " ").trim() || "",
  };
}).then(norm);

const digits = (text) => String(text || "").replace(/[^\d−-]/g, "").replace("−", "-");

(async () => {
  const browser = await chromium.launch();
  try {
    const { context, page } = await newPage(browser);

    // ------------------------------------------------------------------ W11: the login screen
    await page.goto(`${base}/#/start`);
    await page.waitForSelector("form[data-auth]");
    const login = await page.evaluate(() => {
      const eye = document.querySelector("[data-eye]");
      const before = { label: eye?.getAttribute("aria-label"), pressed: eye?.getAttribute("aria-pressed") };
      eye?.click();
      const after = { label: eye?.getAttribute("aria-label"), pressed: eye?.getAttribute("aria-pressed") };
      eye?.click();
      return {
        main: Boolean(document.querySelector("main form[data-auth]")),
        described: document.querySelector("form[data-auth] input[name=password]")?.getAttribute("aria-describedby") || "",
        error: document.getElementById("auth-error")?.getAttribute("role") || "",
        before, after,
      };
    });
    check("login_in_main_with_error_described", login.main && login.described.split(" ").includes("auth-error") && login.error === "alert", login);
    check("login_eye_keeps_its_name", login.before.label === "Passwort anzeigen" && login.after.label === "Passwort anzeigen"
      && login.before.pressed === "false" && login.after.pressed === "true", login);
    await page.fill("form[data-auth] input[name=password]", password);
    await page.click("form[data-auth] button[type=submit]");
    await ready(page, "#/start", ".hero");

    // ------------------------------------------------------------------ W11: toast host, busy, headings, segmented
    const shell = await page.evaluate(async () => {
      const dom = await import("/lib/dom.js");
      const host = document.querySelector(".toast-host[role=status]");
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = "Speichern";
      document.getElementById("view").append(button);
      button.focus();
      let during = null;
      let clicks = 0;
      button.addEventListener("click", () => {
        clicks += 1;
      });
      await dom.busy(button, async () => {
        button.click();
        during = { active: document.activeElement === button, disabled: button.disabled, aria: button.getAttribute("aria-disabled") };
        await new Promise((resolve) => setTimeout(resolve, 50));
      });
      const after = { active: document.activeElement === button, aria: button.getAttribute("aria-disabled") };
      button.remove();
      dom.toast("Fehler beim Test", { error: true });
      const alert = document.querySelector(".toast-host .toast.error")?.getAttribute("role");
      return { host: Boolean(host), during, after, clicks, alert };
    });
    check("toast_host_ready_at_start", shell.host, shell);
    check("busy_keeps_the_focus", shell.during?.active && !shell.during.disabled && shell.during.aria === "true" && shell.after.active
      && shell.after.aria === null && shell.clicks === 0, shell);
    check("error_toast_is_an_alert", shell.alert === "alert", shell);

    // ------------------------------------------------------------------ W01: the salary is late
    const expected = await isoIn(page, -3);
    let unroute = await rewrite(page, "/api/overview", (json) => {
      if (json.forecast) json.forecast.salary_late = { expected };
    });
    await open(page, "#/start", ".hero");
    const lateStart = await heroOf(page);
    const lateStartWords = await viewWords(page);
    check("salary_late_start", lateStart.label === "Noch frei – dein Gehalt ist noch nicht da" && lateStart.word === "Gehalt noch nicht da"
      && /warning/.test(lateStart.dot) && /^Erwartet war es am \d{1,2}\. [A-ZÄÖÜ][a-zäöü]+\.? Kassensturz rechnet bis dahin mit der nächsten Woche\./.test(lateStart.explain)
      && !/Gehalt am \d|bis zum Gehalt am/.test(lateStartWords) && !/\.\./.test(lateStart.explain), { lateStart, words: lateStartWords.slice(0, 400) });
    await go(page, "#/start/prognose", ".hero");
    const lateProg = await heroOf(page);
    const lateProgWords = await viewWords(page);
    check("salary_late_prognose", /dein Gehalt ist noch nicht da$/.test(lateProg.label) && lateProg.word === "Gehalt noch nicht da"
      && /warning/.test(lateProg.dot) && /Erwartet war es am /.test(lateProg.explain) && !/Gehalt am \d|bis zum Gehalt am/.test(lateProgWords),
    { lateProg, words: lateProgWords.slice(0, 400) });
    await unroute();

    // ------------------------------------------------------------------ W01, W15, W16: Übersicht without a late salary
    await open(page, "#/start", ".hero");
    const start = await heroOf(page);
    check("salary_on_time_unchanged", /^Noch frei bis zum Gehalt am \d/.test(start.label) && start.word !== "Gehalt noch nicht da", start);
    check("start_hero_per_day", /^du kannst (etwa [\d.]+ € pro Tag|heute noch [\d.]+ €) ausgeben$/.test(start.extra.replace(/^·\s*/, "")), start);
    const sharedAccounts = await api(page, "GET", "/api/overview");
    const sharedLiquid = (sharedAccounts.json?.liquid?.accounts || []).filter((a) => Number(a.shared) === 1);
    // D17 (round 3): a sentence of its own, „Das Gemeinschaftskonto (3.128 €) zählt mit."
    check("start_hero_names_the_shared_account", sharedLiquid.length ? /Das Gemeinschaftskonto \([\d.]+ €\) zählt mit\./.test(start.explain) : !/Gemeinschaftskont/.test(start.explain),
      { explain: start.explain, shared: sharedLiquid.length });
    const compact = await page.evaluate(() => {
      const card = document.querySelector("#view .st-forecast");
      return {
        areas: card ? card.querySelectorAll("svg path.area").length : -1,
        svgHidden: card ? [...card.querySelectorAll("svg")].every((svg) => svg.getAttribute("aria-hidden") === "true") : false,
        caption: card?.querySelector(".chart-captions")?.textContent.replace(/\s+/g, " ").trim() || "",
        names: [...document.querySelectorAll("#view [aria-label]")].map((el) => el.getAttribute("aria-label")).filter((t) => /Antippen/.test(t)),
      };
    }).then(norm);
    check("compact_line_without_area", compact.areas === 0 && compact.svgHidden, compact);
    check("compact_line_caption_has_the_amount", /^Tiefster Stand [\d.]+ € (am \d{1,2}\. \S+|heute|morgen)/.test(compact.caption) && !/\.\./.test(compact.caption), compact);
    check("compact_line_without_tap_hint", compact.names.length === 0, compact);
    const setup = await page.evaluate(() => [...document.querySelectorAll("#view .st-setup .meta")].map((m) => m.textContent.trim())).then(norm);
    check("setup_salary_question", setup.length === 0 || setup.some((m) => /^[\d.]+ € um den \d{1,2}\. – ist das dein Gehalt\?$/.test(m) || m === "Erledigt" || m === "Noch kein Gehalt erkannt."), setup);
    const weekLink = await page.evaluate(() => document.querySelector("#view .section-link[href='#/start/prognose']")?.getAttribute("aria-label") || "");
    check("week_link_is_specific", weekLink === "Alle Zahlungen der nächsten 7 Tage", weekLink);
    const rowMeters = await page.evaluate(() => [...document.querySelectorAll("#view .st-budget .meter, #view .st-goal .meter")].map((m) => m.getAttribute("aria-hidden")));
    check("row_meters_are_pictures", rowMeters.every((value) => value === "true"), rowMeters);
    // „So rechnet Kassensturz": the pace and what is left at the end, the foot right under the content
    await page.click("#view [data-action=explain]");
    await page.waitForSelector(".overlay .sheet .group.calc");
    await page.waitForTimeout(400);
    const calc = await page.evaluate(() => {
      const sheetEl = document.querySelector(".overlay .sheet");
      const body = sheetEl.querySelector(".sheet-body") || sheetEl;
      return { text: sheetEl.innerText.replace(/\s+/g, " "), detent: sheetEl.className, gap: body.scrollHeight - body.clientHeight };
    }).then(norm);
    check("calc_sheet_pace_and_rest", /so wie bisher: etwa [\d.]+ € pro Tag\. Dann bleiben am \d{1,2}\. \S+ etwa [\d.]+ €\./.test(calc.text), calc.text.slice(-400));
    await page.keyboard.press("Escape");
    await page.waitForTimeout(500);

    // ------------------------------------------------------------------ W16: Prognose hero and table end in the same number
    await go(page, "#/start/prognose", ".group.calc");
    const prog = await page.evaluate(() => {
      const rows = [...document.querySelectorAll("#view .group.calc .form-row")];
      const last = rows[rows.length - 1];
      return {
        label: document.querySelector("#view .hero .hero-label")?.textContent.trim(),
        value: document.querySelector("#view .hero .hero-value [aria-hidden=true]")?.textContent.trim(),
        lastLabel: last?.querySelector(".label")?.textContent.trim(),
        lastAmount: last?.querySelector(".amount")?.textContent.trim(),
        usual: rows.map((r) => r.querySelector(".label")?.textContent.trim()).find((t) => /^Übliche Ausgaben/.test(t || "")) || "",
        svgs: [...document.querySelectorAll("#view .chart svg")].map((svg) => svg.getAttribute("aria-hidden")),
        seg: (() => {
          const seg = document.querySelector("#view [data-seg=pg-range]");
          return { role: seg?.getAttribute("role"), radios: seg ? [...seg.querySelectorAll("[role=radio]")].map((b) => b.getAttribute("aria-checked")) : [] };
        })(),
      };
    }).then(norm);
    check("prognose_hero_equals_table_end", prog.label === "Voraussichtlich übrig bis zum Gehalt" && /^Voraussichtlich übrig am /.test(prog.lastLabel || "")
      && digits(prog.value) === digits(prog.lastAmount) && /^Übliche Ausgaben bis zum Gehalt \(etwa [\d.]+ € pro Tag\)(Ohne einmalige große Ausgaben \([\d.]+ €\))?$/.test(prog.usual), prog);
    check("prognose_chart_svg_hidden", prog.svgs.length > 0 && prog.svgs.every((v) => v === "true"), prog);
    check("segmented_choice_is_a_radiogroup", prog.seg.role === "radiogroup" && prog.seg.radios.length === 3 && prog.seg.radios.filter((v) => v === "true").length === 1, prog);
    // arrow keys move the choice
    await page.focus("#view [data-seg=pg-range] [role=radio][aria-checked=true]");
    await page.keyboard.press("ArrowRight");
    await page.waitForTimeout(300);
    const moved = await page.evaluate(() => ({
      checked: document.querySelector("#view [data-seg=pg-range] [aria-checked=true]")?.textContent.trim(),
      focus: document.activeElement?.textContent.trim(),
    }));
    check("segmented_arrow_moves_the_choice", moved.checked === "120 Tage" && moved.focus === "120 Tage", moved);
    // W09: the back bar gets its material as soon as anything scrolls under it
    await page.evaluate(() => window.scrollTo(0, 20));
    await page.waitForTimeout(300);
    const bar = await page.evaluate(() => document.querySelector(".navbar.detail")?.classList.contains("is-scrolled"));
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.waitForTimeout(300);
    const barTop = await page.evaluate(() => document.querySelector(".navbar.detail")?.classList.contains("is-scrolled"));
    check("detail_bar_material_when_scrolled", bar === true && barTop === false, { bar, barTop });

    // ------------------------------------------------------------------ W15, W17: helpers
    const helpers = norm(await page.evaluate(async () => {
      const charts = await import("/lib/charts.js");
      const format = await import("/lib/format.js");
      const shared = await import("/lib/shared.js");
      const year = new Date().getFullYear();
      return {
        period: charts.sentence("Gehalt am 2. Jan."),
        plain: charts.sentence("Verlauf deiner Alltagskonten"),
        nbsp: format.dateShortDE(`${year}-12-02`),
        nbspYear: format.dateShortDE(`${year - 1}-12-02`),
        refund: shared.budgetWords({ available: 10000, spent: -6000 }),
        usedUp: shared.budgetWords({ available: 0, spent: 0, carry: -5000 }),
        normal: shared.budgetWords({ available: 29000, spent: 16800 }),
      };
    }).then((v) => JSON.parse(JSON.stringify(v).replace(/ /g, "<NB>"))));
    check("sentence_strips_a_trailing_period", helpers.period === "Gehalt am 2. Jan." && helpers.plain === "Verlauf deiner Alltagskonten.", helpers);
    check("dates_keep_together", helpers.nbsp === "2.<NB>Dez." && /^2\.<NB>Dez\.<NB>\d{4}$/.test(helpers.nbspYear), helpers);
    check("budget_refund_capped", /^noch 100<NB>€ übrig$/.test(helpers.refund.leftText) && /60<NB>€ erstattet/.test(helpers.refund.meta), helpers.refund);
    check("budget_used_up_by_carry", helpers.usedUp.ofText === "Durch die Vormonate schon aufgebraucht" && !/von 0/.test(helpers.usedUp.meta), helpers.usedUp);
    check("budget_words_one_layout", /^noch 122<NB>€ übrig · 168 von 290<NB>€$/.test(helpers.normal.meta), helpers.normal);

    // ------------------------------------------------------------------ W06: Mitteilungen after a new login
    // checkPushSubscription() answered "removed" while the browser still allows Mitteilungen (app.js marks it)
    await page.evaluate(async () => {
      Object.defineProperty(Notification, "permission", { get: () => "granted", configurable: true });
      (await import("/lib/push.js")).markPushRemoved();
    });
    await go(page, "#/buchungen", ".bk-search");
    await go(page, "#/start", ".hero");
    const notice = await page.evaluate(() => {
      const el = document.querySelector("#view .st-push-notice");
      const first = document.querySelector("#view .st-grid");
      return {
        text: el?.textContent.replace(/\s+/g, " ").trim() || "",
        button: el?.querySelector("[data-push-again]")?.textContent.trim() || "",
        above: Boolean(el && first && el.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING),
      };
    });
    check("push_reenable_notice_on_start", /^Mitteilungen sind nach der neuen Anmeldung aus/.test(notice.text) && notice.button === "Wieder einschalten" && notice.above, notice);
    await go(page, "#/einstellungen/mitteilungen", ".ms-push-again, .group");
    const msNotice = await page.evaluate(() => ({
      notice: document.querySelector("#view .ms-push-again")?.textContent.replace(/\s+/g, " ").trim() || "",
      heads: [...document.querySelectorAll("#view .group-head")].map((h) => h.textContent.trim()),
    }));
    check("push_reenable_notice_on_mitteilungen", /^Mitteilungen sind nach der neuen Anmeldung aus/.test(msNotice.notice), msNotice);
    check("mitteilungen_groups", msNotice.heads.includes("Immer an") && msNotice.heads.includes("Rückblicke & Ziele") && !msNotice.heads.includes("Rückblicke"), msNotice);

    // ------------------------------------------------------------------ W07: inputs never below 16 px (no zoom on focus)
    await go(page, "#/buchungen", ".bk-search");
    const inputs = await page.evaluate(async () => {
      const out = {};
      for (const size of ["14px", "15px", "16px"]) {
        document.documentElement.style.fontSize = size;
        await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        out[size] = [...document.querySelectorAll("input, select, textarea")].map((el) => parseFloat(getComputedStyle(el).fontSize)).filter((px) => px < 16);
      }
      document.documentElement.style.fontSize = "";
      const viewport = document.querySelector("meta[name=viewport]")?.content || "";
      return { out, viewport };
    });
    check("inputs_at_least_16px", Object.values(inputs.out).every((small) => small.length === 0) && !/maximum-scale/.test(inputs.viewport), inputs);
    // W22: segmented control, filter button with its badge, a hidden „Abbrechen", lazy day groups
    const list = await page.evaluate(() => {
      const seg = document.querySelector("#view .bk-controls .segmented");
      const cancel = document.querySelector("#view .search-cancel");
      const day = document.querySelector("#view .bk-day");
      return {
        role: seg?.getAttribute("role"),
        labels: seg ? [...seg.querySelectorAll("[role=radio]")].map((b) => b.textContent.trim()) : [],
        filter: document.querySelector("#view [data-bk-filter]")?.getAttribute("aria-label"),
        cancel: cancel ? { visibility: getComputedStyle(cancel).visibility, tab: cancel.getAttribute("tabindex") } : null,
        lazy: day ? getComputedStyle(day).contentVisibility : null,
      };
    });
    check("buchungen_segmented_and_filter_button", list.role === "radiogroup" && list.labels.join("|") === "Alle|Ausgaben|Einnahmen" && list.filter === "Filter", list);
    check("buchungen_cancel_hidden_while_collapsed", !list.cancel || list.cancel.visibility === "hidden" || list.cancel.tab === "-1", list);
    check("buchungen_day_groups_lazy", list.lazy === "auto", list);
    // W17: the new-booking date row reads German whatever the phone's language
    await page.locator("#view [data-action=bk-add]").filter({ visible: true }).first().click();
    await page.waitForSelector(".overlay .sheet .date-field");
    const dateRow = await page.evaluate(() => {
      const field = document.querySelector(".overlay .sheet .date-field");
      return { text: field?.querySelector(".date-text")?.textContent || "", native: Boolean(field?.querySelector("input[type=date].date-native")) };
    });
    check("date_row_in_german", /^\d{1,2}\. [A-ZÄÖÜ][a-zäöü]+\.?( \d{4})?$/.test(dateRow.text) && dateRow.native, dateRow);
    await page.keyboard.press("Escape");
    await page.waitForTimeout(500);

    // ------------------------------------------------------------------ W13: large text stacks rows
    const large = await page.evaluate(async () => {
      document.documentElement.style.fontSize = "28px";
      await new Promise((resolve) => setTimeout(resolve, 200));
      const on = document.documentElement.classList.contains("large-text");
      document.documentElement.style.fontSize = "";
      await new Promise((resolve) => setTimeout(resolve, 200));
      return { on, off: !document.documentElement.classList.contains("large-text") };
    });
    check("large_text_class_follows_the_size", large.on && large.off, large);

    // ------------------------------------------------------------------ W18: Ausgaben
    await go(page, "#/ausgaben", ".hero");
    const ausgaben = await viewWords(page);
    check("ausgaben_groesste_haendler", /Größte Händler/.test(ausgaben) && !/Häufigste Händler/.test(ausgaben), ausgaben.slice(0, 300));

    // ------------------------------------------------------------------ W12: Budgets names start with the visible words
    await go(page, "#/ausgaben/budgets", ".hero");
    const budgetNames = await page.evaluate(() => [...document.querySelectorAll("#view button, #view a")]
      .filter((el) => el.getAttribute("aria-label"))
      .map((el) => ({ label: el.getAttribute("aria-label"), visible: el.innerText.replace(/\s+/g, " ").trim().split(" ")[0] || "" }))).then(norm);
    // WCAG 2.5.3: the name contains the visible words; the budget rows and „Als Budget" start with them
    const mismatch = budgetNames.filter((n) => n.visible && /[A-Za-zÄÖÜäöü]/.test(n.visible) && !n.label.toLowerCase().includes(n.visible.toLowerCase()));
    const adopt = await page.evaluate(() => [...document.querySelectorAll("#view [data-action=bu-adopt], #view .bu-row")]
      .map((el) => ({ label: el.getAttribute("aria-label") || "", title: (el.querySelector(".title")?.textContent || el.textContent).replace(/\s+/g, " ").trim() }))).then(norm);
    mismatch.push(...adopt.filter((n) => n.label && !n.label.startsWith(n.title.split(" ")[0])));
    check("budgets_names_start_with_visible_words", mismatch.length === 0, mismatch);

    // ------------------------------------------------------------------ W12, W20: Konten
    await go(page, "#/konten", ".wallet-strip, .group");
    const konten = await page.evaluate(() => ({
      strips: [...document.querySelectorAll("#view .wallet-strip")].map((a) => ({ parent: a.parentElement?.getAttribute("role"), own: a.getAttribute("role") })),
      list: document.querySelector("#view .wallet-strip")?.closest("[role=list]") ? true : false,
      text: document.getElementById("view").innerText.replace(/\s+/g, " "),
      newGoal: document.querySelector("#view [data-goal-new].kt-new")?.getAttribute("aria-label") || "",
    }));
    check("wallet_strips_are_list_items_and_links", konten.strips.length > 0 && konten.list && konten.strips.every((s) => s.parent === "listitem" && s.own === null), konten.strips);
    check("notgroschen_foot", /Der Notgroschen zeigt, wie viele Monate deine Alltagskonten und Rücklagen deine üblichen Ausgaben decken\./.test(konten.text), konten.text.slice(-600));
    check("new_goal_name_starts_visible", !konten.newGoal || /^Neu\b/.test(konten.newGoal), konten.newGoal);
    // W12: a failed submit puts the focus on the first invalid field
    await page.click("#view [data-goal-new].kt-new");
    await page.waitForSelector(".overlay .sheet input[name=name]");
    await page.waitForTimeout(400);
    await page.click(".overlay .sheet .sheet-trail button");
    await page.waitForTimeout(300);
    const invalid = await page.evaluate(() => ({ name: document.activeElement?.name || document.activeElement?.tagName, invalid: document.activeElement?.getAttribute("aria-invalid") }));
    check("failed_submit_focuses_the_first_invalid_field", invalid.name === "name" && invalid.invalid === "true", invalid);
    await page.keyboard.press("Escape");
    await page.waitForTimeout(400);
    const discard = page.getByRole("button", { name: "Verwerfen" });
    if (await discard.count()) await discard.click();
    await page.waitForTimeout(300);
    const accounts = await api(page, "GET", "/api/accounts");
    const accountList = Array.isArray(accounts.json) ? accounts.json : accounts.json?.items || [];
    const giro = accountList.find((a) => a.type === "giro") || accountList[0];
    await go(page, `#/konten/${giro.id}`, "input[name=shared]");
    const art = await page.evaluate(() => {
      const input = document.querySelector("#view input[name=shared]");
      const heads = [...document.querySelectorAll("#view .group-head")].filter((h) => h.compareDocumentPosition(input) & Node.DOCUMENT_POSITION_FOLLOWING);
      const flags = document.querySelector("#view input[name=include_liquid]");
      const flagHeads = [...document.querySelectorAll("#view .group-head")].filter((h) => h.compareDocumentPosition(flags) & Node.DOCUMENT_POSITION_FOLLOWING);
      return {
        shared: heads[heads.length - 1]?.textContent.trim(),
        flags: flagHeads[flagHeads.length - 1]?.textContent.trim(),
        heading: heads[heads.length - 1]?.getAttribute("role"),
        balance: document.querySelector("#view .wc-balance")?.getAttribute("aria-label"),
        spoken: document.querySelector("#view .wc-balance .sr-only")?.textContent || "",
      };
    });
    check("konto_shared_switch_in_art", art.shared === "Art" && art.flags === "Zählt zu" && art.heading === "heading", art);
    check("konto_balance_spoken_by_text", art.balance === null && /^Kontostand /.test(art.spoken), art);

    // ------------------------------------------------------------------ W02, W19: Verträge
    const contracts = await api(page, "GET", "/api/contracts");
    const target = (contracts.json?.items || []).find((c) => c.direction === "out" && c.status === "active" && !c.user_state && c.category_kind !== "neutral");
    const future = await isoIn(page, 200);
    const patchFuture = await api(page, "PATCH", `/api/contracts/${target.id}`, { notice_kind: "min_term", term_end: future });
    await go(page, `#/vertraege/${target.id}`, "[data-vt-notice]");
    const readNotice = () => page.evaluate(() => ({
      checked: document.querySelector("#view input[name^=vt-preset]:checked")?.value,
      label: document.querySelector("#view [data-vt-term-label]")?.textContent.trim(),
      computed: document.querySelector("#view [data-vt-computed]:not([hidden]) .title")?.textContent.replace(/\s+/g, " ").trim(),
      foot: document.querySelector("#view [data-vt-notice-foot]:not([hidden])")?.textContent.trim(),
      presets: [...document.querySelectorAll("#view input[name^=vt-preset]")].map((i) => i.closest("label")?.textContent.trim()),
    })).then(norm);
    const minFuture = await readNotice();
    const past = await isoIn(page, -40);
    const patchPast = await api(page, "PATCH", `/api/contracts/${target.id}`, { notice_kind: "min_term", term_end: past });
    await go(page, "#/vertraege", ".segmented");
    await go(page, `#/vertraege/${target.id}`, "[data-vt-notice]");
    const minPast = await readNotice();
    check("minterm_preset_offered", minFuture.presets.includes("Mindestlaufzeit, danach monatlich"), minFuture);
    check("minterm_future_shows_the_date", patchFuture.status === 200 && minFuture.checked === "minterm" && minFuture.label === "Mindestlaufzeit bis"
      && /^Kündigen bis \d{1,2}\. /.test(minFuture.computed || "") && /^Seit März 2022 gilt das für die meisten neuen Verträge/.test(minFuture.foot || ""), { patchFuture, minFuture });
    check("minterm_past_is_monthly", patchPast.status === 200 && minPast.checked === "minterm" && minPast.computed === "Kündigen: jederzeit, mit 1 Monat Frist", { patchPast, minPast });
    // the letter grows inside the sheet (no inner scroll box)
    const letterButton = await page.$("#view [data-action=vt-letter]");
    if (letterButton) {
      await letterButton.click();
      await page.waitForSelector(".overlay .sheet .vt-preview");
      await page.waitForTimeout(400);
      const preview = await page.evaluate(() => {
        const el = document.querySelector(".overlay .sheet .vt-preview");
        const style = getComputedStyle(el);
        return { overflowY: style.overflowY, maxHeight: style.maxHeight, inner: el.scrollHeight - el.clientHeight };
      });
      check("letter_preview_without_inner_scroll", !["auto", "scroll"].includes(preview.overflowY) && preview.inner <= 1, preview);
      await page.keyboard.press("Escape");
      await page.waitForSelector(".overlay .sheet .vt-preview", { state: "detached", timeout: 5000 }).catch(() => {});
      await page.waitForTimeout(500);
      // W11: the sheet was opened inside busy(): the focus goes back to „Kündigungsschreiben"
      const back = await page.evaluate(() => document.activeElement?.dataset?.action || document.activeElement?.tagName);
      check("letter_sheet_returns_the_focus", back === "vt-letter", back);
    } else {
      check("letter_preview_without_inner_scroll", false, "kein Kündigungsschreiben-Knopf");
      check("letter_sheet_returns_the_focus", false, "kein Kündigungsschreiben-Knopf");
    }
    await api(page, "PATCH", `/api/contracts/${target.id}`, { notice_kind: "monthly" });
    await go(page, "#/vertraege", ".segmented");
    const reserve = await page.$("#view [data-action=vt-reserve]");
    if (reserve) {
      await reserve.click();
      await page.waitForSelector(".overlay .sheet .vt-reserve");
      const reserveText = await page.evaluate(() => document.querySelector(".overlay .sheet").innerText.replace(/\s+/g, " "));
      check("reserve_names_quarterly_payments", /Auch vierteljährliche und halbjährliche Zahlungen\./.test(reserveText), reserveText.slice(0, 300));
      await page.keyboard.press("Escape");
      await page.waitForTimeout(500);
    } else {
      check("reserve_names_quarterly_payments", false, "keine Rücklage-Zeile");
    }

    // ------------------------------------------------------------------ round 3, NEW-03: income is never „teurer"
    // A salary raise inside the last six payments, or the partial first month before the full salary (B01: 1.500 → 3.000 €),
    // is no price increase: the salary's payments carry no „teurer" tag. Netflix (a real increase) keeps it.
    const contractItems = contracts.json?.items || [];
    const salary = contractItems.find((c) => c.direction === "in" && c.is_salary) || contractItems.find((c) => c.direction === "in");
    const netflix = contractItems.find((c) => c.name === "Netflix")
      || contractItems.find((c) => c.direction === "out" && (c.price_history || []).some((p) => Math.abs(p.new) > Math.abs(p.old)));
    const payRows = () => page.evaluate(() => [...document.querySelectorAll("#view .vt-pay")].map((r) => ({
      text: r.innerText.replace(/\s+/g, " ").trim(),
      tag: Boolean(r.querySelector(".tag")),
    }))).then(norm);
    let raisedOn = null;
    const unraise = await rewrite(page, `/api/contracts/${salary?.id}`, (c) => {
      const dates = (c.bookings || []).map((b) => b.booking_date).sort();
      raisedOn = dates[dates.length - 3] || null;
      c.price_history = [
        { date: dates[0], old: 150000, new: 300000 },
        { date: raisedOn, old: 295000, new: 303850 },
      ];
      return c;
    });
    await open(page, `#/vertraege/${salary?.id}`, ".vt-payments");
    const salaryPays = await payRows();
    await unraise();
    await go(page, `#/vertraege/${netflix?.id}`, ".vt-payments");
    const netflixPays = await payRows();
    check("income_payments_never_teurer", Boolean(salary && raisedOn) && salaryPays.length >= 3
      && salaryPays.every((r) => !/teurer/.test(r.text) && !r.tag) && netflixPays.some((r) => /teurer/.test(r.text)),
    { salary: salary?.id, raisedOn, salaryPays, netflix: netflix?.id, netflixPays });

    // ------------------------------------------------------------------ W04: connect and CSV texts
    // the assistant opens by itself on #/konten/verbinden; ?bank= opens one bank's page
    const assistantText = async (hash) => {
      await go(page, "#/konten/verbindungen", ".large-title");
      await page.evaluate((h) => {
        location.hash = h;
      }, hash);
      await page.waitForSelector(".overlay .vb-assistant .group, .overlay .vb-assistant .vb-hero", { timeout: 15000 });
      await page.waitForTimeout(500);
      const words = norm(await page.evaluate(() => document.querySelector(".overlay .vb-assistant").innerText.replace(/\s+/g, " ")));
      await page.keyboard.press("Escape");
      await page.waitForSelector(".overlay .vb-assistant", { state: "detached", timeout: 5000 }).catch(() => {});
      await page.waitForTimeout(300);
      return words;
    };
    const verbinden = await assistantText("#/konten/verbinden");
    check("other_banks_by_csv", /Weitere Banken .*Per CSV-Datei aus dem Online-Banking – nur zum Lesen\./.test(verbinden) && !/Bank-Schnittstelle/.test(verbinden.split("Weitere Banken")[1] || ""),
      verbinden.slice(0, 600));
    const NO_ACCESS = "In der App lässt sich bewusst kein Bankzugang anlegen.";
    const dkb = await assistantText("#/konten/verbinden?bank=dkb");
    const ing = await assistantText("#/konten/verbinden?bank=ing");
    const tr = await assistantText("#/konten/verbinden?bank=traderepublic");
    check("assistant_sentence_only_with_the_bank_interface", dkb.includes(NO_ACCESS) && !ing.includes(NO_ACCESS) && !tr.includes(NO_ACCESS), { dkb: dkb.slice(0, 300), ing: ing.slice(0, 300) });
    check("trade_republic_export_path", /Profil → Kontoauszüge → Transaktionsexport/.test(tr), tr.slice(0, 400));
    // W04b: Kassensturz is the reader (never „ING liest Kassensturz …"); Trade Republic exports in its app. Round 3: the lead
    // no longer names the bank (sheet title and hero do; „Die Umsätze von Deutsche Bank" was wrong German), and the
    // first step inflects it („der Deutschen Bank").
    const sparkasse = await assistantText("#/konten/verbinden?bank=sparkasse");
    const deutsche = await assistantText("#/konten/verbinden?bank=deutschebank");
    const CSV_REST = "So gibst du nirgends deine Zugangsdaten ein.";
    const BANKING_LEAD = `Deine Umsätze holt Kassensturz aus einer CSV-Datei, die du im Online-Banking exportierst. ${CSV_REST}`;
    check("csv_lead_names_the_bank_as_the_source",
      ing.includes(BANKING_LEAD) && sparkasse.includes(BANKING_LEAD) && deutsche.includes(BANKING_LEAD)
      && tr.includes(`Deine Umsätze holt Kassensturz aus einer CSV-Datei, die du in der App exportierst. ${CSV_REST}`)
      && ![ing, sparkasse, tr, dkb, deutsche].some((t) => /liest Kassensturz|Die Umsätze von /.test(t)),
    { ing: ing.slice(0, 400), sparkasse: sparkasse.slice(0, 400), tr: tr.slice(0, 400), deutsche: deutsche.slice(0, 400) });
    check("csv_step_inflects_the_bank", deutsche.includes("Im Online-Banking der Deutschen Bank die Umsätze öffnen.")
      && !/der Deutsche Bank/.test(deutsche) && ing.includes("Im Online-Banking der ING die Umsätze öffnen.")
      && sparkasse.includes("Im Online-Banking der Sparkasse die Umsätze öffnen."), { deutsche: deutsche.slice(0, 500) });
    await go(page, "#/einstellungen/import", ".group");
    const guide = await page.$("#view [data-action=ms-guide]");
    if (guide) {
      await guide.click();
      await page.waitForSelector(".overlay .sheet");
      await page.waitForTimeout(300);
      const guideText = norm(await page.evaluate(() => document.querySelector(".overlay .sheet").innerText.replace(/\s+/g, " ")));
      check("csv_guide_names_the_tested_banks", /DKB, Trade Republic, ING, Sparkasse, comdirect, N26, Volksbank, Commerzbank, Postbank, Deutsche Bank und Consorsbank/.test(guideText)
        && /Prüfe nach dem Import die Beträge\./.test(guideText) && /Profil → Kontoauszüge → Transaktionsexport/.test(guideText)
        && !/Spalten erkennt Kassensturz selbst/.test(guideText), guideText.slice(0, 600));
      await page.keyboard.press("Escape");
      await page.waitForTimeout(500);
    } else {
      check("csv_guide_names_the_tested_banks", false, "kein Anleitungs-Knopf");
    }

    // ------------------------------------------------------------------ W21: Hilfe
    await go(page, "#/einstellungen/hilfe", ".group");
    const hilfe = await viewWords(page);
    check("hilfe_rules", /Blaue Schrift und blaue Knöpfe kannst du tippen\./.test(hilfe) && /Ein Pfeil › öffnet eine neue Seite\./.test(hilfe), hilfe.slice(0, 500));

    // ------------------------------------------------------------------ round 2, W11: names only where a role allows one
    // axe aria-prohibited-attr: a <p>, <div>, <span> … without a role may not carry aria-label(ledby); VoiceOver
    // reads such a label unreliably. Spoken amounts sit in a .sr-only span, the digits are aria-hidden.
    const plainNames = () => page.evaluate(() => {
      const PLAIN = new Set(["P", "DIV", "SPAN", "CODE", "STRONG", "EM", "B", "I", "SMALL", "DEL", "INS", "SUB", "SUP", "PRE"]);
      return [...document.querySelectorAll("[aria-label], [aria-labelledby]")].filter((el) => {
        const role = el.getAttribute("role");
        return (PLAIN.has(el.tagName) && !role) || ["presentation", "none", "generic", "paragraph"].includes(role);
      }).map((el) => `${location.hash} ${el.outerHTML.slice(0, 140)}`);
    });
    const depotList = await api(page, "GET", "/api/accounts");
    const depot = (Array.isArray(depotList.json) ? depotList.json : depotList.json?.items || []).find((a) => a.type === "depot");
    const named = [];
    for (const hash of ["#/start", "#/buchungen", "#/ausgaben", "#/ausgaben/budgets", "#/vertraege", `#/vertraege/${target.id}`, "#/konten",
      `#/konten/${depot?.id}`, "#/konten/verbindungen", "#/einstellungen", "#/einstellungen/sicherheit", "#/einstellungen/import"]) {
      await go(page, hash, "h1");
      named.push(...(await plainNames()));
    }
    check("no_name_on_plain_elements", named.length === 0, named.slice(0, 6));
    await go(page, `#/vertraege/${target.id}`, ".vt-amount");
    const readAmount = () => page.evaluate(() => {
      const p = document.querySelector("#view .vt-amount");
      return {
        label: p?.getAttribute("aria-label"),
        spoken: p?.querySelector(":scope > .sr-only")?.textContent || "",
        shown: p?.querySelector(":scope > [aria-hidden=true]")?.textContent || "",
        parts: [...(p?.childNodes || [])].filter((n) => n.nodeType === 1 || n.textContent.trim()).map((n) => n.className || n.getAttribute?.("aria-hidden") || "#text"),
      };
    }).then(norm);
    const amount = await readAmount();
    check("contract_amount_spoken_by_text", amount.label === null && /^(plus )?\d{1,3}(\.\d{3})*,\d\d Euro \S/.test(amount.spoken)
      && /^\+?\d{1,3}(\.\d{3})*,\d\d €$/.test(amount.shown) && amount.parts.length === 2 && amount.parts[0] === "sr-only", amount);
    // a variable amount: „≈" on screen, „etwa" for VoiceOver
    const unvary = await rewrite(page, `/api/contracts/${target.id}`, (c) => ({ ...c, variable: true }));
    await open(page, `#/vertraege/${target.id}`, ".vt-amount");
    const vague = await readAmount();
    await unvary();
    check("contract_variable_amount_spoken_as_etwa", vague.label === null && /^etwa (plus )?\d/.test(vague.spoken) && /^≈ /.test(vague.shown), vague);
    // the loading placeholders: a status with a spoken text, not a label on a <div>
    const skeletons = await page.evaluate(async () => {
      const dom = await import("/lib/dom.js");
      return ["list", "start", 3].map((kind) => {
        const host = document.createElement("div");
        dom.mount(host, dom.skeleton(kind));
        const el = host.firstElementChild;
        return { kind, role: el.getAttribute("role"), label: el.getAttribute("aria-label"), spoken: el.querySelector(".sr-only")?.textContent || "" };
      });
    });
    check("skeleton_is_a_status_with_text", skeletons.every((s) => s.role === "status" && s.label === null && s.spoken === "Wird geladen"), skeletons);

    // ------------------------------------------------------------------ round 2, W20: the depot gain line wraps after „·"
    // „↑ +1.338,06 € seit Kauf ·" / „+15,6 %": the dot ends the first part, the second line starts with the percent
    await go(page, `#/konten/${depot?.id}`, ".kt-position");
    const gainLines = () => page.evaluate(async () => {
      await new Promise((resolve) => setTimeout(resolve, 300));
      return [...document.querySelectorAll("#view .kt-position .kt-gain > span")].map((line) => {
        const pct = line.querySelector(".nowrap");
        const node = [...line.childNodes].find((n) => n.nodeType === 3 && n.textContent.includes("seit Kauf"));
        if (!pct || !node) return { missing: line.textContent };
        const at = (index) => {
          const range = document.createRange();
          range.setStart(node, index);
          range.setEnd(node, index + 1);
          return range.getClientRects()[0]?.top ?? NaN;
        };
        const kauf = at(node.textContent.indexOf("Kauf"));
        const dot = at(node.textContent.indexOf("·"));
        const pctTop = pct.getClientRects()[0]?.top ?? NaN;
        return { text: node.textContent, pct: pct.textContent, dotWithKauf: Math.abs(dot - kauf) < 2, wrapped: pctTop > dot + 2 };
      });
    }).then(norm);
    const gainDefault = await gainLines();
    await page.evaluate(() => {
      document.documentElement.style.fontSize = "28px";
    });
    const gainLarge = await gainLines();
    await page.evaluate(() => {
      document.documentElement.style.fontSize = "";
    });
    const gainOk = (lines) => lines.length > 0 && lines.every((l) => !l.missing && /seit Kauf · $/.test(l.text) && /^[+−-]?\d/.test(l.pct) && l.dotWithKauf);
    check("depot_gain_dot_ends_the_first_line", gainOk(gainDefault) && gainOk(gainLarge) && gainLarge.some((l) => l.wrapped), { gainDefault, gainLarge });

    // ------------------------------------------------------------------ round 2, W13b: large text on Sicherheit
    // „Abmelden" lines up under its text in a row without a lead icon; a Mac command gets its own line, „Kopieren" under it
    await go(page, "#/einstellungen/sicherheit", ".ms-session");
    const sicherheit = await page.evaluate(async () => {
      const shared = await import("/lib/shared.js");
      const dom = await import("/lib/dom.js");
      const view = document.getElementById("view");
      const probe = document.createElement("div");
      probe.dataset.probe = "1";
      dom.mount(probe, dom.html`<div class="group"><div class="item"><span class="icon-tile"></span><span class="body"><span class="title">Mit Symbol</span></span><button type="button" class="btn small">Knopf</button></div></div>${shared.commandBlock("kassensturz sicherung einrichten", { lead: "", help: false })}
        <div class="group" data-probe-values>${dom.row({ lead: dom.iconTile("clock"), title: "Symbol mit Wert", value: "5 Minuten", kind: "setting" })}
        ${dom.row({ lead: dom.iconTile("clock"), title: "Symbol mit Betrag", amount: 1234 })}
        ${dom.row({ lead: dom.avatar("food", "cart", { size: 29 }), title: "Kleines Bild mit Wert", value: "Eigene", kind: "setting" })}
        ${dom.row({ lead: dom.monogram("Ab"), title: "Großes Bild mit Wert", value: "Aus", kind: "setting" })}</div>`);
      view.append(probe);
      // NEW-02: where a stacked value (or amount) starts against its title; real Sicherheit rows plus the probe rows
      const textLeft = (el) => {
        const range = document.createRange();
        range.selectNodeContents(el);
        return Math.min(...[...range.getClientRects()].filter((q) => q.width > 0.5).map((q) => q.left));
      };
      const values = () => [...view.querySelectorAll(".item:not(.no-lead) > .value, .item:not(.no-lead):not(.date-lead) > .end")]
        .filter((v) => v.offsetWidth).map((v) => {
          const item = v.closest(".item");
          const title = item.querySelector(".title").getBoundingClientRect();
          return {
            title: item.querySelector(".title").textContent.trim(),
            lead: Math.round(item.firstElementChild.getBoundingClientRect().width),
            stacked: v.getBoundingClientRect().top >= title.bottom - 1,
            dx: Math.round(textLeft(v) - title.left),
          };
        });
      const measure = () => ({
        large: document.documentElement.classList.contains("large-text"),
        values: values(),
        sessions: [...view.querySelectorAll(".ms-session")].map((row) => Math.round(row.querySelector(".btn").getBoundingClientRect().left - row.querySelector(".title").getBoundingClientRect().left)),
        leadIndent: getComputedStyle(probe.querySelector(".item > .btn.small")).marginLeft,
        chips: [...view.querySelectorAll(".cmd-row")].filter((row) => row.offsetParent).map((row) => {
          const code = row.querySelector(".cmd-text").getBoundingClientRect();
          const copy = row.querySelector(".cmd-copy").getBoundingClientRect();
          return { below: copy.top >= code.bottom - 1, apart: copy.left >= code.right - 1 || copy.top >= code.bottom - 1, codeWidth: Math.round(code.width), rowWidth: row.clientWidth };
        }),
      });
      document.documentElement.style.fontSize = "28px";
      await new Promise((resolve) => setTimeout(resolve, 300));
      const large = measure();
      document.documentElement.style.fontSize = "";
      await new Promise((resolve) => setTimeout(resolve, 300));
      const normal = measure();
      probe.remove();
      return { large, normal };
    });
    const L = sicherheit.large;
    check("large_text_button_flush_without_lead", L.large && L.sessions.length > 0 && L.sessions.every((d) => Math.abs(d) <= 1) && L.leadIndent === "40px", sicherheit);
    check("large_text_command_on_its_own_line", L.chips.length > 0 && L.chips.every((c) => c.below && c.codeWidth >= c.rowWidth - 26)
      && !sicherheit.normal.large && sicherheit.normal.chips.every((c) => c.apart && !c.below), sicherheit);
    // round 3, NEW-02: behind a 29 px icon tile the stacked value starts at its title („Automatisch sperren" / „5 Minuten"),
    // as it does behind a 36 px avatar (no 7 px step)
    const realValues = L.values.filter((v) => !/^(Symbol|Kleines Bild|Großes Bild) mit /.test(v.title));
    check("large_text_value_flush_with_its_title", L.values.length >= 5 && realValues.length > 0 && L.values.every((v) => v.stacked && v.dx >= 0 && v.dx <= 1)
      && ["Symbol mit Wert", "Symbol mit Betrag", "Kleines Bild mit Wert", "Großes Bild mit Wert"].every((t) => L.values.some((v) => v.title === t)), L.values);

    // round 4: the Apple-Pay card pickers (a value with its chevron, laid out as a flex box) start under their title
    // once they stack, in a narrow row at about 150 % text as at large text, like every other settings row
    await go(page, "#/einstellungen/applepay", ".vb-pick");
    const pickers = await page.evaluate(async () => {
      const textLeft = (el) => {
        const range = document.createRange();
        range.selectNodeContents(el);
        return Math.min(...[...range.getClientRects()].filter((q) => q.width > 0.5).map((q) => q.left));
      };
      const rows = () => [...document.querySelectorAll("#view .vb-pick")].map((item) => {
        const value = item.querySelector(":scope > .value");
        const title = item.querySelector(".title");
        const box = title.getBoundingClientRect();
        return { title: title.textContent.trim(), stacked: value.getBoundingClientRect().top >= box.bottom - 1, dx: Math.round(textLeft(value) - box.left) };
      });
      const at = async (size) => {
        document.documentElement.style.fontSize = size;
        await new Promise((resolve) => setTimeout(resolve, 300));
        return { large: document.documentElement.classList.contains("large-text"), rows: rows() };
      };
      const result = { normal: await at(""), narrow: await at("24px"), large: await at("28px"), largest: await at("32px") };
      document.documentElement.style.fontSize = "";
      await new Promise((resolve) => setTimeout(resolve, 300));
      return result;
    }).then(norm);
    const flush = (state) => state.rows.length >= 2 && state.rows.every((r) => r.stacked && r.dx >= 0 && r.dx <= 1);
    check("applepay_picker_flush_with_its_title", !pickers.normal.large && pickers.normal.rows.length >= 2 && pickers.normal.rows.every((r) => !r.stacked)
      && !pickers.narrow.large && flush(pickers.narrow) && pickers.large.large && flush(pickers.large) && flush(pickers.largest)
      && pickers.normal.rows.some((r) => r.title === "Alle anderen Karten"), pickers);

    // ------------------------------------------------------------------ W23: the welcome example is a picture
    // showWelcome() settles only when the sheet closes: start it without waiting
    await page.evaluate(() => {
      import("/lib/onboarding.js").then((m) => {
        m.showWelcome({ replay: true });
      });
    });
    await page.waitForSelector(".overlay .sheet .welcome");
    await page.waitForTimeout(400);
    const welcome = await page.evaluate(() => {
      const card = document.querySelector(".overlay .sheet .card.example");
      return {
        hidden: card?.getAttribute("aria-hidden"),
        label: card?.querySelector(".hero-label")?.textContent.trim(),
        value: card?.querySelector(".hero-value [aria-hidden=true]")?.textContent.trim(),
        sr: [...document.querySelectorAll(".overlay .sheet .welcome > .sr-only")].map((p) => p.textContent.trim()),
      };
    }).then(norm);
    check("welcome_example_is_a_picture", welcome.hidden === "true" && welcome.label === "Noch frei bis zum Gehalt" && welcome.value === "1.000 €"
      && welcome.sr.includes("Beispiel: So zeigt Kassensturz, was bis zum Gehalt frei ist."), welcome);
    await page.keyboard.press("Escape");
    await page.waitForTimeout(500);

    await collectCsp(page);
    await context.close();

    // ------------------------------------------------------------------ W06: „denied" on the iPhone
    const iphone = await newPage(browser, {
      userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.6 Mobile/15E148 Safari/604.1",
    });
    await iphone.page.goto(`${base}/#/einstellungen/hilfe`);
    await iphone.page.waitForSelector("form[data-auth]");
    await iphone.page.fill("form[data-auth] input[name=password]", password);
    await iphone.page.click("form[data-auth] button[type=submit]");
    await ready(iphone.page, "#/einstellungen/hilfe", ".group");
    const denied = await iphone.page.evaluate(async () => (await import("/lib/push.js")).PUSH_HELP.denied);
    check("push_denied_names_the_iphone_settings", denied === "Mitteilungen sind für Kassensturz ausgeschaltet. Erlauben kannst du sie in den iPhone-Einstellungen: Mitteilungen › Kassensturz › Mitteilungen erlauben.", denied);
    await collectCsp(iphone.page);
    await iphone.context.close();
  } catch (error) {
    errors.push(`test: ${error.message}`);
  } finally {
    await browser.close();
  }
  process.stdout.write(JSON.stringify({ checks, csp, errors }));
})();
