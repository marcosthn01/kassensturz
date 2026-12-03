// Browser test of review round 4, web part B, in Chromium with the server's real CSP: year ranges (FR4-02), „Buchungen"
// on the account page (FR4-05), long text values (FR4-06), a plain cash withdrawal (FR4-09), the Bargeld sheet (RN4-04),
// the scoped Bilanz (RN4-02), not-found pages (FR4-11), a past Rückblick (FR4-12), the Finanzguru way (FR4-13),
// „Details" on Sicherheit (FR4-14), short sheet titles (FR4-15), the contract's Rhythmus (FR4-17), depot positions
// (FR4-18), Apple-Pay metas (FR4-19), the desktop account card (FR4-21), large text (PH-02, PH-10, PH-11), menus in
// the safe area (PH-05), the dimmed „Hinzufügen" (PH-09) and short pages under the bar (PH-13).
// Started by tests/test_web_shell.py:
//   node tests/web/browser_round4_b.cjs <port> <password>
// Prints one JSON object {checks: {name: true|"reason"}, csp: [...], errors: [...]} and exits 0.
const { chromium } = require("playwright");

const [port, password] = process.argv.slice(2);
const base = `http://localhost:${port}`;
const checks = {};
const csp = [];
const errors = [];

const norm = (value) => JSON.parse(JSON.stringify(value ?? null).replace(/[  ]/g, " ").replace(/‑/g, "-"));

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
  await page.goto(`${base}/?r4b=${loads}${hash}`);
  await ready(page, hash, selector);
  await page.keyboard.press("Shift"); // a real input keeps the server's idle lock away
}

async function rewrite(page, path, edit) {
  const matcher = (url) => new URL(url).pathname === path;
  const handler = async (route) => {
    if (route.request().method() !== "GET") return route.continue();
    const response = await route.fetch();
    const json = await response.json().catch(() => null);
    return route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify((await edit(json)) ?? json) });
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

const sheetText = (page) => page.evaluate(() => [...document.querySelectorAll(".overlay .sheet")].pop()?.innerText.replace(/\s+/g, " ") || "").then(norm);
const setFont = (page, size) => page.evaluate((size) => {
  document.documentElement.style.fontSize = size;
}, size);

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
    const accounts = (await api(page, "GET", "/api/accounts")).json || [];
    const giro = accounts.find((a) => a.type === "giro");
    const longName = accounts.find((a) => a.type === "giro" && a.name.length >= 20) || giro;
    const depot = accounts.find((a) => a.type === "depot");

    // ------------------------------------------------------------------ FR4-02: a range across the turn of the year
    const labels = norm(await page.evaluate(async () => {
      const f = await import("/lib/format.js");
      const y = Number(f.todayISO().slice(0, 4));
      return { y, cross: f.periodLabel(`${y - 1}-12-24`, `${y}-12-23`), next: f.periodLabel(`${y}-12-24`, `${y + 1}-01-23`), same: f.periodLabel(`${y}-11-27`, `${y}-12-23`) };
    }));
    check("period_label_names_both_years", labels.cross === `24. Dez. ${labels.y - 1} – 23. Dez. ${labels.y}` && labels.next === `24. Dez. ${labels.y} – 23. Jan. ${labels.y + 1}`
      && labels.same === "27. Nov. – 23. Dez.", labels);

    // ------------------------------------------------------------------ FR4-05 and FR4-06: the account page
    await open(page, `#/konten/${giro.id}`, ".kt-recent");
    const recent = norm(await page.evaluate(() => {
      const r = document.querySelector("#view .kt-recent");
      return { head: r.querySelector("h2, .section-title")?.textContent.trim(), aria: r.querySelector(".section-link")?.getAttribute("aria-label") || "", text: document.getElementById("view").innerText };
    }));
    check("konto_says_letzte_buchungen", recent.head === "Letzte Buchungen" && recent.aria === "Alle Buchungen dieses Kontos" && !/Letzte Umsätze/.test(recent.text), { head: recent.head, aria: recent.aria });
    await open(page, `#/konten/${longName.id}`, "input[name=name]");
    await page.evaluate(() => {
      const input = document.querySelector("#view input[name=name]");
      input.value = "DKB Gemeinschaftskonto für Haushalt und Urlaub";
      input.scrollIntoView({ block: "center" });
    });
    const nameRow = norm(await page.evaluate(() => {
      const input = document.querySelector("#view input[name=name]");
      const label = input.previousElementSibling;
      const style = getComputedStyle(input);
      return { overflow: style.textOverflow, nowrap: style.whiteSpace, label: label.textContent, labelCut: label.scrollWidth > label.clientWidth + 1, labelWidth: Math.round(label.getBoundingClientRect().width), long: input.scrollWidth > input.clientWidth };
    }));
    check("form_text_value_ends_in_ellipsis", nameRow.overflow === "ellipsis" && nameRow.nowrap === "nowrap" && nameRow.long && nameRow.label === "Name" && !nameRow.labelCut && nameRow.labelWidth >= 40, nameRow);

    // ------------------------------------------------------------------ FR4-09: a plain cash withdrawal names the cash book
    const categories = (await api(page, "GET", "/api/categories")).json || [];
    const withdrawal = categories.flatMap((g) => [g, ...(g.children || [])]).find((c) => c.key === "abhebung");
    const today = await page.evaluate(async () => (await import("/lib/format.js")).todayISO());
    const madeTx = (await api(page, "POST", "/api/transactions", { account_id: giro.id, amount: "50,00", date: today, counterparty: "Geldautomat", purpose: "Bargeldauszahlung", category_id: withdrawal?.id })).json?.id;
    const hintOf = async () => {
      await page.evaluate(async (id) => {
        const s = await import("/lib/shared.js");
        s.invalidateCaches();
        s.openTransaction(id);
      }, madeTx);
      await page.waitForSelector(".overlay .sheet .tx-sheet .sheet-hero", { timeout: 10000 });
      await page.waitForTimeout(400);
      const hint = norm(await page.evaluate(() => [...document.querySelectorAll(".overlay .sheet")].pop().querySelector(".sheet-hero .tx-cash-hint")?.textContent.trim() || ""));
      await closeSheet(page);
      return hint;
    };
    let cashId = null;
    try {
      const before = await hintOf();
      cashId = (await api(page, "POST", "/api/accounts", { name: "Bargeld", type: "cash" })).json?.id;
      const after = await hintOf();
      check("withdrawal_sheet_names_the_cash_book", before === "Zählt als Ausgabe. Mit einem Bargeld-Konto füllt eine Abhebung dein Bargeld auf – anlegen unter Konten › Verbinden." && after === "", { before, after });
    } finally {
      if (madeTx) await api(page, "DELETE", `/api/transactions/${madeTx}`);
      if (cashId) await api(page, "DELETE", `/api/accounts/${cashId}`);
    }

    // ------------------------------------------------------------------ RN4-04 and FR4-13: the Verbinden sheet
    await page.goto(`${base}/?r4b=v${loads}#/konten/verbinden`);
    await page.waitForSelector(".overlay .sheet [data-action=step-finanzguru]", { timeout: 15000 });
    await page.waitForTimeout(400);
    await page.evaluate(() => [...document.querySelectorAll(".overlay .sheet .item")].find((i) => /^Bargeld/.test(i.textContent.trim()))?.click());
    await page.waitForSelector(".overlay .sheet [data-cash]", { timeout: 8000 });
    await page.waitForTimeout(400);
    const cashSheet = await sheetText(page);
    check("cash_sheet_waits_for_the_bank", /sie füllen dein Bargeld auf, sobald deine Bank sie bucht\. Zähl darum Geld aus einer Abhebung, die noch nicht unter Buchungen steht, hier nicht mit\. Trag deine Bargeld-Ausgaben hier ein\./.test(cashSheet), cashSheet.slice(-400));
    await page.goto(`${base}/?r4b=f${loads}#/konten/verbinden`);
    await page.waitForSelector(".overlay .sheet [data-action=step-finanzguru]", { timeout: 15000 });
    await page.click(".overlay .sheet [data-action=step-finanzguru]");
    await page.waitForSelector(".overlay .sheet .vb-finanzguru");
    await page.waitForTimeout(300);
    const fg = await sheetText(page);
    const fgButton = norm(await page.evaluate(() => ({ text: document.querySelector(".overlay .sheet .vb-finanzguru").textContent.trim(), href: document.querySelector(".overlay .sheet .vb-finanzguru").getAttribute("href") })));
    await open(page, "#/einstellungen/import", "[data-action=ms-guide]");
    await page.click("#view [data-action=ms-guide]");
    await page.waitForTimeout(600);
    const guide = await sheetText(page);
    await closeSheet(page);
    check("finanzguru_button_leads_to_the_import", fgButton.text === "Weiter zum Import" && fgButton.href === "#/einstellungen/import" && !/Datei wählen“, dann/.test(fg)
      && /Tippe unten auf „Weiter zum Import“, dort auf „CSV-Datei wählen“/.test(fg)
      && /Finanzguru 1 In der Finanzguru-App deine Buchungen als CSV-Datei exportieren\./.test(guide) && /„Automatisch erkennen“ lassen – jedes Konto landet in seinem eigenen Konto\./.test(guide), { fgButton, fg: fg.slice(0, 400), guide: guide.slice(0, 700) });

    // ------------------------------------------------------------------ RN4-02: the scoped Bilanz never says „davon"
    await open(page, `#/ausgaben?accounts=${giro.id}`, ".tile");
    const scoped = norm(await page.evaluate(() => [...document.querySelectorAll("#view .tile")].map((t) => t.innerText.replace(/\s+/g, " ").trim())));
    const bilanz = scoped.find((t) => /^Bilanz/.test(t)) || "";
    const tileSource = await page.evaluate(async () => (await (await fetch("/pages/analyse.js")).text()).includes("!scoped && saved <= left ? `davon"));
    check("scoped_bilanz_never_davon", Boolean(bilanz) && !/davon/.test(bilanz) && tileSource, { scoped });

    // ------------------------------------------------------------------ FR4-11: not found at one height
    const contracts = (await api(page, "GET", "/api/contracts")).json;
    const contractList = Array.isArray(contracts) ? contracts : contracts?.items || [];
    const found = {};
    for (const hash of ["#/vertraege/99999", "#/ausgaben/kategorie/99999", "#/konten/99999", "#/konten/ziel/99999"]) {
      await open(page, hash, ".empty");
      found[hash] = norm(await page.evaluate(() => {
        const tb = document.querySelector("#view .titlebar");
        return { top: Math.round(document.querySelector("#view .empty").getBoundingClientRect().top), title: document.querySelector("#view .empty h2, #view .empty h3")?.textContent, bar: Math.round(tb?.getBoundingClientRect().height ?? -1) };
      }));
    }
    const tops = Object.values(found).map((f) => f.top);
    check("not_found_one_height", new Set(tops).size === 1 && Object.values(found).every((f) => f.bar <= 1 && /nicht gefunden$/.test(f.title || "")), found);

    // ------------------------------------------------------------------ FR4-12: a past month has no Rückblick
    await open(page, "#/ausgaben/rueckblick/2019-01", ".empty");
    const past = norm(await page.evaluate(() => document.querySelector("#view .empty").innerText.replace(/\s+/g, " ")));
    const nextYear = Number(today.slice(0, 4)) + 1;
    await open(page, `#/ausgaben/rueckblick/${nextYear}-01`, ".empty");
    const future = norm(await page.evaluate(() => document.querySelector("#view .empty").innerText.replace(/\s+/g, " ")));
    check("review_past_month_has_none", /^Kein Rückblick Für Januar 2019 hat Kassensturz keine Buchungen\./.test(past) && /^Noch kein Rückblick .*gibt es noch keine Daten\./.test(future), { past, future });

    // ------------------------------------------------------------------ FR4-14: „Details" is a disclosure
    const unroute = await rewrite(page, "/api/security/status", (j) => ({ ...j, checks: (j?.checks || []).map((c, i) => (i === 0 ? { ...c, status: "warn", details: "Mehr dazu, was das heißt." } : c)) }));
    await open(page, "#/einstellungen/sicherheit", "[data-ms-details]");
    const readDetails = () => page.evaluate(() => {
      const b = document.querySelector("#view [data-ms-details]");
      const svg = b.querySelector("svg");
      const word = document.createRange();
      word.selectNodeContents(b.firstChild);
      return { text: b.textContent.trim(), chevron: Boolean(svg), gap: svg ? Math.round(svg.getBoundingClientRect().left - word.getBoundingClientRect().right) : -1, after: getComputedStyle(b, "::after").content, expanded: b.getAttribute("aria-expanded"), turn: svg ? getComputedStyle(svg).transform : "" };
    });
    const closed = await readDetails();
    await page.click("#view [data-ms-details]");
    await page.waitForTimeout(500);
    const opened = await readDetails();
    await unroute();
    check("security_details_disclosure", closed.text === "Details" && closed.chevron && Math.abs(closed.gap - 4) <= 1 && closed.after === "none" && closed.expanded === "false"
      && opened.expanded === "true" && /matrix\(-1, 0, 0, -1/.test(opened.turn), { closed, opened });

    // ------------------------------------------------------------------ FR4-15: short sheet titles, centred footnotes
    const goals = (await api(page, "GET", "/api/goals")).json;
    let goalSheet = null;
    for (const g of (Array.isArray(goals) ? goals : goals?.items || []).filter((x) => !x.account_id)) {
      await open(page, `#/konten/ziel/${g.id}`, ".kt-goal-head, .hero, .empty, h1");
      if (!(await page.$("#view [data-kt-amount]"))) continue;
      await page.click("#view [data-kt-amount]");
      await page.waitForSelector(".overlay .sheet [data-kt-saved]", { timeout: 8000 });
      await page.waitForTimeout(500);
      goalSheet = norm(await page.evaluate(() => {
        const s = [...document.querySelectorAll(".overlay .sheet")].pop();
        const t = s.querySelector(".sheet-title");
        return { title: t.textContent.trim(), lines: Math.round(t.getBoundingClientRect().height / parseFloat(getComputedStyle(t).lineHeight)), foot: getComputedStyle(s.querySelector("[data-kt-saved-text]")).textAlign };
      }));
      await closeSheet(page);
      break;
    }
    const amountContract = [];
    for (const c of contractList.slice(0, 40)) {
      const d = (await api(page, "GET", `/api/contracts/${c.id}`)).json || {};
      if (d.amount_auto && d.interval_auto === "monthly" && !d.manual && (d.bookings || []).length >= 3) amountContract.push(d);
      if (amountContract.length) break;
    }
    const monthly = amountContract[0];
    let amountFoot = null;
    if (monthly) {
      await open(page, `#/vertraege/${monthly.id}`, "[data-action=vt-amount]");
      await page.click("#view [data-action=vt-amount]");
      await page.waitForSelector(".overlay .sheet .vt-amount-foot", { timeout: 8000 });
      await page.waitForTimeout(400);
      amountFoot = await page.evaluate(() => getComputedStyle(document.querySelector(".overlay .sheet .vt-amount-foot")).textAlign);
      await closeSheet(page);
    }
    check("short_sheet_titles_centred_feet", goalSheet?.title === "Gespart" && goalSheet.lines === 1 && goalSheet.foot === "center" && amountFoot === "center", { goalSheet, amountFoot });

    // ------------------------------------------------------------------ FR4-17: Rhythmus with „Rückgängig" and a word when it does not fit
    let rhythm = { missing: true };
    if (monthly) {
      const pick = async (label) => {
        await page.click("#view [data-action=vt-interval]");
        await page.waitForSelector(".popover.is-open .menu-item", { timeout: 5000 });
        await page.evaluate((label) => [...document.querySelectorAll(".popover .menu-item")].find((b) => b.textContent.trim() === label)?.click(), label);
        await page.waitForTimeout(1300);
      };
      const read = () => page.evaluate(() => ({
        value: document.querySelector("#view [data-action=vt-interval] .form-value")?.textContent.trim(),
        note: document.querySelector("#view [data-vt-rhythm-note]")?.textContent.trim() || "",
        undo: [...document.querySelectorAll(".toast")].some((t) => /Gespeichert\./.test(t.textContent) && /Rückgängig/.test(t.textContent)),
      })).then(norm);
      await open(page, `#/vertraege/${monthly.id}`, "[data-action=vt-interval]");
      const start = await read();
      await pick("vierteljährlich");
      const quarterly = await read();
      await page.evaluate(() => [...document.querySelectorAll(".toast button")].find((b) => /Rückgängig/.test(b.textContent))?.click());
      await page.waitForTimeout(1500);
      const undone = await read();
      const server = (await api(page, "GET", `/api/contracts/${monthly.id}`)).json || {};
      await pick("monatlich");
      const own = await read();
      await api(page, "PATCH", `/api/contracts/${monthly.id}`, { user_interval: null });
      rhythm = { start, quarterly, undone, own, user_interval: server.user_interval ?? null };
    }
    check("rhythm_undo_and_mismatch_line", !rhythm.missing && rhythm.start.note === "" && rhythm.quarterly.value === "vierteljährlich" && rhythm.quarterly.undo
      && /^Deine letzten Zahlungen kamen etwa alle \d+ Tage – „Noch frei“ rechnet jetzt vierteljährlich\.$/.test(rhythm.quarterly.note)
      && rhythm.undone.value === "monatlich" && rhythm.undone.note === "" && rhythm.user_interval === null && rhythm.own.value === "monatlich" && rhythm.own.note === "", rhythm);

    // ------------------------------------------------------------------ FR4-18: depot positions for VoiceOver and narrow lines
    if (depot) {
      await open(page, `#/konten/${depot.id}`, ".kt-position");
      const snap = norm(await page.locator("#view .kt-positions").ariaSnapshot());
      const rows = norm(await page.evaluate(() => [...document.querySelectorAll("#view .kt-position")].map((p) => ({
        name: p.querySelector(".title")?.firstChild?.textContent.trim(),
        spoken: p.querySelector(".title .sr-only")?.textContent,
        endHidden: p.querySelector(".end")?.getAttribute("aria-hidden"),
        summary: p.querySelector("summary .sr-only")?.textContent || null,
        gain: p.querySelector(".kt-gain > span")?.textContent.replace(/\s+/g, " ").trim() || "",
        groups: [...p.querySelectorAll(".kt-gain .nowrap")].length,
      }))));
      const order = rows.every((r, i) => {
        const at = snap.indexOf(`${r.name} , Wert`) >= 0 ? snap.indexOf(`${r.name} , Wert`) : snap.indexOf(`${r.name}, Wert`);
        const next = rows[i + 1] ? snap.indexOf(rows[i + 1].name) : snap.length;
        return at >= 0 && at < next;
      });
      check("depot_reads_name_value_details", rows.length > 0 && order && rows.every((r) => /^, Wert .+ €$/.test(r.spoken || "") && r.endHidden === "true"
        && (r.summary === null || r.summary === ` zu ${r.name}`) && (!r.gain || (/^[+−-]\S+ € \([+−-]?\d[^)]*%\) seit Kauf$/.test(r.gain) && r.groups === 2))), { rows, snap: snap.slice(0, 500) });
    } else check("depot_reads_name_value_details", false, "kein Depot");

    // ------------------------------------------------------------------ FR4-19: Apple-Pay metas
    const when = norm(await page.evaluate(async () => {
      const f = await import("/lib/format.js");
      const v = await import("/pages/verbindungen.js");
      const t = f.todayISO();
      const d = new Date(`${t}T12:00:00`);
      d.setDate(d.getDate() - 2);
      const two = f.isoDate(d);
      return { today: v.eventWhen(`${t}T14:32:00`), older: v.eventWhen(`${two}T09:05:00`) };
    }));
    check("wallet_meta_time_only_today", when.today === "heute, 14:32" && when.older === "vor 2 Tagen", when);

    // ------------------------------------------------------------------ PH-09: the dimmed „Hinzufügen" says so
    await open(page, "#/buchungen", ".title-actions");
    await page.click("#view .title-actions button, #view .title-actions a");
    await page.waitForSelector(".overlay .sheet [data-sheet-trail]", { timeout: 8000 });
    await page.waitForTimeout(500);
    const trailState = () => page.evaluate(() => {
      const b = [...document.querySelectorAll(".overlay .sheet")].pop().querySelector("[data-sheet-trail]");
      return { aria: b.getAttribute("aria-disabled"), dim: b.classList.contains("is-incomplete"), disabled: b.disabled, events: getComputedStyle(b).pointerEvents };
    });
    const dimmed = await trailState();
    await page.click(".overlay .sheet [data-sheet-trail]", { force: true });
    await page.waitForTimeout(400);
    const tapped = await page.evaluate(() => ({ focus: document.activeElement?.name || "", invalid: document.activeElement?.getAttribute("aria-invalid") }));
    await page.fill(".overlay .sheet input[name=amount]", "12,50");
    await page.click('.overlay .sheet [data-bk-pick="account"]');
    await page.waitForSelector(".sheet .pick-list [data-pick]");
    await page.locator(".sheet .pick-list [data-pick]").first().click();
    await page.waitForTimeout(600);
    const readyState = await trailState();
    await closeSheet(page);
    await closeSheet(page);
    check("dimmed_button_is_aria_disabled", dimmed.aria === "true" && dimmed.dim && !dimmed.disabled && dimmed.events === "auto" && tapped.focus === "amount"
      && readyState.aria === null && !readyState.dim, { dimmed, tapped, readyState });

    // ------------------------------------------------------------------ PH-13: a short page shows the compact title at its end
    await open(page, "#/ausgaben/jahr", ".large-title");
    await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
    await page.waitForTimeout(500);
    const short = await page.evaluate(() => ({ max: document.documentElement.scrollHeight - innerHeight, stuck: document.querySelector("#view [data-navbar]").classList.contains("is-stuck") }));
    await open(page, "#/buchungen", ".large-title");
    const longTop = await page.evaluate(() => document.querySelector("#view [data-navbar]").classList.contains("is-stuck"));
    await page.evaluate(() => window.scrollTo(0, 1500));
    await page.waitForTimeout(500);
    const longDown = await page.evaluate(() => document.querySelector("#view [data-navbar]").classList.contains("is-stuck"));
    check("short_page_compact_title", (short.max <= 0 || short.stuck) && !longTop && longDown, { short, longTop, longDown });

    // ------------------------------------------------------------------ PH-02, PH-10, PH-11: large text
    const wide = {};
    const priced = contractList.find((c) => (c.price_history || []).length) || contractList.find((c) => Number(c.id) === 9) || contractList[0];
    for (const hash of ["#/konten", priced ? `#/vertraege/${priced.id}` : "#/vertraege"]) {
      await open(page, hash, "h1");
      await setFont(page, "212.5%");
      await page.waitForTimeout(400);
      wide[hash] = await page.evaluate(() => document.documentElement.scrollWidth);
      await setFont(page, "");
    }
    check("large_text_no_sideways_scroll", Object.values(wide).every((w) => w <= 390), wide);
    await open(page, "#/konten", ".kt-conn");
    await setFont(page, "138%");
    await page.waitForTimeout(400);
    const status = norm(await page.evaluate(() => {
      const row = [...document.querySelectorAll("#view .item.setting")].find((r) => /Bankverbindungen/.test(r.textContent));
      const v = row?.querySelector(":scope > .value");
      const over = [...document.querySelectorAll("#view .group")].filter((g) => g.scrollWidth > g.clientWidth + 1).length;
      return { value: v?.textContent.trim() || "", cut: v ? v.scrollWidth > v.clientWidth + 1 : true, page: document.documentElement.scrollWidth, over };
    }));
    await setFont(page, "");
    check("setting_value_room_at_138", (!status.value || !status.cut) && status.page <= 390 && status.over === 0, status);
    await open(page, "#/buchungen", ".title-actions");
    await setFont(page, "212.5%");
    await page.waitForTimeout(300);
    await page.click("#view .title-actions button, #view .title-actions a");
    await page.waitForSelector(".overlay .sheet [data-sheet-trail]", { timeout: 8000 });
    await page.waitForTimeout(600);
    const head = await page.evaluate(() => {
      const s = [...document.querySelectorAll(".overlay .sheet")].pop();
      const box = (el) => {
        const r = document.createRange();
        r.selectNodeContents(el);
        const rects = [...r.getClientRects()];
        return { left: Math.min(...rects.map((x) => x.left)), right: Math.max(...rects.map((x) => x.right)), top: Math.min(...rects.map((x) => x.top)) };
      };
      const lead = box(s.querySelector(".sheet-lead .btn"));
      const trail = box(s.querySelector("[data-sheet-trail]"));
      return { stacked: s.querySelector(".sheet-head").classList.contains("stacked"), gap: Math.round(trail.left - lead.right), sameLine: Math.abs(trail.top - lead.top) < 4 };
    });
    await closeSheet(page);
    await setFont(page, "");
    check("stacked_head_keeps_a_gap", !head.sameLine || head.gap >= 6, head);

    // ------------------------------------------------------------------ PH-05: menus inside the safe area, never over their anchor
    const cdp = await context.newCDPSession(page);
    let safe = true;
    try {
      await cdp.send("Emulation.setSafeAreaInsetsOverride", { insets: { top: 47, topMax: 47, bottom: 34, bottomMax: 34, left: 0, leftMax: 0, right: 0, rightMax: 0 } });
    } catch {
      safe = false;
    }
    const menus = [];
    if (monthly) {
      await open(page, `#/vertraege/${monthly.id}`, "[data-action=vt-interval]");
      for (const block of ["center", "end"]) {
        await page.evaluate((block) => document.querySelector("#view [data-action=vt-interval]").scrollIntoView({ block }), block);
        await page.waitForTimeout(400);
        await page.evaluate(() => document.querySelector("#view [data-action=vt-interval]").click());
        await page.waitForTimeout(600);
        menus.push(await page.evaluate(() => {
          const a = document.querySelector("#view [data-action=vt-interval]").getBoundingClientRect();
          const m = document.querySelector(".popover.is-open").getBoundingClientRect();
          return { block: "", top: Math.round(m.top), bottom: Math.round(m.bottom), anchor: [Math.round(a.top), Math.round(a.bottom)], covers: m.top < a.bottom - 1 && m.bottom > a.top + 1 };
        }));
        await page.keyboard.press("Escape");
        await page.waitForTimeout(400);
      }
    }
    await cdp.send("Emulation.setSafeAreaInsetsOverride", { insets: { top: 0, topMax: 0, bottom: 0, bottomMax: 0, left: 0, leftMax: 0, right: 0, rightMax: 0 } }).catch(() => null);
    const limit = safe ? 844 - 34 - 8 : 844 - 8;
    check("menu_inside_the_safe_area", menus.length === 2 && menus.every((m) => m.bottom <= limit && m.top >= (safe ? 47 + 8 : 8) && !m.covers), { menus, limit, safe });

    // ------------------------------------------------------------------ FR4-21: the desktop card starts at the column's edge
    const desk = await browser.newContext({ viewport: { width: 1280, height: 900 }, storageState: await context.storageState() });
    await desk.addInitScript(INIT);
    const deskPage = await desk.newPage();
    deskPage.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
    await deskPage.goto(`${base}/#/konten/${giro.id}`);
    await deskPage.waitForSelector("#view .wallet-card", { timeout: 15000 });
    await deskPage.waitForTimeout(600);
    const card = await deskPage.evaluate(() => ({
      card: Math.round(document.querySelector("#view .wallet-card").getBoundingClientRect().left),
      below: [...document.querySelectorAll("#view .kt-recent .group, #view .kt-settings .group, #view .kt-balance-chart")].map((e) => Math.round(e.getBoundingClientRect().left)),
    }));
    csp.push(...(await deskPage.evaluate(() => window.__csp || []).catch(() => [])));
    await desk.close();
    check("desktop_card_left_aligned", card.below.length > 0 && card.below.every((l) => Math.abs(l - card.card) <= 1), card);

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
