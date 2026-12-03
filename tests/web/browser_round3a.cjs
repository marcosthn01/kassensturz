// Browser test of the third review round, web part A (shell, booking sheet and rows, Übersicht, Buchungen,
// Prognose, Ausgaben, Rückblick, Budgets, error states, the sample-data guard), in Chromium with the server's
// real CSP. Started by tests/test_web_shell.py:
//   node tests/web/browser_round3a.cjs <port> <password>
// Prints one JSON object {checks: {name: true|"reason"}, csp: [...], errors: [...]} and exits 0.
//
// Where the demo household lacks a state (a failing request, a reserve that has built up, a one-off purchase),
// the test rewrites one API answer in the browser (page.route) and checks what the page makes of it.
const { chromium } = require("playwright");

const [port, password] = process.argv.slice(2);
const base = `http://localhost:${port}`;
const checks = {};
const csp = [];
const errors = [];

/** No-break spaces and hyphens as plain characters, for comparing texts. */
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
const INIT_FIRST_VISIT = () => {
  window.__csp = [];
  document.addEventListener("securitypolicyviolation", (e) => window.__csp.push(`${e.violatedDirective} ${e.blockedURI}`));
};

const PHONE = { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true };
const DESKTOP = { viewport: { width: 1360, height: 900 }, isMobile: false, hasTouch: false };

async function newPage(browser, options = {}, init = INIT) {
  const context = await browser.newContext({ ...PHONE, ...options });
  await context.addInitScript(init);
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

async function login(page, hash = "#/start") {
  await page.goto(`${base}/${hash}`);
  await page.waitForSelector("form[data-auth]");
  await page.fill("form[data-auth] input[name=password]", password);
  await page.click("form[data-auth] button[type=submit]");
  await page.waitForSelector("#view:not(.is-pending)");
  await page.waitForTimeout(600);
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

const visibleToasts = (page) => page.evaluate(() => [...document.querySelectorAll(".toast:not(.is-out)")].map((t) => ({
  text: t.querySelector(".toast-text")?.textContent || "", action: t.querySelector(".toast-action")?.textContent || "",
}))).then(norm);

/** Open the booking sheet of `id` on the Buchungen page. */
async function openBooking(page, id) {
  await page.evaluate((tx) => {
    location.hash = `#/buchungen?tx=${tx}`;
  }, id);
  await page.waitForSelector("[data-tx-body] .sheet-hero", { timeout: 10000 });
  await page.waitForTimeout(500);
}

/** Remove the toasts that are still on screen, so the next step counts only its own. */
const clearToasts = (page) => page.evaluate(() => document.querySelectorAll(".toast").forEach((t) => t.remove()));

const closeSheets = async (page) => {
  for (let i = 0; i < 3 && (await page.$(".overlay")); i += 1) {
    await page.keyboard.press("Escape");
    await page.waitForTimeout(400);
  }
};

(async () => {
  const browser = await chromium.launch();
  try {
    let { context, page } = await newPage(browser);
    await login(page);

    // ------------------------------------------------------------------ helpers as units (in the browser)
    const units = await page.evaluate(async () => {
      const f = await import("/lib/format.js");
      const s = await import("/lib/shared.js");
      const p = await import("/pages/prognose.js");
      const a = await import("/pages/analyse.js");
      const r = await import("/pages/rueckblick.js");
      const out = {};
      out.zero = [f.eur(-0), f.eur(0), f.eurWhole(-40), f.eurWhole(-0), f.eur(-30, { round: true })];
      out.axis = [f.eurAxis(0), f.eurAxis(-0), f.eurAxis(-40), f.eurAxis(1234567), f.eurAxis(150000000), f.eurAxis(-150003562690)];
      f.setToday("2030-01-02");
      out.today = [f.todayISO(), f.dayHead("2030-01-02"), f.dayHead("2030-01-01"), f.relDay("2030-01-03")];
      const box = document.createElement("div");
      const { mount } = await import("/lib/dom.js");
      mount(box, s.txRow({ id: 1, booking_date: "2030-01-05", amount_cents: -1299, merchant: "Abo", category: "Streaming", status: "booked" }));
      out.planned = box.textContent.replace(/\s+/g, " ").trim();
      f.setToday("");
      out.todayBack = f.todayISO() === (() => {
        const d = new Date();
        return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
      })();
      out.titles = [
        s.txTitle({ is_transfer: 1, amount_cents: -20000, transfer_account_name: "DKB Tagesgeld", counterparty: "Max" }),
        s.txTitle({ is_transfer: 1, amount_cents: 20000, transfer_account_name: "DKB Girokonto", counterparty: "Max" }),
        s.txTitle({ is_transfer: 1, amount_cents: 20000, transfer_account_name: null, counterparty: "Max" }),
        s.txTitle({ is_transfer: 0, amount_cents: -500, merchant: "REWE", transfer_account_name: "X" }),
      ];
      out.refundNew = s.budgetWords({ available: 30000, spent: 0, left: 30000, refunded: 5995 }).meta;
      out.refundOld = s.budgetWords({ available: 30000, spent: -5995, left: 35995 }).meta;
      out.totalOld = s.budgetTotal({ total: { available: 55000, spent: 10005, left: 44995, count: 2 }, items: [
        { available: 30000, spent: -5995, left: 35995 }, { available: 25000, spent: 16000, left: 9000 }] });
      out.totalNew = s.budgetTotal({ total: { available: 55000, spent: 16000, left: 39000, count: 2 }, items: [
        { available: 30000, spent: 0, left: 30000, refunded: 5995 }, { available: 25000, spent: 16000, left: 9000, refunded: 0 }] });
      const points = [{ x: "2026-12-02", y: 50000 }, { x: "2026-12-20", y: 183 }, { x: "2026-12-24", y: 300000 }, { x: "2027-01-31", y: -3289 }];
      out.lowBeyond = p.lowestIndex(points, { period: { end: "2026-12-23" }, period_lowest: { date: "2026-12-20", balance: 183 } });
      out.lowInside = p.lowestIndex(points.slice(0, 2), { period: { end: "2026-12-23" }, period_lowest: { date: "2026-12-20", balance: 183 } });
      out.bilanz = [a.bilanzOf({ income: 304972, expenses: 192518, left: 112454, transfers_in: 0, transfers_out: 115000 }, true),
        a.bilanzOf({ income: 304972, expenses: 192518, left: 112454, transfers_in: 0, transfers_out: 115000 }, false)];
      out.own = [a.ownAccountsTile({ transfers_in: 0, transfers_out: 115000 }, true), a.ownAccountsTile({ transfers_in: 115000, transfers_out: 0 }, true),
        a.ownAccountsTile({ transfers_in: 2000, transfers_out: 115000 }, true), a.ownAccountsTile({ transfers_in: 0, transfers_out: 0 }, true)];
      out.review = [r.reviewExplain(13357, 45000), r.reviewExplain(50000, 10000), r.reviewExplain(-500, 10000)];
      out.moved = r.incomeMovedLines({ period: { mode: "salary" }, income_moved: [
        { contract_id: 14, name: "Lena", count: 2, dates: ["2026-09-25", "2026-10-23"] }, { contract_id: 15, name: "Mia <b>", count: 0, dates: [] },
        { contract_id: 16, name: "Ein", count: 1, dates: ["2026-10-01"] }] });
      return out;
    }).then(norm);
    check("eur_never_minus_zero", units.zero.join("|") === "0,00 €|0,00 €|0 €|0 €|0 €", units.zero);
    check("axis_zero_mio_mrd", units.axis.join("|") === "0 €|0 €|0 €|12,3 Tsd. €|1,5 Mio. €|−1,5 Mrd. €", units.axis);
    check("today_from_the_mac", units.today[0] === "2030-01-02" && /^Heute, /.test(units.today[1]) && /^Gestern, /.test(units.today[2]) && units.today[3] === "morgen" && units.todayBack, units);
    check("future_booking_is_geplant", /geplant · Streaming/.test(units.planned), units.planned);
    check("transfer_titles_name_the_other_account", units.titles.join("|") === "Auf DKB Tagesgeld|Von DKB Girokonto|Max|REWE", units.titles);
    check("budget_refund_from_refunded", /60 € erstattet/.test(units.refundNew) && /60 € erstattet/.test(units.refundOld) && /noch 300 € übrig/.test(units.refundNew)
      && /noch 300 € übrig/.test(units.refundOld), [units.refundNew, units.refundOld]);
    check("budget_total_equals_rows", units.totalOld.left === 39000 && units.totalOld.spent === 16000 && units.totalNew.left === 39000, [units.totalOld, units.totalNew]);
    check("lowest_marker_on_the_drawn_line", units.lowBeyond === 3 && units.lowInside === 1, units);
    check("scoped_bilanz_subtracts_money_out", units.bilanz[0] === -2546 && units.bilanz[1] === 112454
      && units.own[0].text === "an deine anderen Konten" && units.own[0].value === "−1.150 €" && units.own[1].text === "von dir" && units.own[1].value === "+1.150 €"
      && units.own[2].text === "rein 20 € · raus 1.150 €" && units.own[3] === null, units);
    check("review_one_plain_sentence", units.review[0] === "Du hast 134 € mehr eingenommen als ausgegeben und 450 € zurückgelegt – 316 € davon kamen aus deinem Kontostand."
      && units.review[1] === "Rein minus raus." && units.review[2] === "Rein minus raus.", units.review);
    check("income_moved_footnotes", units.moved.length === 2 && /^Lena: diesmal zwei Zahlungen \(25\. Sept?\. und 23\. Okt\.\) – darum mehr als üblich\.$/.test(units.moved[0])
      && units.moved[1] === "Mia <b>: diesmal keine Zahlung in diesem Gehaltsmonat.", units.moved);

    // ------------------------------------------------------------------ Prognose (SW-10, ST-05, ST-10, QA-09, QA-07, D22)
    let undo = await rewrite(page, "/api/overview", (data) => {
      const f = data.forecast;
      if (!f) return data;
      f.reserve = 37767;
      f.reserve_held = 37767;
      f.pace_excluded = { amount: 64900, count: 1 };
      f.fixed_out = 0;
      // the line falls below 0 € after the period (QA-07)
      const curve = Array.isArray(f.curve) ? f.curve : [];
      if (curve.length > 50) curve[50].balance = -3289;
      return data;
    });
    await open(page, "#/start/prognose", ".calc");
    const prognose = await page.evaluate(() => {
      const view = document.getElementById("view");
      return {
        status: view.querySelector(".hero-status")?.textContent.replace(/\s+/g, " ").trim(),
        calc: [...view.querySelectorAll(".calc .form-row")].map((r) => `${r.querySelector(".label")?.textContent.replace(/\s+/g, " ").trim()} = ${r.querySelector(".amount")?.textContent.trim()}`),
        count: [...view.querySelectorAll(".section-head")].map((h) => h.innerText.replace(/\s+/g, " ").trim()).find((t) => /fällig/.test(t)) || "",
        chart: view.querySelector("[data-chart] [aria-label], [data-chart] .chart")?.getAttribute("aria-label") || "",
      };
    }).then(norm);
    check("prognose_status_without_per_day", Boolean(prognose.status) && !/pro Tag|ausgeben/.test(prognose.status), prognose.status);
    check("prognose_reserve_built_up", prognose.calc.some((t) => t === "Rücklage für Jahresverträge (angespart) = −377,67 €"), prognose.calc);
    check("prognose_pace_leaves_out_one_offs", prognose.calc.some((t) => /Ohne einmalige große Ausgaben \(649 €\)/.test(t)), prognose.calc);
    check("prognose_no_minus_zero", prognose.calc.some((t) => t === "Noch fällige Verträge und Sparraten = 0,00 €") && !prognose.calc.some((t) => /−0,00/.test(t)), prognose.calc);
    check("prognose_due_counts_payments", /fällig \d+ Zahlung(en)?$/.test(prognose.count) || /fällig$/.test(prognose.count), prognose.count);
    await page.click("[data-seg=pg-range] [data-value='60']").catch(() => {});
    await page.waitForTimeout(400);
    const chart60 = await page.evaluate(() => document.querySelector("#view [data-chart] .chart")?.getAttribute("aria-label") || "").then(norm);
    check("prognose_lowest_and_below_zero", /^Tiefster Stand −33 € am /.test(chart60), chart60);
    await undo();

    // ------------------------------------------------------------------ Rückblick (SW-19, D10, ST-22, ST-08, QA-05)
    undo = await rewrite(page, "/api/review", (data) => {
      data.income_moved = [{ contract_id: 14, name: "Lena Schneider", count: 2, dates: ["2026-09-25", "2026-10-23"] }];
      return data;
    });
    await open(page, "#/ausgaben/rueckblick/2026-11", ".an-review-tiles");
    const review = await page.evaluate(() => {
      const view = document.getElementById("view");
      return {
        explain: view.querySelector(".hero-explain")?.textContent.trim(),
        raised: [...view.querySelectorAll(".item")].filter((i) => /teurer/.test(i.textContent)).map((i) => i.querySelector(".meta")?.textContent.trim()),
        note: view.querySelector(".an-review-tiles .tile-note")?.textContent.trim() || "",
        moved: [...view.querySelectorAll(".an-review-foot .section-foot")].map((p) => p.textContent.trim()),
      };
    }).then(norm);
    check("review_sentence", review.explain === "Rein minus raus." || /^Du hast .* mehr eingenommen als ausgegeben und .* zurückgelegt – .* davon kamen aus deinem Kontostand\.$/.test(review.explain || ""), review.explain);
    check("review_price_increase_in_words", review.raised.length > 0 && review.raised.every((m) => /^[\d.,]+ € teurer im Monat( · seit .*)?$/.test(m) && !m.startsWith("+")), review.raised);
    check("review_rate_names_the_joint_account", review.note === "inkl. Gemeinschaftskonto", review.note);
    check("review_moved_income_footnote", review.moved.some((t) => /^Lena Schneider: diesmal zwei Zahlungen \(25\. Sept?\. und 23\. Okt\.\) – darum mehr als üblich\.$/.test(t)), review.moved);
    await undo();
    await context.close();

    // the amounts fit at 375 px: never „…", never a page that scrolls sideways (QA-05)
    ({ context, page } = await newPage(browser, { viewport: { width: 375, height: 812 } }));
    await login(page, "#/ausgaben/rueckblick/2026-11");
    await ready(page, "#/ausgaben/rueckblick/2026-11", ".an-review-tiles");
    const fit = await page.evaluate(async () => {
      const { fitAmounts } = await import("/lib/dom.js");
      const view = document.getElementById("view");
      const clipped = [];
      for (const tile of view.querySelectorAll(".an-review-tiles .tile")) {
        const value = tile.querySelector(".value");
        for (const text of ["12.345 €", "−12.345 €", "123.456 €"]) {
          value.textContent = text;
          if (value.scrollWidth > value.clientWidth + 1 || tile.scrollWidth > tile.clientWidth + 1) clipped.push(`${tile.querySelector(".label").textContent} ${text}`);
        }
      }
      const hero = view.querySelector(".hero-value [aria-hidden=true]");
      hero.textContent = "−1.500.035.626,90 €";
      fitAmounts(view);
      const heroEl = view.querySelector(".hero-value");
      return { clipped, scroll: document.documentElement.scrollWidth, heroFits: heroEl.scrollWidth <= heroEl.clientWidth + 1, ellipsis: getComputedStyle(view.querySelector(".tile .value")).textOverflow };
    });
    check("amounts_never_cut_at_375", fit.clipped.length === 0 && fit.scroll <= 375 && fit.heroFits && fit.ellipsis !== "ellipsis", fit);
    await collectCsp(page);
    await context.close();

    ({ context, page } = await newPage(browser));
    await login(page);

    // ------------------------------------------------------------------ Budgets (D01, ST-21, D07)
    await open(page, "#/ausgaben/budgets", ".bu-row");
    const budgets = await page.evaluate(async () => {
      const s = await import("/lib/shared.js");
      const f = await import("/lib/format.js");
      const data = await (await fetch("/api/budgets", { credentials: "same-origin" })).json();
      const overview = await (await fetch("/api/overview", { credentials: "same-origin" })).json();
      const total = s.budgetTotal(data);
      const rows = data.items.filter((b) => b.nested_in === null || b.nested_in === undefined).reduce((sum, b) => sum + s.budgetWords(b).left, 0);
      const hero = document.querySelector("#view .bu-hero .hero-value .sr-only")?.textContent || "";
      const metas = [...document.querySelectorAll("#view .bu-row .meta")].map((m) => m.textContent);
      const clamped = data.items.every((b) => Number.isInteger(b.refunded));
      return { total: total.left, rows, hero, expected: f.eurSpoken(total.left), metas, clamped, overview: overview.budgets_left };
    }).then(norm);
    check("budgets_hero_equals_the_rows", budgets.total === budgets.rows && budgets.hero === budgets.expected, budgets);
    check("budgets_same_total_on_the_uebersicht", !budgets.clamped || budgets.overview === budgets.total, budgets);
    check("budget_carry_from_earlier_months", budgets.metas.some((m) => /inkl\. [\d.]+ € aus den Vormonaten/.test(m)) && !budgets.metas.some((m) => /aus dem letzten/.test(m)), budgets.metas);
    await page.click("#view .bu-row");
    await page.waitForSelector(".bu-sheet input[name=amount]");
    await page.waitForTimeout(500);
    const amount = await page.evaluate(() => {
      const sheet = document.querySelector(".bu-sheet").getBoundingClientRect();
      const input = document.querySelector(".bu-sheet input[name=amount]").getBoundingClientRect();
      const unit = document.querySelector(".bu-sheet .bu-unit").getBoundingClientRect();
      const centre = (input.left + unit.right) / 2;
      return { delta: Math.round(Math.abs(centre - (sheet.left + sheet.width / 2))), radius: getComputedStyle(document.querySelector(".bu-sheet .bu-amount")).borderRadius };
    });
    check("budget_amount_centred_and_round", amount.delta <= 4 && parseFloat(amount.radius) > 0, amount);
    await closeSheets(page);

    // ------------------------------------------------------------------ Übersicht and Ausgaben (D08, D15, D18, ST-04, SW-05)
    await open(page, "#/start", ".st-accounts");
    const start = await page.evaluate(() => {
      const view = document.getElementById("view");
      const head = view.querySelector(".section-head h2");
      const card = head?.closest(".section")?.querySelector(".group, .card");
      return {
        h2: Math.round(head?.getBoundingClientRect().left ?? -1), card: Math.round(card?.getBoundingClientRect().left ?? -2),
        weights: [...view.querySelectorAll(".st-accounts > .item")].map((i) => getComputedStyle(i.querySelector(".title")).fontWeight),
        goalLead: Boolean(view.querySelector(".st-goal > .icon-tile")),
        sum: view.querySelector(".st-budget-sum .title")?.textContent.trim() || null,
        blur: getComputedStyle(document.documentElement).getPropertyValue("--mat-blur").trim(),
      };
    });
    check("section_titles_align_with_the_cards", start.h2 === start.card, start);
    check("konten_rows_one_style", start.weights.length >= 2 && start.weights.every((w) => w === "600") && start.goalLead, start);
    check("bars_blur_stronger", /blur\(30px\)/.test(start.blur), start.blur);
    await open(page, "#/ausgaben", ".an-cats");
    const ausgaben = await page.evaluate(() => {
      const view = document.getElementById("view");
      return {
        tableInCard: Boolean(view.querySelector(".an-ranked .table-toggle")),
        sum: view.querySelector(".an-budget-sum .title")?.textContent.trim() || null,
        sumMeta: view.querySelector(".an-budget-sum .meta")?.textContent.trim() || null,
        year: view.querySelector("a[href^='#/ausgaben/jahr']")?.textContent.replace(/\s+/g, " ").trim() || "",
      };
    }).then(norm);
    check("categories_table_inside_the_card", ausgaben.tableInCard, ausgaben);
    check("budget_summary_one_row", (start.sum === null || start.sum === ausgaben.sum) && /^Alle \d+ Budgets$|^Dein Budget$/.test(ausgaben.sum || "") && /^zusammen (noch [\d.]+ € übrig|[\d.]+ € drüber)$/.test(ausgaben.sumMeta || ""), { start: start.sum, ausgaben });
    check("year_row_on_ausgaben", /^Rein und raus Die letzten 12 Gehaltsmonate/.test(ausgaben.year), ausgaben.year);
    await open(page, "#/ausgaben?accounts=private&p=-1", ".an-tiles");
    const scoped = await page.evaluate(() => [...document.querySelectorAll("#view .an-tiles .tile")].map((t) => t.innerText.replace(/\s+/g, " ").trim())).then(norm);
    const period = await api(page, "GET", "/api/analysis/period?offset=-1&accounts=private");
    const out = period.json?.transfers_out;
    check("scoped_view_own_accounts_tile", typeof out !== "number" || out === 0 || scoped.some((t) => /^Eigene Konten [−+][\d.]+ € an deine anderen Konten$|^Eigene Konten [−+][\d.]+ € rein /.test(t)), { scoped, out });
    await open(page, "#/ausgaben/jahr", "[data-an-year]");
    const year = await page.evaluate(() => {
      const view = document.getElementById("view");
      const scroller = view.querySelector("[data-chart-scroll]");
      return {
        columns: view.querySelectorAll("[data-an-year] .hit").length,
        tiles: [...view.querySelectorAll(".an-year-tiles .tile .label")].map((l) => l.textContent.trim()),
        table: Boolean(view.querySelector(".an-year-card .table-toggle")),
        page: document.documentElement.scrollWidth,
        inner: scroller ? scroller.scrollWidth > scroller.clientWidth : false,
        title: document.querySelector("#view h1")?.textContent.trim(),
      };
    });
    check("year_overview_twelve_pairs", year.columns === 12 && year.tiles.join("|") === "Rein|Raus|Bilanz" && year.table && year.page <= 390 && year.inner && year.title === "Rein und raus", year);
    // Round 4 (PH-03, FR4-04, PH-07): the € axis beside the scroller, the fade and „wische für frühere", the running
    // period lighter and named, and every table row Rein − Raus = Bilanz to the euro.
    await page.waitForFunction(() => document.querySelector("#view [data-chart-scroll]")?.classList.contains("has-more"), null, { timeout: 4000 }).catch(() => {});
    await page.click("#view .an-year-card .table-toggle summary");
    await page.waitForSelector("#view .an-year-card tbody tr", { timeout: 4000 }).catch(() => {});
    const year4 = await page.evaluate(() => {
      const view = document.getElementById("view");
      const scroller = view.querySelector("[data-chart-scroll]");
      const axis = view.querySelector("[data-an-year-axis]");
      const num = (t) => Number(String(t).replace(/[^\d−-]/g, "").replace("−", "-"));
      const rows = [...view.querySelectorAll(".an-year-card tbody tr")].map((tr) => [...tr.children].map((td) => td.textContent.trim()));
      const hits = [...view.querySelectorAll("[data-an-year] .hit")].map((h) => h.getAttribute("aria-label") || "");
      const before = scroller.scrollLeft;
      scroller.scrollLeft = 0;
      const axisLeft = axis?.getBoundingClientRect().left;
      scroller.scrollLeft = before;
      return {
        axisTicks: axis ? axis.querySelectorAll(".tick-label").length : 0, inChart: view.querySelectorAll("[data-an-year] .tick-label:not(.x)").length,
        axisOutside: Boolean(axis && !scroller.contains(axis)), axisStays: axis ? Math.abs(axisLeft - axis.getBoundingClientRect().left) < 1 : false,
        fade: scroller.classList.contains("has-more"), sub: view.querySelector("[data-an-year-sub]")?.textContent || "",
        running: rows.some((r) => /läuft noch/.test(r[0])), lighter: view.querySelectorAll("[data-an-year] path.running").length,
        lastHit: hits[hits.length - 1] || "", rows: rows.length, bad: rows.filter((r) => num(r[1]) - num(r[2]) !== num(r[3])),
      };
    });
    check("year_axis_beside_the_scroller", year4.axisTicks >= 2 && year4.inChart === 0 && year4.axisOutside && year4.axisStays && year4.fade
      && /^12 \S+ · wische für frühere, tippe einen\san$/.test(year4.sub), year4);
    // Round 4 fix 2 (PH-03): a real touch swipe that starts on the chart scrolls it (touch-action pan-x pan-y).
    const swipeChart = async (scope) => {
      await page.locator(`${scope} [data-chart-scroll]`).first().scrollIntoViewIfNeeded();
      await page.waitForTimeout(200);
      const box = await page.locator(`${scope} [data-chart-scroll]`).first().boundingBox();
      const state = () => page.evaluate((sel) => {
        const sc = document.querySelector(`${sel} [data-chart-scroll]`);
        const ax = document.querySelector("[data-an-year-axis]")?.getBoundingClientRect();
        return { left: Math.round(sc.scrollLeft), more: sc.classList.contains("has-more"), axis: ax ? Math.round(ax.left) : null };
      }, scope);
      const before = await state();
      const cdp = await context.newCDPSession(page);
      const y = Math.round(box.y + Math.min(90, box.height / 2));
      for (let k = 0; k < 3; k++) {
        let x = Math.round(box.x + 30);
        await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x, y }] });
        for (let i = 0; i < 12; i++) {
          x += 18;
          await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x, y }] });
          await page.waitForTimeout(16);
        }
        await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
        await page.waitForTimeout(500);
      }
      await cdp.detach().catch(() => {});
      return { before, after: await state(), hash: await page.evaluate(() => location.hash) };
    };
    const swiped = await swipeChart(".an-year-card");
    check("year_chart_touch_swipe", swiped.before.left > 0 && swiped.after.left === 0 && !swiped.after.more && swiped.after.axis === swiped.before.axis
      && /^#\/ausgaben\/jahr/.test(swiped.hash), swiped);
    check("year_running_period_lighter", !year4.running || (year4.lighter === 2 && /, läuft noch$/.test(year4.lastHit) && !/\(läuft noch\)/.test(year4.lastHit)), year4);
    check("year_table_adds_up", year4.rows === 12 && year4.bad.length === 0, year4);
    const catId = await page.evaluate(async () => {
      const r = await (await fetch("/api/analysis/period", { credentials: "same-origin" })).json();
      return (r.groups || []).find((g) => Number.isInteger(g.id) && g.total > 0)?.id;
    });
    await open(page, `#/ausgaben/kategorie/${catId}`, "[data-seg=an-span]");
    await page.click("[data-seg=an-span] [data-value='12']");
    await page.waitForFunction(() => /^In 12 /.test(document.querySelector("#view .an-span-sum")?.textContent || ""), null, { timeout: 8000 }).catch(() => {});
    const span = await page.evaluate(() => ({
      sum: document.querySelector("#view .an-span-sum")?.textContent.trim(), columns: document.querySelectorAll("#view [data-an-cat-trend] .hit").length,
      page: document.documentElement.scrollWidth, query: location.hash,
    })).then(norm);
    check("category_twelve_periods", /^In 12 Gehaltsmonaten: [\d.]+ €$/.test(span.sum || "") && span.columns === 12 && span.page <= 390 && /n=12/.test(span.query), span);

    // ------------------------------------------------------------------ Buchungen: rows, sheet, errors (SW-12, D02, D19, QA-01, QA-02, SW-09, D03, D22)
    await open(page, "#/buchungen?kind=transfer", "[data-tx]");
    const transferTitles = await page.evaluate(() => [...document.querySelectorAll("#view [data-tx] .title")].slice(0, 6).map((t) => t.textContent.trim())).then(norm);
    check("transfer_legs_read_differently", transferTitles.some((t) => /^Auf /.test(t)) && transferTitles.some((t) => /^Von /.test(t)), transferTitles);
    const shop = await api(page, "GET", "/api/transactions?q=Amazon&limit=1");
    const shopId = shop.json?.items?.[0]?.id;
    await openBooking(page, shopId);
    const row = await page.evaluate(() => {
      const button = document.querySelector("[data-tx-action=category]");
      const label = button.querySelector(".label").getBoundingClientRect();
      const avatar = button.querySelector(".form-value .avatar").getBoundingClientRect();
      const name = button.querySelector(".form-value > span > span");
      const box = name.getBoundingClientRect();
      const line = parseFloat(getComputedStyle(name).lineHeight) || 22;
      return {
        text: name.textContent, labelWidth: Math.round(label.width), gap: Math.round(box.left - avatar.right), lines: Math.round(box.height / line),
        actions: [...document.querySelectorAll(".tx-actions .title")].map((t) => t.textContent.trim()),
        inFields: Boolean(document.querySelector(".tx-form [data-tx-action=split], .tx-form [data-tx-action=contract]")),
      };
    });
    check("booking_sheet_category_on_one_line", row.text === "Online-Shopping" && row.lines === 1 && row.gap >= 0 && row.gap <= 12 && row.labelWidth < 110, row);
    check("booking_sheet_actions_own_group", row.actions.length >= 1 && row.actions.every((t) => /^(Aufteilen|Als Vertrag merken)$/.test(t)) && !row.inFields, row);
    await closeSheets(page);

    // a switch never shows what the server did not save (QA-01); a typed note is never lost (QA-02)
    const patches = [];
    const failPatch = async (route) => {
      if (route.request().method() !== "PATCH") return route.continue();
      patches.push(route.request().postData());
      await new Promise((r) => setTimeout(r, 300));
      return route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ detail: "Unerwarteter Fehler. Die Einzelheiten stehen im Protokoll am Mac." }) });
    };
    await page.route("**/api/transactions/*", failPatch);
    await openBooking(page, shopId);
    await page.click("[data-tx-body] label:has(input[name=excluded])");
    await page.waitForTimeout(100);
    const held = await page.evaluate(() => document.querySelector("[data-tx-body] input[name=excluded]")?.getAttribute("aria-busy"));
    await page.waitForTimeout(900);
    const sw = await page.evaluate(() => document.querySelector("[data-tx-body] input[name=excluded]")?.checked);
    const server = await api(page, "GET", `/api/transactions/${shopId}`);
    check("failed_switch_goes_back", held === "true" && sw === false && !server.json?.excluded, { held, sw, server: server.json?.excluded });
    await page.waitForTimeout(400);
    patches.length = 0;
    await clearToasts(page);
    await page.fill("[data-tx-body] input[name=note]", "Wichtige Notiz");
    await page.click(".sheet [data-sheet-trail]");
    await page.waitForTimeout(1200);
    const noteState = await page.evaluate(() => ({
      open: Boolean(document.querySelector("[data-tx-body]")), value: document.querySelector("[data-tx-body] input[name=note]")?.value,
      errors: document.querySelectorAll("[data-tx-body] .tx-note-error").length, error: document.querySelector("[data-tx-body] .tx-note-error")?.textContent.trim(),
      toasts: [...document.querySelectorAll(".toast.error:not(.is-out)")].length,
    }));
    check("failed_note_keeps_the_sheet", noteState.open && noteState.value === "Wichtige Notiz" && noteState.errors === 1 && noteState.toasts === 0 && patches.length === 1, { noteState, patches });
    await page.unroute("**/api/transactions/*", failPatch);
    await page.click(".sheet [data-sheet-trail]");
    await page.waitForSelector("[data-tx-body]", { state: "detached", timeout: 5000 }).catch(() => {});
    const saved = await api(page, "GET", `/api/transactions/${shopId}`);
    check("note_saved_when_the_mac_is_back", !(await page.$("[data-tx-body]")) && saved.json?.note === "Wichtige Notiz", { note: saved.json?.note });
    await api(page, "PATCH", `/api/transactions/${shopId}`, { note: "" });

    // „Für alle N": one message with „Rückgängig" that undoes it (SW-09)
    const rewe = await api(page, "GET", "/api/transactions?q=REWE&limit=3");
    const [first, second] = rewe.json?.items || [];
    const groups = (await api(page, "GET", "/api/categories")).json || [];
    const drogerie = groups.flatMap((g) => g.children || []).find((c) => c.name === "Drogerie")?.id;
    await openBooking(page, first.id);
    await clearToasts(page);
    await page.click("[data-tx-action=category]");
    await page.waitForSelector(`.sheet [data-pick="${drogerie}"]`);
    await page.click(`.sheet [data-pick="${drogerie}"]`);
    await page.waitForSelector("[data-tx-action=learn-all]", { timeout: 8000 });
    const beforeLearn = await visibleToasts(page);
    await page.click("[data-tx-action=learn-all]");
    await page.waitForFunction(() => document.querySelector(".toast .toast-action"), null, { timeout: 8000 }).catch(() => {});
    await page.waitForTimeout(300);
    const learnToasts = await visibleToasts(page);
    const learned = (await api(page, "GET", `/api/transactions/${second.id}`)).json?.category_id;
    check("learn_all_one_message_with_undo", beforeLearn.length === 0 && learnToasts.length === 1 && learnToasts[0].action === "Rückgängig"
      && /^\d+ weitere Buchungen? von .+ auf Drogerie gesetzt$/.test(learnToasts[0].text) && learned === drogerie, { beforeLearn, learnToasts, learned });
    await page.click(".toast .toast-action");
    await page.waitForFunction(() => [...document.querySelectorAll(".toast .toast-text")].some((t) => t.textContent === "Rückgängig gemacht."), null, { timeout: 8000 }).catch(() => {});
    const restored = (await api(page, "GET", `/api/transactions/${second.id}`)).json?.category_id;
    check("learn_undo_restores_the_others", restored === second.category_id, { restored, was: second.category_id });
    await closeSheets(page);
    await api(page, "PATCH", `/api/transactions/${first.id}`, { category_id: first.category_id, learn: false });

    // the list has no long empty band (D03); a search alone is cleared by „Suche löschen" (D22)
    await open(page, "#/buchungen", "[data-tx]");
    const heights = await page.evaluate(async () => {
      const before = document.documentElement.scrollHeight;
      document.querySelectorAll("#view .bk-day").forEach((d) => (d.style.contentVisibility = "visible"));
      await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
      const after = document.documentElement.scrollHeight;
      return { before, after, ratio: Math.round((Math.abs(before - after) / after) * 100) };
    });
    check("buchungen_height_close_to_drawn", heights.ratio <= 15, heights);
    await open(page, "#/buchungen?q=xyzxyzxyz", ".empty");
    const clear = await page.evaluate(() => document.querySelector("#view .empty [data-action=bk-reset]")?.textContent.trim());
    check("search_alone_says_suche_loeschen", clear === "Suche löschen", clear);

    // ------------------------------------------------------------------ the + sheet: Bargeld, create verb, dates (SW-02, D06, D14, QA-14)
    await open(page, "#/buchungen", "[data-action=bk-add]");
    await page.click("#view .title-actions [data-action=bk-add]");
    await page.waitForSelector(".bk-sheet [data-bk-add]");
    await page.waitForTimeout(400);
    const add = await page.evaluate(() => {
      const sheet = document.querySelector(".bk-sheet");
      const trail = sheet.querySelector("[data-sheet-trail]");
      const date = sheet.querySelector("input[name=date]");
      return {
        title: sheet.querySelector(".sheet-title")?.textContent.trim(), trail: trail.textContent.trim(), dim: trail.classList.contains("is-incomplete"),
        account: sheet.querySelector("[data-bk-account]")?.textContent.trim(), cash: sheet.querySelector("[data-bk-cash]")?.innerText.replace(/\s+/g, " ").trim() || "",
        min: date.min, max: date.max, titleLines: Math.round(sheet.querySelector(".sheet-title").getBoundingClientRect().height / (parseFloat(getComputedStyle(sheet.querySelector(".sheet-title")).lineHeight) || 22)),
      };
    }).then(norm);
    const today = (await api(page, "GET", "/api/onboarding")).json?.today || "";
    const years = (iso, n) => `${Number(iso.slice(0, 4)) + n}${iso.slice(4)}`;
    check("add_sheet_title_and_verb", add.title === "Neue Buchung" && add.titleLines === 1 && add.trail === "Hinzufügen" && add.dim, add);
    check("add_sheet_no_bank_account_preselected", add.account === "Bitte wählen" && /Für Bargeld legst du am besten ein Bargeld-Konto an\. Bargeld-Konto anlegen/.test(add.cash), add);
    check("add_sheet_date_limits", Boolean(today) ? add.min === years(today, -10) && add.max === years(today, 1) : /^\d{4}-/.test(add.min), { add, today });
    await page.click(".bk-sheet [data-bk-cash-new]");
    await page.waitForFunction(() => /Bargeld/.test(document.querySelector(".bk-sheet [data-bk-account]")?.textContent || ""), null, { timeout: 8000 }).catch(() => {});
    const cash = await page.evaluate(() => ({
      account: document.querySelector(".bk-sheet [data-bk-account]")?.textContent.trim(), row: Boolean(document.querySelector(".bk-sheet [data-bk-cash]")),
      note: document.querySelector(".bk-sheet [data-bk-bank-note]")?.hidden,
    }));
    check("add_sheet_cash_account_made_and_chosen", cash.account === "Bargeld" && !cash.row && cash.note === true, cash);
    await page.click('.bk-sheet [data-bk-pick="account"]');
    await page.waitForSelector(".sheet .pick-list [data-pick]");
    const giro = await page.evaluate(() => [...document.querySelectorAll(".sheet .pick-list [data-pick]")].find((b) => /Girokonto/.test(b.textContent))?.dataset.pick);
    await page.click(`.sheet .pick-list [data-pick="${giro}"]`);
    await page.waitForTimeout(400);
    const bankNote = await page.evaluate(() => {
      const note = document.querySelector(".bk-sheet [data-bk-bank-note]");
      return note && !note.hidden ? note.textContent.trim() : "";
    });
    check("add_sheet_bank_account_footnote", bankNote === "Zählt zusätzlich zu den Buchungen deiner Bank.", bankNote);
    await page.keyboard.press("Escape");
    await page.waitForTimeout(400);
    await page.click(".action-overlay .as-btn.danger").catch(() => {});
    await closeSheets(page);
    const accountsNow = (await api(page, "GET", "/api/accounts")).json || [];
    for (const a of accountsNow.filter((x) => x.type === "cash" && x.name === "Bargeld")) await api(page, "DELETE", `/api/accounts/${a.id}`);

    // the other create sheets: dimmed at once, „Hinzufügen" (D06), the Rhythmus chevron (D22)
    await open(page, "#/vertraege", "[data-action=vt-add]");
    await page.click("#view .title-actions [data-action=vt-add]");
    await page.waitForSelector(".vt-sheet [data-vt-add]");
    await page.waitForTimeout(300);
    const contract = await page.evaluate(() => {
      const trail = document.querySelector(".vt-sheet [data-sheet-trail]");
      const select = document.querySelector(".vt-sheet select[name=interval]");
      return { trail: trail.textContent.trim(), dim: trail.classList.contains("is-incomplete"), chev: Boolean(document.querySelector(".vt-sheet .vt-select-chev")), appearance: getComputedStyle(select).appearance };
    });
    check("contract_sheet_dimmed_and_hinzufuegen", contract.trail === "Hinzufügen" && contract.dim && contract.chev && contract.appearance === "none", contract);
    await closeSheets(page);
    await open(page, "#/konten/ziel/neu", "h1");
    await page.waitForSelector(".kt-goal-sheet [data-sheet-trail]", { timeout: 8000 });
    const goal = await page.evaluate(() => {
      const trail = document.querySelector(".kt-goal-sheet [data-sheet-trail]");
      return { trail: trail.textContent.trim(), dim: trail.classList.contains("is-incomplete") };
    });
    check("goal_sheet_dimmed_and_hinzufuegen", goal.trail === "Hinzufügen" && goal.dim, goal);
    await closeSheets(page);
    const goals = (await api(page, "GET", "/api/goals")).json;
    const own = (Array.isArray(goals) ? goals : goals?.items || []).find((g) => !g.account_id);
    if (own) {
      await open(page, `#/konten/ziel/${own.id}`, ".kt-facts");
      const facts = await page.evaluate(() => ({
        value: document.querySelector("#view .kt-where-own .value")?.textContent.trim(), foot: document.querySelector("#view .kt-facts + .section-foot")?.textContent.trim() || "",
      }));
      check("goal_value_short_with_footer", facts.value === "Selbst eingetragen" && /trägst du selbst ein/.test(facts.foot), facts);
    } else check("goal_value_short_with_footer", true);

    // ------------------------------------------------------------------ Einstellungen footers and buttons (D18)
    await open(page, "#/einstellungen/kategorien", ".ms-footer");
    const kat = await page.evaluate(() => getComputedStyle(document.querySelector("#view .ms-footer")).textAlign);
    await open(page, "#/einstellungen", ".ms-version");
    const ver = await page.evaluate(() => getComputedStyle(document.querySelector("#view .ms-version")).textAlign);
    await open(page, "#/einstellungen/konten", "[data-action=ms-new-account]");
    const btn = await page.evaluate(() => {
      const b = document.querySelector("#view [data-action=ms-new-account]");
      return { block: b.classList.contains("block"), width: Math.round(b.getBoundingClientRect().width), group: Math.round(document.querySelector("#view .group").getBoundingClientRect().width) };
    });
    check("footers_left_version_centred", /^(left|start)$/.test(kat) && ver === "center", { kat, ver });
    check("manual_account_button_full_width", btn.block && Math.abs(btn.width - btn.group) <= 2, btn);

    // ------------------------------------------------------------------ offline notices heal themselves (QA-18)
    const offline = async (route) => route.abort("internetdisconnected");
    await page.route("**/api/overview", offline);
    await page.goto(`${base}/?r=${(loads += 1)}#/start`);
    await page.waitForFunction(() => /Keine Verbindung/.test(document.getElementById("view")?.innerText || ""), null, { timeout: 15000 }).catch(() => {});
    const down = await page.evaluate(() => /Keine Verbindung/.test(document.getElementById("view")?.innerText || ""));
    await page.unroute("**/api/overview", offline);
    await page.evaluate(() => window.dispatchEvent(new Event("online")));
    const healed = await page.waitForSelector("#view .hero", { timeout: 10000 }).then(() => true, () => false);
    check("offline_notice_heals_itself", down && healed, { down, healed });
    const spinners = await page.evaluate(() => {
      const boot = document.createElement("div");
      boot.className = "auth";
      boot.innerHTML = '<span class="spinner"></span>';
      const view = document.createElement("div");
      view.className = "view-loading";
      view.innerHTML = '<span class="spinner"></span>';
      document.body.prepend(boot);
      document.body.append(view);
      window.scrollTo(0, 0);
      const a = boot.firstChild.getBoundingClientRect();
      const b = view.firstChild.getBoundingClientRect();
      boot.remove();
      view.remove();
      return { dx: Math.round(Math.abs(a.left - b.left)), dy: Math.round(Math.abs(a.top - b.top)), w: [a.width, b.width] };
    });
    check("one_spinner_place", spinners.dx <= 2 && spinners.dy <= 2 && spinners.w[0] === spinners.w[1], spinners);

    // ------------------------------------------------------------------ error states keep a way back (QA-03)
    const ALLOW = /\/api\/(auth|onboarding|settings|health|jobs|push\/check)/;
    const fail500 = async (route) => {
      const request = route.request();
      if (request.method() === "GET" && !ALLOW.test(request.url())) {
        return route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ detail: "Unerwarteter Fehler. Die Einzelheiten stehen im Protokoll am Mac." }) });
      }
      return route.continue();
    };
    await page.route("**/api/**", fail500);
    const ways = {};
    for (const hash of ["#/buchungen", "#/einstellungen/konten", "#/einstellungen/kategorien", "#/einstellungen/import", "#/einstellungen/sicherheit"]) {
      await page.goto(`${base}/?r=${(loads += 1)}${hash}`);
      await page.waitForSelector("#view:not(.is-pending) h1", { timeout: 15000 }).catch(() => {});
      await page.waitForTimeout(600);
      ways[hash] = await page.evaluate(() => ({
        h1: document.querySelector("#view h1")?.textContent.trim() || "",
        out: Boolean(document.querySelector("#view .back-btn, #view .done-btn")),
        retry: [...document.querySelectorAll("#view button")].some((b) => /Erneut versuchen/.test(b.textContent)),
      }));
    }
    await page.unroute("**/api/**", fail500);
    check("error_states_keep_a_way_back", Object.values(ways).every((w) => w.h1 && w.retry) && Object.entries(ways).every(([h, w]) => h === "#/buchungen" || w.out), ways);
    await collectCsp(page);
    await context.close();

    // ------------------------------------------------------------------ desktop sidebar foot (D21)
    ({ context, page } = await newPage(browser, DESKTOP));
    await login(page);
    const side = await page.evaluate(() => {
      const trust = document.querySelector(".sidebar [data-trust]");
      const text = trust?.querySelector("span");
      const link = document.querySelector(".sidebar .side-link span");
      return {
        theme: Boolean(document.querySelector(".sidebar [data-side-theme]")), text: trust?.textContent.trim(),
        left: Math.round(text?.getBoundingClientRect().left ?? -1), linkLeft: Math.round(link?.getBoundingClientRect().left ?? -2),
      };
    }).then(norm);
    check("sidebar_foot_trust_line_only", !side.theme && side.text === "Beispieldaten · nichts wird abgerufen" && Math.abs(side.left - 24) <= 2, side);
    await collectCsp(page);
    await context.close();

    // ------------------------------------------------------------------ no sample data on the owner's Mac (OWN-01)
    ({ context, page } = await newPage(browser, {}, INIT_FIRST_VISIT));
    await page.route((url) => new URL(url).pathname === "/api/onboarding", async (route) => {
      if (route.request().method() !== "GET") return route.continue();
      const response = await route.fetch();
      const json = await response.json();
      return route.fulfill({ response, json: { ...json, intro_seen: false, demo: false, has_data: false, test_instance: false, demo_allowed: false } });
    });
    await page.route((url) => new URL(url).pathname === "/api/overview", async (route) => {
      const response = await route.fetch();
      const json = await response.json();
      return route.fulfill({ response, json: { ...json, has_data: false, demo: false, forecast: null, attention: [], security: {} } });
    });
    const writes = [];
    page.on("request", (r) => {
      if (r.method() !== "GET") writes.push(new URL(r.url()).pathname);
    });
    await login(page);
    await page.waitForSelector(".welcome-sheet", { timeout: 8000 }).catch(() => {});
    const welcome = await page.evaluate(() => {
      const sheet = document.querySelector(".welcome-sheet");
      const glyph = sheet?.querySelector(".welcome-points li > svg");
      const probe = document.createElement("span");
      probe.style.color = "var(--ink-2)";
      document.body.append(probe);
      const ink2 = getComputedStyle(probe).color;
      probe.remove();
      return {
        buttons: [...(sheet?.querySelectorAll(".sheet-foot button") || [])].map((b) => `${b.dataset.welcome}:${b.textContent.trim()}`),
        demo: /Beispieldaten/.test(sheet?.querySelector(".sheet-foot")?.textContent || ""),
        glyph: glyph ? getComputedStyle(glyph).color === ink2 : false,
      };
    });
    await page.click(".welcome-sheet [data-welcome=later]").catch(() => {});
    const gone = await page.waitForSelector(".welcome-sheet", { state: "detached", timeout: 5000 }).then(() => true, () => false);
    await page.waitForTimeout(500);
    const empty = await page.evaluate(() => ({ demo: Boolean(document.querySelector("#view [data-demo]")), text: document.getElementById("view")?.innerText || "" }));
    check("no_demo_choice_on_the_mac", welcome.buttons.join("|") === "connect:Konto verbinden|later:Später" && !welcome.demo && gone
      && !empty.demo && !/Beispieldaten/.test(empty.text) && !writes.includes("/api/demo/load"), { welcome, gone, empty: empty.demo, writes });
    check("welcome_glyphs_calm", welcome.glyph, welcome);
    await collectCsp(page);
    await context.close();
  } catch (error) {
    errors.push(`test: ${error.message}`);
  } finally {
    await browser.close();
  }
  process.stdout.write(JSON.stringify({ checks, csp, errors }));
})();
