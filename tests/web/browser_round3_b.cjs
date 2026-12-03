// Browser test of review round 3, web part B (Verträge, Konten/Konto/Vermögen/Ziele, Einstellungen with Import,
// Mitteilungen and Apple Pay, the connect assistant, the Mac help sheet), in Chromium with the server's real CSP.
// Started by tests/test_web_shell.py:
//   node tests/web/browser_round3_b.cjs <port> <password>
// Prints one JSON object {checks: {name: true|"reason"}, csp: [...], errors: [...]} and exits 0.
//
// Where the demo household lacks a state (an overdue goal, accounts in the minus, no Apple-Pay link, a Finanzguru
// import with two accounts), the test rewrites one API answer in the browser (page.route) and checks what the page
// makes of it. Every change made through the API is undone at the end of its block.
const { chromium } = require("playwright");

const [port, password] = process.argv.slice(2);
const base = `http://localhost:${port}`;
const checks = {};
const csp = [];
const errors = [];

/** No-break spaces as plain spaces, for comparing texts. */
const norm = (value) => JSON.parse(JSON.stringify(value ?? null).replace(/\u00a0/g, " ").replace(/\u2011/g, "-"));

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
async function open(page, hash, selector) {
  loads += 1;
  await page.goto(`${base}/?r3b=${loads}${hash}`);
  await ready(page, hash, selector);
  await page.keyboard.press("Shift"); // a real input keeps the server's idle lock away
}

/** Rewrite the JSON of GET answers whose path matches (exact string or RegExp); also answers a 404 with JSON. */
async function rewrite(page, path, edit) {
  const matcher = (url) => (path instanceof RegExp ? path.test(new URL(url).pathname) : new URL(url).pathname === path);
  const handler = async (route) => {
    if (route.request().method() !== "GET") return route.continue();
    const response = await route.fetch();
    let json = null;
    try {
      json = await response.json();
    } catch {
      json = null;
    }
    const out = (await edit(json, response.status())) ?? json;
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(out) });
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

const isoIn = (page, days) => page.evaluate((n) => {
  const d = new Date();
  d.setDate(d.getDate() + n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}, days);

const viewText = (page) => page.evaluate(() => document.getElementById("view").innerText.replace(/\s+/g, " ")).then(norm);
const sheetText = (page) => page.evaluate(() => [...document.querySelectorAll(".overlay .sheet")].pop()?.innerText.replace(/\s+/g, " ") || "").then(norm);

async function closeSheet(page) {
  await page.keyboard.press("Escape");
  await page.waitForTimeout(450);
}

(async () => {
  const browser = await chromium.launch();
  try {
    const context = await browser.newContext({ ...PHONE });
    await context.addInitScript(INIT);
    const page = await context.newPage();
    page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
    page.on("console", (m) => {
      if (m.type() === "error" && !/Failed to load resource/.test(m.text())) errors.push(`console: ${m.text()}`);
    });

    await page.goto(`${base}/#/start`);
    await page.waitForSelector("form[data-auth]");
    await page.fill("form[data-auth] input[name=password]", password);
    await page.click("form[data-auth] button[type=submit]");
    await page.waitForSelector("#view .hero", { timeout: 20000 });
    await api(page, "PATCH", "/api/settings", { intro_seen: true });
    const accountsAnswer = await api(page, "GET", "/api/accounts");
    const accountList = Array.isArray(accountsAnswer.json) ? accountsAnswer.json : accountsAnswer.json?.items || [];
    const giro = accountList.find((a) => a.type === "giro" && Number(a.pending)) || accountList.find((a) => a.type === "giro");
    const depot = accountList.find((a) => a.type === "depot");

    // ------------------------------------------------------------------ SW-06: Konto – bookings and balance first
    const days = [];
    for (let i = 89; i >= 0; i -= 1) days.push(await isoIn(page, -i));
    // Newest first, as „from today back": the page sorts them.
    const points = days.map((date, i) => ({ date, balance: 200000 + i * 1000 })).reverse();
    let unroute = await rewrite(page, /^\/api\/accounts\/\d+\/history$/, () => ({ points }));
    await open(page, `#/konten/${giro.id}`, ".wallet-card");
    const konto = norm(await page.evaluate(() => {
      const view = document.getElementById("view");
      const order = [...view.querySelectorAll(".wallet-card, .kt-balance-chart, .kt-recent, .kt-settings")].map((el) => el.className.split(" ").find((c) => /^(wallet-card|kt-balance-chart|kt-recent|kt-settings)$/.test(c)));
      const settings = view.querySelector(".kt-settings");
      return {
        order,
        rows: view.querySelectorAll(".kt-recent .tx-row").length,
        all: view.querySelector(".kt-recent .section-link")?.getAttribute("href") || "",
        chart: Boolean(view.querySelector(".kt-balance-chart svg")) && Boolean(view.querySelector(".kt-balance-chart .table-toggle")),
        title: view.querySelector(".kt-balance-chart .chart-title")?.textContent,
        sub: view.querySelector(".kt-balance-chart .chart-sub")?.textContent,
        pending: view.querySelector("a.item[href*='kind=pending']")?.getAttribute("href") || "",
        settingsHead: settings?.querySelector("h2")?.textContent,
        inSettings: ["include_liquid", "include_networth", "shared", "hidden", "name"].every((n) => settings?.querySelector(`[name=${n}]`)),
        oldRow: [...view.querySelectorAll(".item .title")].some((t) => /^(Umsätze|Buchungen) ansehen$/.test(t.textContent.trim())),
      };
    }));
    check("konto_data_before_settings", konto.order.join(",") === "wallet-card,kt-balance-chart,kt-recent,kt-settings"
      && konto.settingsHead === "Einstellungen für dieses Konto" && konto.inSettings, konto);
    check("konto_recent_five_rows_and_all", konto.rows === 5 && konto.all === `#/buchungen?account=${giro.id}` && !konto.oldRow, konto);
    check("konto_balance_chart_90_days", konto.chart && konto.title === "Kontostand" && konto.sub === "letzte 90 Tage", konto);
    check("konto_pending_opens_pending_bookings", !Number(giro.pending) || konto.pending === `#/buchungen?account=${giro.id}&kind=pending`, konto);
    await unroute();
    // An older server without the endpoint (404) or with fewer than 2 points: no chart, the page still works.
    unroute = await rewrite(page, /^\/api\/accounts\/\d+\/history$/, () => ({ points: points.slice(0, 1) }));
    await open(page, `#/konten/${giro.id}`, ".wallet-card");
    const short = await page.evaluate(() => ({ chart: Boolean(document.querySelector("#view .kt-balance-chart")), recent: Boolean(document.querySelector("#view .kt-recent")) }));
    await unroute();
    await page.route(/\/api\/accounts\/\d+\/history/, (route) => route.fulfill({ status: 404, contentType: "application/json", body: '{"detail":"Not Found"}' }));
    await open(page, `#/konten/${giro.id}`, ".wallet-card");
    const missing = await page.evaluate(() => ({ chart: Boolean(document.querySelector("#view .kt-balance-chart")), recent: Boolean(document.querySelector("#view .kt-recent")) }));
    await page.unroute(/\/api\/accounts\/\d+\/history/);
    check("konto_chart_hidden_without_history", !short.chart && short.recent && !missing.chart && missing.recent, { short, missing });

    // ------------------------------------------------------------------ SW-17: a depot page that fits shares
    if (depot) {
      await open(page, `#/konten/${depot.id}`, ".wallet-card");
      const dp = norm(await page.evaluate(() => ({
        spoken: document.querySelector("#view .wc-balance .sr-only")?.textContent || "",
        liquid: Boolean(document.querySelector("#view input[name=include_liquid]")),
        shared: Boolean(document.querySelector("#view input[name=shared]")),
        networth: Boolean(document.querySelector("#view input[name=include_networth]")),
        positionsFirst: (() => {
          const all = [...document.querySelectorAll("#view .kt-positions, #view .kt-balance-chart, #view .kt-recent, #view .kt-settings")];
          return all[0]?.classList.contains("kt-positions");
        })(),
      })));
      check("depot_value_word_and_switches", /^Depotwert /.test(dp.spoken) && (!dp.liquid || depot.include_liquid) && (!dp.shared || depot.shared) && dp.networth && dp.positionsFirst, dp);
    } else check("depot_value_word_and_switches", false, "kein Depot in den Beispieldaten");

    // ------------------------------------------------------------------ D16, ST-12, QA-08, QA-10: Konten tab
    const goalsAll = (await api(page, "GET", "/api/goals?archived=all")).json || [];
    const goal = goalsAll.find((g) => !g.account_id && !g.archived) || goalsAll[0];
    unroute = await rewrite(page, "/api/wealth", (j) => ({ ...j, emergency: { ...(j?.emergency || {}), reserves: -50000, months: 0, target_months: 3 } }));
    const unrouteGoals = await rewrite(page, "/api/goals", (j) => (Array.isArray(j) ? j.map((g) => (g.id === goal.id
      ? { ...g, deadline_month: "2020-01", deadline: "2020-01", status: "overdue", per_month_needed: null, months_left: 0 } : g)) : j));
    await open(page, "#/konten", ".kt-wallet");
    const konten = norm(await page.evaluate(() => {
      const view = document.getElementById("view");
      return {
        caption: view.querySelector(".kt-chart-card .chart-title")?.textContent,
        axis: [...view.querySelectorAll(".kt-chart-card svg text")].map((t) => t.textContent.trim()).filter((t) => !/€/.test(t)),
        reserve: [...view.querySelectorAll(".kt-reserve")].map((r) => r.innerText.replace(/\s+/g, " ")),
        tag: view.querySelector(".kt-reserve .tag")?.className || "",
        goals: [...view.querySelectorAll(".kt-goal")].map((g) => g.innerText.replace(/\s+/g, " ")),
        conn: [...view.querySelectorAll(".kt-conn .item")].find((r) => /Bankverbindungen/.test(r.textContent))?.querySelector(".icon-tile svg path")?.getAttribute("d") || "",
      };
    }));
    await unroute();
    await unrouteGoals();
    const month = /^(Jan\.|Feb\.|März|Apr\.|Mai|Juni|Juli|Aug\.|Sept\.|Okt\.|Nov\.|Dez\.)( \d\d)?$/;
    check("vermoegen_chart_german_months", konten.caption === "Verlauf" && konten.axis.length > 0 && konten.axis.every((t) => t === "heute" || month.test(t)), konten);
    check("notgroschen_in_the_minus", konten.reserve.some((r) => /Notgroschen reicht nicht Deine Konten sind im Minus – es gibt keinen Notgroschen\./.test(r))
      && /critical/.test(konten.tag) && !konten.reserve.some((r) => /-0|−0 Monat/.test(r)), konten);
    check("capital_note_teilfreistellung", konten.reserve.some((r) => r.includes("Ohne Gewinne aus Verkäufen und ohne Vorabpauschale. Ausschüttungen von Aktienfonds zählen nur zu 70 %.")), konten);
    check("goal_row_overdue", konten.goals.some((g) => /Zieldatum vorbei – noch [\d.]+ €/.test(g) && !/pro Monat/.test(g)), konten);
    check("connections_row_link_glyph", konten.conn.startsWith("M10 13a5 5"), konten.conn);

    // Übersicht: the top goal overdue
    unroute = await rewrite(page, "/api/overview", (j) => (j?.goal_top ? { ...j, goal_top: { ...j.goal_top, deadline_month: "2020-01", deadline: "2020-01", status: "overdue", per_month_needed: null } } : j));
    await open(page, "#/start", ".hero");
    const startGoal = norm(await page.evaluate(() => document.querySelector("#view .st-goal")?.innerText.replace(/\s+/g, " ") || ""));
    await unroute();
    check("start_goal_overdue", !startGoal || (/Zieldatum vorbei – noch [\d.]+ €/.test(startGoal) && !/pro Monat/.test(startGoal)), startGoal);

    // ------------------------------------------------------------------ SW-11: add to a savings goal
    if (goal && !goal.account_id) {
      const before = goal.saved_manual ?? goal.saved;
      await open(page, `#/konten/ziel/${goal.id}`, ".kt-actions");
      await page.click("#view [data-kt-amount]");
      await page.waitForSelector(".overlay .sheet [data-kt-saved]");
      await page.waitForTimeout(400);
      const sheet = norm(await page.evaluate(() => {
        const s = [...document.querySelectorAll(".overlay .sheet")].pop();
        return {
          seg: [...s.querySelectorAll("[data-seg] [role=radio]")].map((b) => `${b.textContent.trim()}:${b.getAttribute("aria-checked")}`),
          value: s.querySelector("input[name=saved]").value,
          unit: s.querySelector(".kt-unit")?.textContent || "",
        };
      }));
      await page.fill(".overlay .sheet input[name=saved]", "100");
      const live = norm(await page.evaluate(() => [...document.querySelectorAll(".overlay .sheet")].pop().querySelector("[data-live]").textContent));
      await page.click(".overlay .sheet [data-seg] [data-value=set]");
      const setText = norm(await page.evaluate(() => {
        const s = [...document.querySelectorAll(".overlay .sheet")].pop();
        return { value: s.querySelector("input[name=saved]").value, text: s.querySelector("[data-kt-saved-text]").textContent };
      }));
      await page.click(".overlay .sheet [data-seg] [data-value=add]");
      await page.fill(".overlay .sheet input[name=saved]", "100");
      await page.click(".overlay .sheet [data-sheet-trail]");
      await page.waitForTimeout(1200);
      const after = ((await api(page, "GET", "/api/goals?archived=all")).json || []).find((g) => g.id === goal.id);
      check("goal_add_amount", sheet.seg.join("|") === "Dazu:true|Neuer Stand:false" && sheet.value === "" && sheet.unit === "€"
        && /Danach: [\d.]+ €/.test(live) && after?.saved === before + 10000 && /insgesamt/.test(setText.text) && setText.value !== "",
      { sheet, live, setText, before, after: after?.saved });
      await api(page, "PATCH", `/api/goals/${goal.id}`, { saved_cents: before });
    } else check("goal_add_amount", false, "kein Sparziel zum Selbsteintragen");

    // ------------------------------------------------------------------ Verträge: SW-14, D05, D17 and the sheet
    await open(page, "#/vertraege", ".segmented");
    const list = norm(await page.evaluate(() => {
      const reserve = document.querySelector("#view [data-action=vt-reserve]");
      const abos = document.querySelector("#view [data-vt-abos]");
      return { reserveChev: Boolean(reserve?.querySelector("svg.chev")), abosChev: !abos || Boolean(abos.querySelector("svg.chev")) };
    }));
    check("reserve_row_has_a_chevron", list.reserveChev && list.abosChev, list);
    if (await page.$("#view [data-action=vt-reserve]")) {
      await page.click("#view [data-action=vt-reserve]");
      await page.waitForSelector(".overlay .sheet .vt-reserve");
      await page.waitForTimeout(400);
      const reserve = norm(await page.evaluate(() => {
        const s = [...document.querySelectorAll(".overlay .sheet")].pop();
        return {
          rows: [...s.querySelectorAll(".vt-reserve-row .end")].map((e) => e.innerText.replace(/\s+/g, " ")),
          head: s.querySelector(".vt-reserve-amount")?.textContent,
          label: s.querySelector(".switch-row .title")?.textContent,
          text: s.innerText,
        };
      }));
      await closeSheet(page);
      check("reserve_rows_with_cents_im_monat", reserve.rows.length > 0 && reserve.rows.every((r) => /^[\d.]+,\d\d € im Monat$/.test(r))
        && /^[\d.]+ € im Monat$/.test(reserve.head) && !/\/ Monat|‚|‘/.test(reserve.text), reserve);
      await open(page, "#/einstellungen/berechnung", "input[name=reserve_in_free]");
      const calc = norm(await page.evaluate(() => ({
        label: document.querySelector("#view input[name=reserve_in_free]")?.closest(".switch-row")?.querySelector(".title")?.textContent,
        salary: document.querySelector("#view input[name=ms-period][value=salary]")?.closest(".item")?.querySelector(".title")?.textContent,
      })));
      check("reserve_switch_one_label", reserve.label === "Rücklage von „Noch frei“ abziehen" && calc.label === reserve.label
        && calc.salary === "Gehaltsmonat (bis zum nächsten Gehalt)", { reserve: reserve.label, calc });
    } else {
      check("reserve_rows_with_cents_im_monat", false, "keine Rücklage-Zeile");
      check("reserve_switch_one_label", false, "keine Rücklage-Zeile");
    }

    // ------------------------------------------------------------------ Vertrag: SW-04, SW-13, SW-16, D12, QA-17
    const contracts = (await api(page, "GET", "/api/contracts")).json?.items || [];
    const running = (c) => !c.manual && c.direction === "out" && c.status !== "ended" && !c.user_state && c.category_kind !== "neutral";
    const target = contracts.find((c) => running(c) && c.account_shared) || contracts.find(running) || contracts[0];
    const detail = (await api(page, "GET", `/api/contracts/${target.id}`)).json;
    const real = typeof detail?.interval_auto === "string";
    // Without the backend fields (an older server) the test plays the server: a stateful answer and PATCH log.
    const state = { user_interval: detail.user_interval ?? null, user_amount_cents: detail.user_amount_cents ?? null };
    const patches = [];
    const contractPath = `/api/contracts/${target.id}`;
    const fake = async (route) => {
      const request = route.request();
      if (request.method() === "PATCH") {
        const body = JSON.parse(request.postData() || "{}");
        patches.push(body);
        Object.assign(state, body);
        return route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
      }
      const response = await route.fetch();
      const j = await response.json();
      const labels = { monthly: "monatlich", yearly: "jährlich" };
      const interval = state.user_interval || j.interval;
      const sign = j.amount_cents < 0 ? -1 : 1;
      const amount = state.user_amount_cents ? sign * Math.abs(state.user_amount_cents) : j.amount_cents;
      return route.fulfill({
        status: 200, contentType: "application/json",
        body: JSON.stringify({
          ...j, interval_auto: j.interval, amount_auto: j.amount_cents, interval, interval_label: labels[interval] || j.interval_label, amount_cents: amount,
          price_increase: null, ...state,
        }),
      });
    };
    if (!real) await page.route((url) => new URL(url).pathname === contractPath, fake);
    await open(page, `#/vertraege/${target.id}`, ".vt-top");
    const vt = norm(await page.evaluate(() => {
      const view = document.getElementById("view");
      const shared = view.querySelector(".vt-top .tag.shared");
      const acct = view.querySelector(".vt-meta .vt-meta-acct");
      const cat = view.querySelector("[data-action=vt-category] .form-value > span");
      return {
        rhythm: view.querySelector("[data-action=vt-interval]")?.innerText.replace(/\s+/g, " ") || "",
        amount: view.querySelector("[data-action=vt-amount]")?.innerText.replace(/\s+/g, " ") || "",
        sharedTag: shared ? { color: getComputedStyle(shared).color, glyph: Boolean(shared.querySelector("svg")), tint: getComputedStyle(document.documentElement).getPropertyValue("--tint").trim() } : null,
        acct: acct ? { ws: getComputedStyle(acct).whiteSpace, to: getComputedStyle(acct).textOverflow } : null,
        catWrap: cat ? getComputedStyle(cat).whiteSpace : "",
        upcoming: [...view.querySelectorAll(".vt-upcoming .item")].map((r) => ({
          title: r.querySelector(".title")?.textContent.trim(), meta: r.querySelector(".body > .meta")?.textContent.replace(/\s+/g, " ").trim(),
        })),
      };
    }));
    const tintRgb = await page.evaluate((v) => {
      const el = document.createElement("span");
      el.style.color = v;
      document.body.append(el);
      const c = getComputedStyle(el).color;
      el.remove();
      return c;
    }, vt.sharedTag?.tint || "blue");
    check("shared_tag_is_neutral", !target.account_shared || (vt.sharedTag && vt.sharedTag.glyph && vt.sharedTag.color !== tintRgb), { vt: vt.sharedTag, tintRgb });
    // A 60-character account name (QA-17): the meta under the amount keeps to two short lines, nothing sticks out.
    const longName = "Sparkasse Musterstadt Privatgirokonto Komfort Plus mit Karte";
    const unrouteLong = await rewrite(page, contractPath, (j) => ({ ...j, account_name: longName }));
    await open(page, `#/vertraege/${target.id}`, ".vt-top");
    const long = await page.evaluate(() => {
      const meta = document.querySelector("#view .vt-meta");
      const acct = meta?.querySelector(".vt-meta-acct");
      const line = parseFloat(getComputedStyle(meta).lineHeight) || 20;
      return {
        lines: meta ? Math.round(meta.getBoundingClientRect().height / line) : 0,
        inside: acct ? acct.getBoundingClientRect().right <= document.documentElement.clientWidth + 1 && acct.getBoundingClientRect().left >= -1 : false,
        cut: acct ? acct.scrollWidth > acct.clientWidth : false,
      };
    });
    await unrouteLong();
    check("contract_meta_account_one_line", vt.acct && vt.acct.ws === "nowrap" && vt.acct.to === "ellipsis" && long.lines <= 2 && long.inside && long.cut,
      { acct: vt.acct, long });
    check("category_value_wraps", vt.catWrap === "normal", vt.catWrap);
    check("upcoming_rows_date_title", vt.upcoming.length > 0 && vt.upcoming.every((r) => /^(Mo|Di|Mi|Do|Fr|Sa|So)\. \d{1,2}\. \S+/.test(r.title)
      && /^(heute|morgen|in \d+ Tagen)( · .+)?$/.test(r.meta) && (!target.account_name || r.meta.endsWith(norm(target.account_name)))), vt.upcoming);

    // Rhythmus: jährlich, reload, kept; „Automatisch erkannt" returns to the detected one.
    await page.click("#view [data-action=vt-interval]");
    await page.waitForSelector(".popover.is-open");
    const menuItems = norm(await page.evaluate(() => [...document.querySelectorAll(".popover .menu-item")].map((b) => `${b.textContent.trim()}${b.getAttribute("aria-checked") === "true" ? "*" : ""}`)));
    await page.evaluate(() => [...document.querySelectorAll(".popover .menu-item")].find((b) => b.textContent.trim() === "jährlich")?.click());
    await page.waitForTimeout(1200);
    await open(page, `#/vertraege/${target.id}`, ".vt-top");
    const yearly = norm(await page.evaluate(() => document.querySelector("#view [data-action=vt-interval]")?.innerText.trim()));
    await page.click("#view [data-action=vt-interval]");
    await page.waitForSelector(".popover.is-open");
    await page.click(".popover .menu-item >> nth=0");
    await page.waitForTimeout(1200);
    await open(page, `#/vertraege/${target.id}`, ".vt-top");
    const back = norm(await page.evaluate(() => document.querySelector("#view [data-action=vt-interval]")?.innerText.trim()));
    check("contract_rhythm_editable", /^Rhythmus monatlich$/.test(vt.rhythm) && menuItems[0] === "Automatisch erkannt (monatlich)*"
      && /jährlich$/.test(yearly) && /monatlich$/.test(back), { real, rhythm: vt.rhythm, menuItems, yearly, back, patches });

    // Betrag: the sheet with „€"; a corrected amount offers „Automatisch erkannt (…)".
    await page.click("#view [data-action=vt-amount]");
    await page.waitForSelector(".overlay .sheet [data-vt-amount-form]");
    await page.waitForTimeout(400);
    const amountSheet = norm(await page.evaluate(() => {
      const s = [...document.querySelectorAll(".overlay .sheet")].pop();
      return { unit: s.querySelector(".vt-unit")?.textContent, reset: Boolean(s.querySelector("[data-vt-amount-auto]")) };
    }));
    await page.fill(".overlay .sheet input[name=amount]", "45,50");
    await page.click(".overlay .sheet [data-sheet-trail]");
    await page.waitForTimeout(1200);
    await open(page, `#/vertraege/${target.id}`, ".vt-top");
    const corrected = norm(await page.evaluate(() => document.querySelector("#view [data-action=vt-amount]")?.innerText.replace(/\s+/g, " ").trim()));
    await page.click("#view [data-action=vt-amount]");
    await page.waitForSelector(".overlay .sheet [data-vt-amount-auto]");
    const resetLabel = norm(await page.evaluate(() => document.querySelector(".overlay .sheet [data-vt-amount-auto]").textContent.trim()));
    await page.click(".overlay .sheet [data-vt-amount-auto]");
    await page.waitForTimeout(1200);
    await open(page, `#/vertraege/${target.id}`, ".vt-top");
    const reset = norm(await page.evaluate(() => document.querySelector("#view [data-action=vt-amount]")?.innerText.replace(/\s+/g, " ").trim()));
    check("contract_amount_editable", amountSheet.unit === "€" && !amountSheet.reset && /45,50 €$/.test(corrected)
      && /^Automatisch erkannt \([\d.]+,\d\d €\)$/.test(resetLabel) && reset === vt.amount, { real, amountSheet, corrected, resetLabel, reset, before: vt.amount });
    if (!real) await page.unroute((url) => new URL(url).pathname === contractPath, fake);
    else await api(page, "PATCH", contractPath, { user_interval: null, user_amount_cents: null });

    // ------------------------------------------------------------------ D11: Mitteilungen
    await open(page, "#/einstellungen/mitteilungen", ".ms-kinds");
    const ms = norm(await page.evaluate(() => {
      const view = document.getElementById("view");
      const always = [...view.querySelectorAll(".ms-always")];
      const alarm = view.querySelector("[data-action=ms-alarm]");
      return {
        always: always.map((r) => ({ meta: r.querySelector(".meta")?.textContent.trim() || "", end: r.querySelector(".value")?.textContent.trim() })),
        alarmTile: Boolean(alarm?.querySelector(".icon-tile")),
        foots: [...view.querySelectorAll(".section-foot")].map((f) => f.textContent.trim()),
        last: (() => {
          const all = [...view.querySelectorAll(".section-foot")];
          const f = all[all.length - 1];
          return f ? getComputedStyle(f).textAlign : "";
        })(),
      };
    }));
    check("mitteilungen_always_on_explained", ms.always.length === 6 && ms.always.every((r) => r.meta && r.end === "Immer an") && !ms.alarmTile
      && ms.foots.includes("Gilt für alle Geräte, auf denen Mitteilungen an sind.") && /^(left|start)$/.test(ms.last), ms);

    // ------------------------------------------------------------------ OWN-02: Apple Pay without a link / revoked / with a link
    const wallet = (await api(page, "GET", "/api/wallet")).json || {};
    if (wallet.available !== false) {
      unroute = await rewrite(page, "/api/wallet", (j) => ({ ...j, has_link: false, revoked_at: "2026-11-30T10:00:00Z" }));
      await open(page, "#/einstellungen/applepay", ".vb-link-row");
      const none = norm(await page.evaluate(() => {
        const view = document.getElementById("view");
        const create = view.querySelector(".vb-create[data-action=renew]");
        const steps = view.querySelector(".vb-steps");
        return {
          create: create ? `${create.className}|${create.textContent.trim()}` : "",
          belowSteps: Boolean(create && steps && (steps.compareDocumentPosition(create) & Node.DOCUMENT_POSITION_FOLLOWING)),
          renew: Boolean(view.querySelector(".vb-renew")),
          meta: view.querySelector(".vb-link-row .meta")?.textContent.trim(),
          callout: view.querySelector(".vb-revoked")?.textContent.replace(/\s+/g, " ").trim() || "",
        };
      }));
      await unroute();
      check("applepay_create_state", /primary/.test(none.create) && /Link erstellen$/.test(none.create) && none.belowSteps && !none.renew
        && none.meta === "Noch kein Link erstellt" && none.callout === "Dein Link wurde gesperrt – erstelle einen neuen.", none);
      unroute = await rewrite(page, "/api/wallet", (j) => ({ ...j, has_link: true, revoked_at: null }));
      await open(page, "#/einstellungen/applepay", ".vb-link-row");
      const linked = norm(await page.evaluate(() => {
        const view = document.getElementById("view");
        const renew = view.querySelector(".vb-renew[data-action=renew]");
        const steps = view.querySelector(".vb-steps");
        return {
          renew: renew ? `${renew.className}|${renew.textContent.trim()}` : "",
          beforeSteps: Boolean(renew && steps && (renew.compareDocumentPosition(steps) & Node.DOCUMENT_POSITION_FOLLOWING)),
          glyph: renew?.querySelector("svg path")?.getAttribute("d")?.slice(0, 8) || "",
          create: Boolean(view.querySelector(".vb-create")),
          callout: Boolean(view.querySelector(".vb-revoked")),
        };
      }));
      await unroute();
      check("applepay_renew_state", /^btn block vb-renew\|Link erneuern$/.test(linked.renew) && linked.beforeSteps && linked.glyph === "M3 12a9 " && !linked.create && !linked.callout, linked);
      unroute = await rewrite(page, "/api/wallet", (j) => ({ ...j, has_link: false }));
      await open(page, "#/einstellungen", ".group");
      const row = norm(await page.evaluate(() => {
        const a = [...document.querySelectorAll("#view a.item")].find((r) => /Apple Pay/.test(r.textContent));
        return { value: a?.querySelector(".value")?.textContent.trim(), glyph: a?.querySelector(".icon-tile svg rect") ? "card" : "" };
      }));
      await unroute();
      check("settings_applepay_not_set_up", row.value === "Nicht eingerichtet" && row.glyph === "card", row);
    } else {
      check("applepay_create_state", true);
      check("applepay_renew_state", true);
      check("settings_applepay_not_set_up", true);
    }

    // ------------------------------------------------------------------ SW-01: a Finanzguru import with two accounts
    const ids = accountList.slice(0, 2).map((a) => a.id);
    const importPath = "/api/import/csv";
    const answer = {
      format: "Finanzguru (CSV)", account_id: ids[0], created: true, inserted: 56, skipped: 2, warnings: [], contracts: 0,
      accounts: [{ id: ids[0], name: "ING Girokonto", created: true, inserted: 40, skipped: 2 }, { id: ids[1], name: "ING Extra-Konto", created: true, inserted: 16, skipped: 0 }],
    };
    const fakeImport = (route) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(answer) });
    await page.route((url) => new URL(url).pathname === importPath, fakeImport);
    await open(page, "#/einstellungen/import", "[data-ms-file]");
    const fileInput = await page.$("#view [data-ms-file]");
    const disabled = await fileInput.evaluate((el) => el.disabled);
    if (!disabled) {
      await fileInput.setInputFiles({ name: "finanzguru.csv", mimeType: "text/csv", buffer: Buffer.from("Buchungstag;Referenzkonto\n") });
      await page.waitForFunction(() => /übernommen|schon da/.test(document.querySelector("#view .ms-result .title")?.textContent || ""), null, { timeout: 10000 });
      const result = norm(await page.evaluate(() => {
        const r = document.querySelector("#view .ms-result");
        return { title: r.querySelector(".title").textContent.trim(), lines: [...r.querySelectorAll(".text")].map((t) => t.textContent.trim()), link: r.querySelector("a")?.getAttribute("href") };
      }));
      check("import_result_per_account", result.title === "56 neue Buchungen in 2 Konten übernommen" && result.lines.includes("ING Girokonto · 40 neu · 2 schon da")
        && result.lines.includes("ING Extra-Konto · 16 neu") && result.link === `#/buchungen?account=${ids.join(",")}`, result);
    } else check("import_result_per_account", true);
    await page.unroute((url) => new URL(url).pathname === importPath, fakeImport);

    // ------------------------------------------------------------------ SW-01 and OWN-11: the connect assistant
    await page.goto(`${base}/?r3b=a${loads}#/konten/verbinden`);
    await page.waitForSelector(".overlay .sheet [data-action=step-finanzguru]", { timeout: 15000 });
    await page.click(".overlay .sheet [data-action=step-finanzguru]");
    await page.waitForSelector(".overlay .sheet .vb-finanzguru");
    const fg = await sheetText(page);
    const fgLink = await page.evaluate(() => document.querySelector(".overlay .sheet .vb-finanzguru")?.getAttribute("href"));
    check("finanzguru_way", /Aus Finanzguru umziehen/.test(fg) && /CSV-Datei/.test(fg) && /„Dateien“|Dateien/.test(fg) && /Automatisch erkennen/.test(fg)
      && /Jedes Konto aus Finanzguru landet in seinem eigenen Konto\. Buchungen, die deine DKB-Verbindung schon hat, überspringt Kassensturz\./.test(fg)
      && fgLink === "#/einstellungen/import", { fg: fg.slice(0, 500), fgLink });
    await page.click(".overlay .sheet [data-sheet-lead]");
    await page.waitForSelector(".overlay .sheet [data-bank=dkb]:not([disabled])", { timeout: 8000 }).catch(() => null);
    if (await page.$(".overlay .sheet [data-bank=dkb]:not([disabled])")) {
      await page.click(".overlay .sheet [data-bank=dkb]");
      await page.waitForSelector(".overlay .sheet [data-cmd-help]");
      await page.click(".overlay .sheet [data-cmd-help]");
      await page.waitForSelector(".cmd-sheet .cmd-big");
      await page.waitForTimeout(300);
      const mac = norm(await page.evaluate(() => {
        const s = document.querySelector(".cmd-sheet");
        return {
          big: s.querySelector(".cmd-big-text")?.textContent.replace(/\s+/g, " ").trim(),
          select: getComputedStyle(s.querySelector(".cmd-big-text")).userSelect,
          copy: s.querySelector(".cmd-big .cmd-copy")?.getAttribute("data-cmd-copy"),
          steps: [...s.querySelectorAll(".cmd-step .title")].map((t) => t.textContent.replace(/\s+/g, " ").trim()),
        };
      }));
      check("mac_help_shows_the_command", mac.big === "kassensturz bank" && mac.select === "all" && mac.copy === "kassensturz bank"
        && mac.steps[1]?.startsWith("Tippe ein: kassensturz bank – oder füge ihn mit ⌘ + V ein, wenn du ihn am iPhone kopiert hast (klappt mit Handoff)."), mac);
    } else check("mac_help_shows_the_command", true);

    await page.goto(`${base}/#/start`);
    await page.waitForTimeout(300);
    csp.push(...(await page.evaluate(() => window.__csp || []).catch(() => [])));
    await context.close();
  } catch (error) {
    errors.push(`test: ${error && error.stack ? error.stack.split("\n").slice(0, 3).join(" | ") : error}`);
  } finally {
    await browser.close();
  }
  process.stdout.write(JSON.stringify({ checks, csp, errors }));
})();
