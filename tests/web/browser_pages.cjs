// Browser test of the pages against the newer backend fields (api-contract §1.5, §2.6, §2.8, §2.13, §3.2–§3.19),
// in Chromium with the server's real CSP. Started by tests/test_web_pages.py:
//   node tests/web/browser_pages.cjs <port> <password>
// Prints one JSON object {checks: {name: true|"reason"}, csp: [...], errors: [...]} and exits 0.
//
// Where the demo household lacks a state (a broken connection, a nested budget, pinned devices), the test
// rewrites one API answer in the browser (page.route) and checks what the page makes of it.
const { chromium } = require("playwright");

const [port, password] = process.argv.slice(2);
const base = `http://localhost:${port}`;
const checks = {};
const csp = [];
const errors = [];

/** No-break spaces (before „€" and „%", German rule §1.5) as plain spaces, for comparing texts. */
const norm = (value) => JSON.parse(JSON.stringify(value ?? null).replace(/\u00a0/g, " "));

function check(name, ok, detail = "") {
  checks[name] = ok ? true : detail || "nicht erfüllt";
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

async function newPage(browser) {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });
  await context.addInitScript(INIT);
  const page = await context.newPage();
  page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
  page.on("console", (m) => {
    if (m.type() === "error" && !/Failed to load resource/.test(m.text())) errors.push(`console: ${m.text()}`);
  });
  return { context, page };
}

async function collectCsp(page) {
  const found = await page.evaluate(() => window.__csp || []).catch(() => []);
  csp.push(...found);
}

async function login(page, hash = "#/start") {
  await page.goto(`${base}/${hash}`);
  await page.waitForSelector("form[data-auth]");
  await page.fill("form[data-auth] input[name=password]", password);
  await page.click("form[data-auth] button[type=submit]");
  await page.waitForSelector("#view:not(.is-pending)");
  await page.waitForTimeout(500);
}

/** Go to a route and wait until its view shows `selector` (inside #view) and no transition runs. */
async function go(page, hash, selector) {
  await page.evaluate((h) => {
    location.hash = h;
  }, hash);
  try {
    await page.waitForFunction((sel) => {
      const view = document.getElementById("view");
      return view && !view.classList.contains("is-pending") && !document.documentElement.dataset.nav && view.querySelector(sel);
    }, selector, { timeout: 15000 });
  } catch (error) {
    const shown = await page.evaluate(() => (document.getElementById("view")?.innerText || document.body.innerText).slice(0, 300)).catch(() => "");
    throw new Error(`${hash}: ${selector} fehlt. Angezeigt: ${shown}`);
  }
  await page.waitForTimeout(250);
}

/** Rewrite the JSON of GET answers whose path is `path` (exact, query ignored). */
async function rewrite(page, path, edit) {
  const matcher = (url) => new URL(url).pathname === path;
  const handler = async (route) => {
    if (route.request().method() !== "GET") return route.continue();
    const response = await route.fetch();
    const json = await response.json();
    const out = (await edit(json, new URL(route.request().url()))) ?? json;
    return route.fulfill({ response, json: out });
  };
  await page.route(matcher, handler);
  return () => page.unroute(matcher, handler);
}

const text = (page, selector) => page.evaluate((sel) => {
  const el = document.querySelector(sel);
  return el ? el.textContent.replace(/\s+/g, " ").trim() : null;
}, selector).then(norm);

/** Noon, `days` days ago, as an ISO timestamp (UTC): exactly that many calendar days back in local time. */
const daysAgo = (page, days) => page.evaluate((n) => {
  const d = new Date();
  d.setDate(d.getDate() - n);
  d.setHours(12, 0, 0, 0);
  return d.toISOString().replace(/\.\d{3}Z$/, "Z");
}, days);

const api = (page, method, path, body) => page.evaluate(async ({ method, path, body }) => {
  const r = await fetch(path, {
    method, credentials: "same-origin",
    headers: { "X-Kassensturz": "1", ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  return { status: r.status, json: await r.json().catch(() => null) };
}, { method, path, body });

(async () => {
  const browser = await chromium.launch();
  try {
    const { context, page } = await newPage(browser);

    // ------------------------------------------------------------------ pure helpers, in the page's own modules
    await login(page);
    const units = norm(await page.evaluate(async () => {
      const shared = await import("/lib/shared.js");
      const analyse = await import("/pages/analyse.js");
      const at = (y, m, d, h = 12) => new Date(y, m - 1, d, h, 0, 0);
      const now = at(2026, 12, 4, 10);
      const iso = (date) => date.toISOString().replace(/\.\d{3}Z$/, "Z");
      return {
        three: shared.staleText(iso(at(2026, 12, 1)), now),
        one: shared.staleText(iso(at(2026, 12, 3, 23)), now),
        today: shared.staleText(iso(at(2026, 12, 4, 8)), now),
        long: shared.staleText(iso(at(2026, 10, 3)), now),
        future: shared.staleText(iso(at(2026, 12, 5)), now),
        junk: [shared.staleText("gestern", now), shared.staleText(null, now), shared.staleText("2026-13-45T99:99:00Z", now)],
        metaFallback: shared.attentionMeta({ last_sync_at: null, error: "Einmal am Mac einrichten." }, now),
        metaStale: shared.attentionMeta({ last_sync_at: iso(at(2026, 12, 1)), error: "Fehler" }, now),
        // D01: a server that clamps (items carry `refunded`) gives the total as is; without `refunded` the rows count
        totalServer: shared.budgetTotal({ total: { available: 1000, spent: 400, left: 600, count: 1 }, items: [{ available: 9, spent: 9, nested_in: null, refunded: 0 }] }),
        totalFallback: shared.budgetTotal({ total: { available: "x" }, items: [
          { available: 24000, spent: 9000, left: 15000, nested_in: null },
          { available: 6000, spent: 3000, left: 3000, nested_in: 10 },
          { available: 30000, spent: 31000, left: -1000, nested_in: null },
        ] }),
        fixedOnly: analyse.spendDelta(150000, 100000, 40000, 40000)?.text,
        flexibleMore: analyse.spendDelta(150000, 100000, 60000, 40000)?.text,
        noBaseline: analyse.spendDelta(150000, 100000, undefined, 40000)?.text,
        wieUeblich: analyse.spendDelta(102000, 100000, 2000, 1000)?.text,
        nothingUsual: analyse.onlyFixedMore(5000, 0),
        rowFixed: analyse.groupVsTypical({ total: 330000, typical: 165000, variable: 0, typical_variable: 0 }),
        rowFlexible: analyse.groupVsTypical({ total: 20000, typical: 10000, variable: 20000, typical_variable: 10000 }),
        // „Alle Händler" foot: the sum only when it is the period's expenses (refunds are netted there, not here).
        footSame: analyse.merchantsFoot([{ total: 150000 }, { total: 59000 }], { expenses: 209000, groups: [{ total: 209000 }] }),
        footRefund: analyse.merchantsFoot([{ total: 150000 }, { total: 65000 }], { expenses: 209000, groups: [{ total: 215000 }, { total: -5995 }] }),
        footOther: analyse.merchantsFoot([{ total: 150000 }], { expenses: 209000, groups: [{ total: 209000 }] }),
      };
    }));
    check("stale_text_days", units.three === "Umsätze seit 3 Tagen nicht aktualisiert." && units.one === "Umsätze seit gestern nicht aktualisiert."
      && /^Zuletzt aktualisiert: heute, \d{1,2}:\d{2}\.$/.test(units.today) && units.long === "Umsätze seit dem 3. Okt. nicht aktualisiert.", JSON.stringify(units));
    check("stale_text_fails_closed", units.future === "" && units.junk.every((v) => v === ""), JSON.stringify(units));
    check("attention_meta_fallback", units.metaFallback === "Einmal am Mac einrichten." && units.metaStale === "Umsätze seit 3 Tagen nicht aktualisiert.", JSON.stringify(units));
    check("budget_total_from_server", JSON.stringify(units.totalServer) === JSON.stringify({ available: 1000, spent: 400, left: 600, count: 1 }), JSON.stringify(units.totalServer));
    check("budget_total_without_nested", JSON.stringify(units.totalFallback) === JSON.stringify({ available: 54000, spent: 40000, left: 14000, count: 2 }), JSON.stringify(units.totalFallback));
    check("usual_fixed_only_rule", units.fixedOnly === "mehr als üblich – nur durch feste Kosten" && units.flexibleMore === "50 % mehr als üblich"
      && units.noBaseline === "50 % mehr als üblich" && units.wieUeblich === "wie üblich" && units.nothingUsual === false, JSON.stringify(units));
    check("ausgaben_merchants_foot_no_contradiction", units.footSame === "2 Händler · zusammen 2.090 €"
      && units.footRefund === "2 Händler. Erstattungen sind hier nicht abgezogen." && units.footOther === "1 Händler", JSON.stringify(units));
    check("usual_row_rule", units.rowFixed === "1.650 € mehr durch feste Kosten" && units.rowFlexible === "100 € mehr als üblich", JSON.stringify(units));

    // ------------------------------------------------------------------ Übersicht: attention meta, gear, salary marker
    const three = await daysAgo(page, 3);
    let salary = null;
    let offOverview = await rewrite(page, "/api/overview", (d) => {
      d.attention = [
        { id: 901, name: "DKB", bank: "DKB", status: "error", status_kind: "error", error: "Der letzte Abruf ist fehlgeschlagen.", last_sync_at: three },
        { id: 902, name: "Sparkasse", bank: "Sparkasse", status: "new", status_kind: "setup", error: "Einmal am Mac einrichten.", last_sync_at: null },
      ];
      const curve = d.forecast?.curve || [];
      for (const p of curve) for (const e of p.events || []) e.is_salary = false;
      const point = curve[9];
      if (point) {
        point.events = [...(point.events || []), { name: "Gehalt", amount: 300000, is_salary: true }];
        salary = point.date;
      }
      d.forecast.period.salary_date = curve[20]?.date || d.forecast.period.salary_date; // a different date: the marker must not use it
      return d;
    });
    await go(page, "#/buchungen", ".tx-row, .empty-state");
    await go(page, "#/start", ".attention .item");
    const attention = await page.evaluate(() => [...document.querySelectorAll("#view .attention .item")].map((row) => ({
      title: row.querySelector(".title")?.textContent.trim(), meta: row.querySelector(".meta")?.textContent.trim(), href: row.querySelector("a")?.getAttribute("href"),
    })));
    check("start_attention_meta_from_last_sync", attention.length === 2 && attention[0].title === "DKB: Abruf fehlgeschlagen"
      && attention[0].meta === "Umsätze seit 3 Tagen nicht aktualisiert." && attention[0].href === "#/konten/verbindungen?login=901", JSON.stringify(attention));
    check("start_attention_meta_fallback", attention[1]?.title === "Sparkasse: Einrichtung fehlt" && attention[1]?.meta === "Einmal am Mac einrichten.", JSON.stringify(attention));
    const gear = await page.evaluate(() => document.querySelector("#view [aria-label^='Einstellungen']")?.getAttribute("aria-label") || "");
    check("start_gear_counts_all_attention", gear === "Einstellungen – 2 Bankverbindungen brauchen deine Aufmerksamkeit", gear);
    const startChart = await page.evaluate(async (day) => {
      const { dateShortDE } = await import("/lib/format.js");
      // The chart group carries the name; its svg is aria-hidden (W15).
      return { label: document.querySelector("#view [data-forecast]")?.getAttribute("aria-label") || "", expected: day ? `Gehalt am ${dateShortDE(day)}` : "",
        captions: document.querySelector("#view [data-forecast] .chart-captions")?.textContent || "" };
    }, salary);
    check("start_salary_marker_from_is_salary", Boolean(salary) && startChart.label.includes(startChart.expected) && /Gehalt/.test(startChart.captions), JSON.stringify({ salary, ...startChart }));
    await go(page, "#/start/prognose", ".chart svg");
    const prognose = await page.evaluate(async (day) => {
      const { dateShortDE } = await import("/lib/format.js");
      const svg = [...document.querySelectorAll("#view .chart[role=group]")].find((s) => /Gehalt|Tiefster/.test(s.getAttribute("aria-label") || ""));
      return { label: svg?.getAttribute("aria-label") || "", expected: `Gehalt am ${dateShortDE(day)}`, markers: document.querySelector("#view .chart")?.textContent || "" };
    }, salary);
    check("prognose_salary_marker_from_is_salary", prognose.label.includes(prognose.expected) && /Gehalt/.test(prognose.markers), JSON.stringify(prognose));
    await offOverview();

    // ------------------------------------------------------------------ Ausgaben and Kategorie: the fair „üblich"
    let mode = "fixed";
    const offPeriod = await rewrite(page, "/api/analysis/period", (d, url) => {
      if (url.searchParams.get("offset") && url.searchParams.get("offset") !== "0") return d;
      d.history_periods = 6;
      d.typical_spent = 100000;
      d.typical_variable = 40000;
      d.typical_fixed = 60000;
      d.expenses = 150000;
      d.variable = mode === "fixed" ? 40000 : 70000;
      d.fixed = d.expenses - d.variable;
      if (d.groups?.[0]) Object.assign(d.groups[0], { total: 330000, typical: 165000, fixed: 330000, variable: 0, typical_fixed: 165000, typical_variable: 0, budget: null });
      return d;
    });
    const offBudgets = await rewrite(page, "/api/budgets", (d) => {
      d.total = { available: 60000, spent: 47655, left: 12345, count: 3 };
      return d;
    });
    await go(page, "#/ausgaben", ".hero-delta");
    const ausgaben = norm(await page.evaluate(() => ({
      delta: document.querySelector("#view .hero-delta")?.textContent.trim(),
      explain: document.querySelector("#view .hero-explain")?.textContent.trim(),
      firstRow: document.querySelector("#view .an-rank .meta")?.textContent.trim(),
      budgets: document.querySelector("#view .an-budget-sum .title")?.textContent.trim(),
      budgetsMeta: document.querySelector("#view .an-budget-sum .meta")?.textContent.trim(),
    })));
    check("ausgaben_hero_only_fixed_costs", ausgaben.delta === "mehr als üblich – nur durch feste Kosten", JSON.stringify(ausgaben));
    check("ausgaben_row_only_fixed_costs", /1\.650 € mehr durch feste Kosten$/.test(ausgaben.firstRow || ""), JSON.stringify(ausgaben));
    // W09: the short explain (the Hilfe keeps the long one); lead:budget-count: every listed budget counts (4 rows,
    // one nested), the sum stays the server's total.
    // W18: one plain sentence instead of „Üblich = Schnitt …".
    check("ausgaben_explain_running", /^Üblich heißt: so viel wie im Schnitt der letzten 6 (Gehaltsmonate|Monate) bis zum gleichen Tag\.$/.test(ausgaben.explain || ""), JSON.stringify(ausgaben));
    // D08: the one summary row of the Übersicht – „Alle 4 Budgets · zusammen noch 123 € übrig" (the server's total)
    check("ausgaben_budgets_total_from_server", ausgaben.budgets === "Alle 4 Budgets" && ausgaben.budgetsMeta === "zusammen noch 123 € übrig", JSON.stringify(ausgaben));
    mode = "flexible";
    await go(page, "#/buchungen", ".tx-row, .empty-state");
    await go(page, "#/ausgaben", ".hero-delta");
    const flexible = await text(page, "#view .hero-delta");
    check("ausgaben_hero_flexible_more", flexible === "50 % mehr als üblich", flexible);
    await offPeriod();
    await offBudgets();

    const offCategory = await rewrite(page, "/api/analysis/category/7", (d) => Object.assign(d, {
      current_total: 5000, current_fixed: 4000, typical: 1000, typical_variable: 1000, typical_fixed: 0,
    }));
    await go(page, "#/ausgaben/kategorie/7", ".hero-delta");
    const category = await text(page, "#view .hero-delta");
    check("kategorie_hero_only_fixed_costs", category === "mehr als üblich – nur durch feste Kosten", category);
    const categoryExplain = await text(page, "#view .hero-explain");
    check("kategorie_explain_running", /^Bis heute sind 10 € üblich, im ganzen (Gehaltsmonat|Monat) [\d.]+ €\.$/.test(categoryExplain || ""), categoryExplain);
    await offCategory();

    // ------------------------------------------------------------------ Budgets: the sum exactly as the server gives it
    let mainName = "";
    const offBudgetPage = await rewrite(page, "/api/budgets", (d) => {
      const main = d.items?.[0];
      if (!main) return d;
      mainName = main.name;
      d.items.push({ ...main, category_id: 990001, name: "Lieferdienst", key: "lieferdienst", amount: 6000, available: 6000, spent: 7000, left: -1000,
        ratio: 7000 / 6000, state: "over", nested_in: main.category_id });
      d.total = { available: 100000, spent: 25000, left: 75000, count: d.items.length - 1 };
      return d;
    });
    await go(page, "#/ausgaben/budgets", ".bu-hero .hero-value");
    const budgets = norm(await page.evaluate(() => ({
      hero: document.querySelector("#view .bu-hero .hero-value .sr-only")?.textContent,
      nested: [...document.querySelectorAll("#view .bu-row")].map((r) => r.querySelector(".meta")?.textContent || "").find((m) => /zählt\sbei/.test(m)) || "",
      pair: (() => {
        const [bar, timeBar] = document.querySelectorAll("#view .bu-pair .mp-row .meter");
        const fill = bar?.querySelector("span");
        const timeFill = timeBar?.querySelector("span");
        return bar && fill ? {
          over: bar.classList.contains("over"), warn: bar.classList.contains("warn"), neutral: bar.classList.contains("neutral"),
          share: fill.getBoundingClientRect().width / bar.getBoundingClientRect().width,
          time: timeFill ? timeFill.getBoundingClientRect().width / timeBar.getBoundingClientRect().width : null,
        } : null;
      })(),
    })));
    check("budgets_hero_total_from_server", /^750,00 Euro|^750 Euro/.test(budgets.hero || ""), JSON.stringify(budgets));
    check("budgets_nested_row_explained", budgets.nested.includes(`zählt bei ${mainName} mit`), JSON.stringify({ ...budgets, mainName }));
    // W18: the Geld bar (25 % of the money spent overall) takes its colour from the overall pace, not from the one
    // budget that is over: graphite while Geld ≤ Zeit, amber when the money goes faster than the time.
    const pace = budgets.pair && budgets.pair.time !== null ? (budgets.pair.share <= budgets.pair.time + 0.005 ? "neutral" : "warn") : "";
    check("budgets_pair_state_from_pace", Boolean(pace) && budgets.pair[pace] === true && !budgets.pair.over && budgets.pair.share > 0.2 && budgets.pair.share < 0.3,
      JSON.stringify(budgets));
    await offBudgetPage();

    // ------------------------------------------------------------------ Buchungen: the note goes with the new booking
    const writes = [];
    const onRequest = (request) => {
      const path = new URL(request.url()).pathname;
      if (/^\/api\/transactions/.test(path) && request.method() !== "GET") writes.push({ method: request.method(), path, body: request.postData() });
    };
    page.on("request", onRequest);
    await go(page, "#/buchungen", "[data-action=bk-add]");
    await page.locator("#view [data-action=bk-add]:visible").first().click();
    await page.waitForSelector(".bk-sheet input[name=amount]");
    await page.fill(".bk-sheet input[name=amount]", "12,50");
    await page.fill(".bk-sheet input[name=counterparty]", "Wochenmarkt I3");
    await page.fill(".bk-sheet input[name=note]", "Notiz aus dem Test");
    // SW-02: no bank account is preselected any more – the test chooses one, as the owner would.
    await page.click('.bk-sheet [data-bk-pick="account"]');
    await page.waitForSelector(".sheet .pick-list [data-pick]");
    await page.locator(".sheet .pick-list [data-pick]").first().click();
    await page.waitForFunction(() => !/Bitte wählen/.test(document.querySelector(".bk-sheet [data-bk-account]")?.textContent || ""), null, { timeout: 5000 }).catch(() => {});
    const saved = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/transactions" && r.request().method() === "POST");
    await page.click(".bk-sheet [data-sheet-trail]");
    const created = await (await saved).json().catch(() => null);
    await page.waitForTimeout(600);
    page.off("request", onRequest);
    const post = writes.find((w) => w.method === "POST");
    const body = post ? JSON.parse(post.body || "{}") : {};
    check("buchungen_note_in_post", body.note === "Notiz aus dem Test" && body.counterparty === "Wochenmarkt I3", JSON.stringify(writes));
    check("buchungen_no_second_patch", writes.length === 1, JSON.stringify(writes));
    const stored = created?.id ? await api(page, "GET", `/api/transactions/${Number(created.id)}`) : null;
    check("buchungen_note_stored", stored?.json?.note === "Notiz aus dem Test", JSON.stringify(stored));

    // ------------------------------------------------------------------ Einstellungen: version in the footer
    const settings = (await api(page, "GET", "/api/settings")).json || {};
    await go(page, "#/einstellungen", ".ms-footer");
    const footer = await text(page, "#view .ms-footer");
    check("einstellungen_footer_version", typeof settings.version === "string" && footer.startsWith(`Kassensturz ${settings.version} · Deine Daten liegen nur auf deinem Mac.`), footer);
    let offSettings = await rewrite(page, "/api/settings", (d) => Object.assign(d, { version: "<img src=x onerror=alert(1)>" }));
    await go(page, "#/buchungen", ".tx-row, .empty-state");
    await go(page, "#/einstellungen", ".ms-footer");
    const odd = norm(await page.evaluate(() => ({ footer: document.querySelector("#view .ms-footer")?.textContent.trim(), img: document.querySelectorAll("#view img").length })));
    check("einstellungen_footer_odd_version_left_out", odd.footer.startsWith("Kassensturz · Deine Daten") && odd.img === 0, JSON.stringify(odd));
    await offSettings();

    await go(page, "#/einstellungen/berechnung", "[data-seg=ms-saver]");
    const saver = await page.evaluate(() => [...document.querySelectorAll("#view [data-seg=ms-saver] [role=tab], #view [data-seg=ms-saver] button")].map((b) => b.textContent.trim()));
    check("berechnung_saver_allowance_control", saver.join("|") === "1.000 €|2.000 €", JSON.stringify(saver));

    // ------------------------------------------------------------------ Sicherheit: neutral checks and the read-only device list
    await go(page, "#/einstellungen/sicherheit", ".ms-summary");
    // W02: the order, the Mac-only settings in one sheet, commands only in the shared block (lead decisions 6, 7).
    const layout = norm(await page.evaluate(() => {
      const heads = [...document.querySelectorAll("#view h2.group-head")].map((h) => h.textContent.trim());
      const prose = [...document.querySelectorAll("#view .meta, #view .ms-fix, #view .section-foot, #view .ms-summary-text")].map((e) => e.textContent);
      return {
        heads,
        notfallBeforeDevices: heads.indexOf("Notfall-Sperre") >= 0 && heads.indexOf("Notfall-Sperre") < heads.indexOf("Angemeldete Geräte"),
        inlineCommand: prose.filter((t) => /kassensturz [a-z]/.test(t)),
        blocks: [...document.querySelectorAll("#view .cmd-block code.cmd-text")].map((c) => c.textContent.trim()),
        copy: [...document.querySelectorAll("#view .cmd-copy[data-cmd-copy]")].map((b) => b.getAttribute("aria-label")),
        macRow: Boolean(document.querySelector("#view [data-action=ms-mac]")),
        noChevron: !document.querySelector("#view [data-action=ms-mac] .chev"),
      };
    }));
    check("sicherheit_order_notfall_first", layout.notfallBeforeDevices && layout.macRow && layout.noChevron, JSON.stringify(layout));
    check("sicherheit_commands_only_in_blocks", layout.inlineCommand.length === 0 && layout.blocks.includes("kassensturz entsperren")
      && layout.blocks.every((b) => /^kassensturz [a-z0-9 -]+$/.test(b)) && layout.copy.every((l) => /^Befehl kassensturz .+ kopieren$/.test(l || "")), JSON.stringify(layout));
    const openMac = async () => {
      await page.click("#view [data-action=ms-mac]");
      await page.waitForSelector(".ms-mac-sheet .ms-mac");
      await page.waitForTimeout(300);
    };
    const closeSheet = async () => {
      await page.keyboard.press("Escape");
      await page.waitForTimeout(400);
    };
    await openMac();
    const macSheet = norm(await page.evaluate(() => ({
      heads: [...document.querySelectorAll(".ms-mac-sheet h2.group-head")].map((h) => h.textContent.trim()),
      blocks: [...document.querySelectorAll(".ms-mac-sheet code.cmd-text")].map((c) => c.textContent.trim()),
      note: [...document.querySelectorAll(".ms-mac-sheet .item .meta")].map((m) => m.textContent.trim()).find((t) => /Freigegebene Geräte/.test(t)) || "",
    })));
    await closeSheet();
    check("sicherheit_mac_sheet", macSheet.heads.join("|") === "Passwort ändern|Nach einem Neustart|Freigegebene Geräte|Selbstprüfung"
      && macSheet.blocks.includes("kassensturz passwort") && macSheet.blocks.includes("kassensturz check"), JSON.stringify(macSheet));
    const real = norm(await page.evaluate(() => ({
      neutral: [...document.querySelectorAll("#view .ms-check")].filter((r) => r.querySelector(".ms-dot-neutral")).map((r) => r.querySelector(".title")?.textContent.trim()),
    })));
    real.note = macSheet.note;
    // Not-applicable rows are „–“ (OWN-16): Yahoo receipts, and without a bank connection Bankfreigabe,
    // Enable-Banking-Application and, without a list, Umstiegs-Liste.
    check("sicherheit_neutral_check_dash", real.neutral.some((t) => /Yahoo/.test(t))
      && real.neutral.every((t) => /Yahoo|Bankfreigabe|Enable-Banking-Application|Umstiegs-Liste/.test(t)), JSON.stringify(real));
    check("sicherheit_devices_note", real.note === "Freigegebene Geräte gibt es nur in der Installation auf deinem Mac.", JSON.stringify(real));
    const seen = await daysAgo(page, 1);
    const offStatus = await rewrite(page, "/api/security/status", (d) => {
      d.devices = [{ name: "iPhone von Max", os: "iOS", this_mac: false, last_seen: seen }, { name: "mac-mini", os: "macOS", this_mac: true, last_seen: null }];
      d.devices_note = null;
      d.checks.push({ id: "probe", status: "warn", title: "Testprüfung", detail: "Nur ein Test.", fix: "", effect: "warn", neutral: true });
      return d;
    });
    await go(page, "#/buchungen", ".tx-row, .empty-state");
    await go(page, "#/einstellungen/sicherheit", ".ms-summary");
    await openMac();
    const devices = norm(await page.evaluate(() => ({
      rows: [...document.querySelectorAll(".ms-mac-sheet .ms-device")].map((r) => ({ title: r.querySelector(".title")?.textContent.trim(), meta: r.querySelector(".meta")?.textContent.trim(),
        controls: r.querySelectorAll("button, a, input").length })),
      probe: [...document.querySelectorAll("#view .ms-check")].find((r) => /Testprüfung/.test(r.textContent))?.querySelector(".status-dot")?.className || "",
    })));
    await closeSheet();
    check("sicherheit_devices_listed_read_only", devices.rows.length === 2 && devices.rows[0].title === "iPhone von Max" && /^iOS · zuletzt /.test(devices.rows[0].meta || "")
      && devices.rows[1].meta === "Dieser Mac · macOS" && devices.rows.every((r) => r.controls === 0), JSON.stringify(devices));
    check("sicherheit_neutral_only_when_ok", /warning/.test(devices.probe) && !/neutral/.test(devices.probe), JSON.stringify(devices));
    await offStatus();

    // ------------------------------------------------------------------ Import: no sample account as Zielkonto (W01, lead decision 10)
    const allAccounts = (await api(page, "GET", "/api/accounts")).json || [];
    const demoNames = allAccounts.filter((a) => a.demo === 1 || a.demo === true).map((a) => a.name);
    await go(page, "#/einstellungen/import?account=1", "[data-action=ms-target]");
    const preset = await text(page, "#view [data-action=ms-target] .value");
    const importFoot = await text(page, "#view .ms-block .section-foot");
    await page.click("#view [data-action=ms-target]");
    await page.waitForSelector(".popover .menu-item");
    const targets = await page.evaluate(() => [...document.querySelectorAll(".popover .menu-item")].map((b) => b.textContent.trim()));
    await page.keyboard.press("Escape");
    await page.waitForTimeout(300);
    check("import_target_without_demo", demoNames.length > 0 && targets[0] === "Automatisch erkennen" && !targets.some((t) => demoNames.includes(t))
      && preset === "Automatisch erkennen", JSON.stringify({ demoNames, targets, preset }));
    check("import_demo_note", /nie in den Beispielkonten/.test(importFoot || ""), importFoot);

    // ------------------------------------------------------------------ Verbindungen: Aus / 6 / 12 / 24 h and the consent length
    const connection = {
      id: 77, type: "enablebanking", name: "DKB", label: "DKB", bank: "DKB", status: "ok", status_kind: "ok", error_text: null, last_sync_at: seen,
      last_error: null, auto_sync: true, auto_hours: 12, created_at: seen, needs_authorization: true, setup_complete: true, valid_until: null,
      consent_max_days: 90, renewal_allowed: true, accounts: [], job: null,
    };
    let globalOff = false;
    const patches = [];
    const offConnections = await rewrite(page, "/api/connections", () => [{ ...connection, auto_hours: globalOff ? null : 12 }]);
    offSettings = await rewrite(page, "/api/settings", (d) => Object.assign(d, { auto_sync: !globalOff, sync_hours: 12 }));
    const settingsWrites = (route) => {
      if (route.request().method() !== "PATCH") return route.fallback();
      patches.push(route.request().postDataJSON());
      return route.fulfill({ status: 200, contentType: "application/json", body: "{\"ok\": true}" });
    };
    await page.route(`${base}/api/settings`, settingsWrites);
    await go(page, "#/konten/verbindungen", "[data-action=rhythm]");
    const rhythm = await text(page, "#view [data-action=rhythm]");
    await page.click("#view [data-action=rhythm]");
    await page.waitForSelector(".popover .menu-item");
    const options = await page.evaluate(() => [...document.querySelectorAll(".popover .menu-item")].map((b) => b.textContent.trim()));
    await page.click(".popover .menu-item:has-text('Aus')");
    await page.waitForTimeout(500);
    check("verbindungen_rhythm_shows_hours", /alle 12 Std\./.test(rhythm || ""), rhythm);
    check("verbindungen_rhythm_offers_off", options.join("|") === "Aus|Alle 6 Stunden|Alle 12 Stunden|Alle 24 Stunden", JSON.stringify(options));
    check("verbindungen_off_is_global_switch", JSON.stringify(patches[0]) === JSON.stringify({ auto_sync: false }), JSON.stringify(patches));
    await page.click("#view [data-manage='77']");
    await page.waitForSelector(".vb-manage [data-manage-body] .vb-hero");
    const manage = await page.evaluate(() => document.querySelector(".vb-manage")?.textContent.replace(/\s+/g, " ") || "");
    check("verbindungen_consent_max_days", /gilt höchstens 90 Tage/.test(manage) && !/180 Tage/.test(manage), manage.slice(0, 600));
    await page.evaluate(() => document.querySelector(".vb-manage [data-sheet-close], .vb-manage .sheet-close")?.click());
    await page.keyboard.press("Escape");
    await page.waitForTimeout(400);
    globalOff = true;
    await go(page, "#/buchungen", ".tx-row, .empty-state");
    await go(page, "#/konten/verbindungen", "[data-action=rhythm]");
    const offRow = await text(page, "#view [data-action=rhythm]");
    await page.click("#view [data-manage='77']");
    await page.waitForSelector(".vb-manage [data-manage-body] .vb-hero");
    const offHelp = await page.evaluate(() => document.querySelector(".vb-manage")?.textContent.replace(/\s+/g, " ") || "");
    check("verbindungen_off_shown", /^Abrufen ?Aus/.test(offRow || "") && /für alle Bankverbindungen aus/.test(offHelp), JSON.stringify({ offRow, help: offHelp.slice(0, 400) }));
    await page.keyboard.press("Escape");
    await page.waitForTimeout(300);
    await page.click("#view [data-action=rhythm]");
    await page.waitForSelector(".popover .menu-item");
    await page.click(".popover .menu-item:has-text('Alle 24 Stunden')");
    await page.waitForTimeout(500);
    check("verbindungen_hours_switch_on", JSON.stringify(patches[1]) === JSON.stringify({ auto_sync: true, sync_hours: 24 }), JSON.stringify(patches));
    await page.unroute(`${base}/api/settings`, settingsWrites);
    await offSettings();
    await offConnections();

    // ------------------------------------------------------------------ Verträge: the segmented control fits its labels
    await go(page, "#/vertraege", "[data-seg=vt-seg]");
    const vtSeg = await page.evaluate(() => {
      const seg = document.querySelector("#view [data-seg=vt-seg]");
      return { fit: Boolean(seg?.classList.contains("fit")), cut: [...(seg?.querySelectorAll("button") || [])].some((b) => b.scrollWidth > b.clientWidth + 1) };
    });
    check("vertraege_segmented_fits", vtSeg.fit && !vtSeg.cut, JSON.stringify(vtSeg));
    const offContract = await rewrite(page, "/api/contracts/5", (d) => Object.assign(d, { user_state: "cancelled", cancelled_at: "2026-11-20" }));
    await go(page, "#/vertraege/5", ".vt-meta");
    const marked = await text(page, "#view .vt-meta");
    check("vertraege_cancelled_at_shown", /^Als (gekündigt|beendet) markiert am 20\. Nov\./.test(marked || ""), marked);
    await offContract();

    // ------------------------------------------------------------------ Konto: made by hand, and a connection that needs the owner
    const made = await api(page, "POST", "/api/accounts", { name: "Testkasse", type: "cash" });
    await go(page, `#/konten/${Number(made.json?.id)}`, ".wallet-card");
    const institution = await text(page, "#view .wc-inst");
    check("konto_made_by_hand", made.status === 200 && institution === "Von Hand angelegt", JSON.stringify({ made, institution }));
    await go(page, "#/konten/1", ".kt-conn-row");
    const demoRow = norm(await page.evaluate(() => {
      const row = document.querySelector("#view .kt-conn-row");
      const meta = row?.querySelector(".meta");
      if (!row || !meta) return null;
      const r = row.getBoundingClientRect();
      const m = meta.getBoundingClientRect();
      return { text: meta.textContent.trim(), inside: m.right <= r.right - 8, lines: Math.round(m.height / parseFloat(getComputedStyle(meta).lineHeight)) };
    }));
    check("konto_demo_row_wraps", demoRow?.inside === true && demoRow.lines >= 2 && /Es wird nichts abgerufen\.$/.test(demoRow.text), JSON.stringify(demoRow));
    await go(page, "#/buchungen", ".tx-row, .empty-state");
    const offAccounts = await rewrite(page, "/api/accounts", (list) => list.map((a) => (a.id === 1 ? { ...a, connection_type: "enablebanking" } : a)));
    const offConn = await rewrite(page, "/api/connections", () => [{ ...connection, id: 1, status: "error", status_kind: "error", error_text: "Der letzte Abruf ist fehlgeschlagen.", last_sync_at: three }]);
    await go(page, "#/konten/1", ".kt-conn-row");
    const konto = norm(await page.evaluate(() => ({ detail: document.querySelector("#view .kt-conn-detail")?.textContent.trim(), tag: document.querySelector("#view .kt-conn-row .tag")?.textContent.trim() })));
    check("konto_attention_meta", konto.detail === "Umsätze seit 3 Tagen nicht aktualisiert." && /Abruf fehlgeschlagen/.test(konto.tag || ""), JSON.stringify(konto));
    await offAccounts();
    await offConn();

    await collectCsp(page);
    await context.close();

    // ------------------------------------------------------------------ Test copy: bank connections are off there
    const test = await newPage(browser);
    await rewrite(test.page, "/api/auth/state", (d) => Object.assign(d, { test_instance: true }));
    await rewrite(test.page, "/api/onboarding", (d) => Object.assign(d, { test_instance: true }));
    await login(test.page, "#/konten/verbindungen");
    await go(test.page, "#/konten/verbindungen", ".vb-connect");
    const testConnect = await test.page.evaluate(() => ({
      primary: document.querySelector("#view .vb-connect")?.classList.contains("primary"),
      note: /In der Testversion sind Bankverbindungen aus/.test(document.querySelector("#view .vb-empty, #view .vb-list")?.textContent || ""),
    }));
    check("verbindungen_test_copy_not_primary", testConnect.primary === false, JSON.stringify(testConnect));
    // Sicherheit on the test copy (lead decision 3): Notfall-Sperre and „Auf allen Geräten abmelden" are off, never sent.
    await rewrite(test.page, "/api/security/status", (d) => Object.assign(d, { mode: "test-instance" }));
    const sent = [];
    test.page.on("request", (r) => {
      if (/^\/api\/(emergency|logout-everywhere)/.test(new URL(r.url()).pathname) && r.method() === "POST") sent.push(r.url());
    });
    await go(test.page, "#/einstellungen/sicherheit", ".ms-summary");
    const testSecurity = norm(await test.page.evaluate(() => ({
      off: [...document.querySelectorAll("#view .ms-off")].map((r) => ({ text: r.textContent.trim(), disabled: r.getAttribute("aria-disabled") })),
      actions: document.querySelectorAll("#view [data-action=ms-emergency], #view [data-action=ms-everywhere]").length,
      foot: [...document.querySelectorAll("#view .section-foot")].map((f) => f.textContent.trim()).filter((t) => /In der Testversion ausgeschaltet/.test(t)).length,
    })));
    for (const row of await test.page.$$("#view .ms-off")) await row.click().catch(() => {});
    await test.page.waitForTimeout(400);
    check("sicherheit_test_copy_off", testSecurity.off.length === 2 && testSecurity.off.every((r) => r.disabled === "true") && testSecurity.actions === 0
      && testSecurity.foot === 2 && sent.length === 0, JSON.stringify({ testSecurity, sent }));
    await collectCsp(test.page);
    await test.context.close();
  } catch (error) {
    errors.push(`test: ${error && error.stack ? error.stack.split("\n").slice(0, 3).join(" | ") : error}`);
  } finally {
    await browser.close();
  }
  process.stdout.write(JSON.stringify({ checks, csp, errors }));
})();
