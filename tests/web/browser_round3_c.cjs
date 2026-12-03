// Browser test of review round 3, second fix round (F-2): a withdrawal that went into the cash book reads like a
// transfer (SW-02), transfer rows keep their bank word at 390 px (SW-12), tips on Einstellungen › Sicherheit
// (OWN-14) and the ended Apple-Pay link (OWN-02), in Chromium with the server's real CSP.
// Started by tests/test_web_shell.py:
//   node tests/web/browser_round3_c.cjs <port> <password>
// Prints one JSON object {checks: {name: true|"reason"}, csp: [...], errors: [...]} and exits 0.
//
// The demo household has no cash account of the owner: the SW-02 block makes one (and a hand-made account with a
// withdrawal after it) through the API and removes both at the end. The tips exist only on the Mac: that block
// rewrites the answer of GET /api/security/status in the browser (page.route).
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
  await page.goto(`${base}/?r3c=${loads}${hash}`);
  await ready(page, hash, selector);
  await page.keyboard.press("Shift"); // a real input keeps the server's idle lock away
}

/** Rewrite the JSON of GET answers whose path matches exactly. */
async function rewrite(page, path, edit) {
  const matcher = (url) => new URL(url).pathname === path;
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

const sheetText = (page) => page.evaluate(() => [...document.querySelectorAll(".overlay .sheet")].pop()?.innerText.replace(/\s+/g, " ") || "").then(norm);

async function closeSheet(page) {
  await page.keyboard.press("Escape");
  await page.waitForTimeout(450);
}

/** The booking rows of the view: id, title, amount (text and class) and meta (text, cut or not). */
const rowsOf = (page) => page.evaluate(() => [...document.querySelectorAll("#view .tx-row")].map((row) => {
  const meta = row.querySelector(".body > .meta");
  const amount = row.querySelector(".end .amount");
  return {
    id: row.getAttribute("data-tx"),
    title: row.querySelector(".title")?.textContent.trim() || "",
    amount: amount?.textContent.trim() || "",
    amountClass: amount?.className || "",
    meta: meta?.textContent.replace(/\s+/g, " ").trim() || "",
    glyph: Boolean(meta?.querySelector("svg")),
    own: meta?.getAttribute("data-fit") === "whole",
    top: Math.round(row.getBoundingClientRect().top + window.scrollY),
    lines: meta ? Math.round(meta.getBoundingClientRect().height / parseFloat(getComputedStyle(meta).lineHeight || "20")) : 0,
    cut: meta ? meta.scrollWidth > meta.clientWidth + 1 : false,
  };
})).then(norm);

/** Scroll through the first `depth` px, so every day group there comes into view once and gets its metas fitted. */
async function scrollThrough(page, depth = 3000) {
  for (let y = 0; y <= depth; y += 500) {
    await page.evaluate((top) => window.scrollTo(0, top), y);
    await page.waitForTimeout(120);
  }
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.waitForTimeout(150);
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

    // ------------------------------------------------------------------ SW-02: a withdrawal into the cash book
    const categories = (await api(page, "GET", "/api/categories")).json || [];
    const withdrawal = categories.flatMap((g) => [g, ...(g.children || [])]).find((c) => c.key === "abhebung");
    const today = await page.evaluate(() => {
      const d = new Date();
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    });
    const giro = (await api(page, "POST", "/api/accounts", { name: "N26 Konto", type: "giro", balance: "500,00" })).json?.id;
    const cash = (await api(page, "POST", "/api/accounts", { name: "Bargeld", type: "cash" })).json?.id;
    const made = await api(page, "POST", "/api/transactions", {
      account_id: giro, amount: "100,00", date: today, counterparty: "N26 Geldautomat", purpose: "Bargeldauszahlung",
      category_id: withdrawal?.id,
    });
    const txId = String(made.json?.id || "");
    try {
      const item = (await api(page, "GET", `/api/transactions/${txId}`)).json || {};
      await open(page, "#/buchungen", `[data-tx="${txId}"]`);
      const all = await rowsOf(page);
      const row = all.find((r) => r.id === txId) || {};
      check("cash_book_row_reads_auf_bargeld", item.cash_book === true && row.title === "Auf Bargeld" && /\bmuted\b/.test(row.amountClass)
        && !row.amount.includes("+") && /100,00/.test(row.amount) && row.meta === "Eigene Konten · N26" && !row.cut && row.glyph, { item: { cash_book: item.cash_book, name: item.transfer_account_name }, row });

      await open(page, "#/buchungen?kind=transfer", "[data-tx]");
      const transfers = await rowsOf(page);
      const chip = norm(await page.evaluate(() => document.getElementById("view").innerText.includes("Zwischen deinen Konten")));
      await open(page, "#/buchungen?kind=expense", "[data-tx]");
      const expenses = await rowsOf(page);
      check("cash_book_under_zwischen_deinen_konten", transfers.some((r) => r.id === txId && r.title === "Auf Bargeld") && chip
        && !expenses.some((r) => r.id === txId), { transfer: transfers.filter((r) => r.id === txId), chip, inExpenses: expenses.some((r) => r.id === txId) });

      await open(page, "#/buchungen", `[data-tx="${txId}"]`);
      await page.click(`#view [data-tx="${txId}"]`);
      await page.waitForSelector(".overlay .sheet .tx-sheet .sheet-hero", { timeout: 10000 });
      await page.waitForTimeout(400);
      const sheet = norm(await page.evaluate(() => {
        const s = [...document.querySelectorAll(".overlay .sheet")].pop();
        return {
          merchant: s.querySelector(".sheet-hero .merchant")?.textContent.trim(),
          note: s.querySelector(".sheet-hero .tx-cash-note")?.textContent.trim(),
          noteUnderHero: Boolean(s.querySelector(".sheet-hero > .tx-cash-note")),
          transferOn: s.querySelector("input[name=transfer]")?.checked,
        };
      }));
      const whole = await sheetText(page);
      await closeSheet(page);
      check("cash_book_sheet_note", sheet.merchant === "Auf Bargeld" && sheet.note === "Ist in dein Bargeld-Konto gewandert – zählt nicht als Ausgabe."
        && sheet.noteUnderHero && sheet.transferOn === false && !/Als Vertrag merken/.test(whole), { sheet, whole: whole.slice(0, 300) });
    } finally {
      if (txId) await api(page, "DELETE", `/api/transactions/${txId}`);
      for (const id of [giro, cash]) if (id) await api(page, "DELETE", `/api/accounts/${id}`);
    }

    // The day sum leaves it out; without the field a row stays as it was.
    const unit = norm(await page.evaluate(async () => {
      const s = await import("/lib/shared.js");
      const { mount } = await import("/lib/dom.js");
      const box = document.createElement("div");
      document.body.append(box);
      mount(box, s.txListByDay([
        { id: 91, booking_date: "2030-01-05", amount_cents: -1000, merchant: "Bäckerei", category: "Bäckerei", status: "booked" },
        { id: 92, booking_date: "2030-01-05", amount_cents: -10000, merchant: "DKB", category: "Bargeldabhebung", status: "booked",
          cash_book: true, transfer_account_name: "Bargeld", account_name: "DKB Girokonto" },
      ], { showAccount: true }));
      const head = box.querySelector(".day-head span:last-child")?.textContent.trim();
      const moved = box.querySelector('[data-tx="92"]');
      const out = {
        head, title: moved.querySelector(".title").textContent.trim(), meta: moved.querySelector(".body > .meta").textContent.trim(),
        amount: moved.querySelector(".amount").textContent.trim(), muted: moved.querySelector(".amount").classList.contains("muted"),
      };
      mount(box, s.txRow({ id: 93, booking_date: "2024-01-05", amount_cents: -10000, merchant: "DKB", category: "Bargeldabhebung", status: "booked" }));
      out.plain = { title: box.querySelector(".title").textContent.trim(), meta: box.querySelector(".meta").textContent.trim(),
        muted: box.querySelector(".amount").classList.contains("muted"), amount: box.querySelector(".amount").textContent.trim() };
      box.remove();
      return out;
    }));
    check("cash_book_left_out_of_day_sum", unit.head === "−10,00 €" && unit.title === "Auf Bargeld" && unit.meta === "Eigene Konten · DKB"
      && unit.muted && unit.amount === "−100,00 €" && !unit.amount.includes("+"), unit);
    check("cash_book_without_field_unchanged", unit.plain.title === "DKB" && unit.plain.meta === "Bargeldabhebung" && !unit.plain.muted
      && unit.plain.amount === "−100,00 €", unit.plain);

    // ------------------------------------------------------------------ SW-12: transfer metas fit at 390 px
    const accounts = (await api(page, "GET", "/api/accounts")).json || [];
    const konto = accounts.find((a) => a.id === 1 && !a.hidden) || accounts.find((a) => a.type === "giro" && !a.hidden);
    const fits = {};
    for (const scale of ["100", "130"]) {
      const ctx = await browser.newContext({ ...PHONE, storageState: await context.storageState() });
      await ctx.addInitScript(INIT);
      if (scale === "130") {
        await ctx.addInitScript(() => {
          const add = () => {
            const style = document.createElement("style");
            style.textContent = "html { font-size: 130% !important; }";
            document.head.append(style);
          };
          if (document.head) add();
          else document.addEventListener("DOMContentLoaded", add);
        });
      }
      const p = await ctx.newPage();
      p.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
      for (const [key, hash, selector] of [["alle", "#/buchungen", "[data-tx]"], ["transfer", "#/buchungen?kind=transfer", "[data-tx]"],
        ["konto", `#/konten/${konto?.id}`, ".tx-row"]]) {
        await open(p, hash, selector);
        await scrollThrough(p);
        const rows = (await rowsOf(p)).filter((r) => r.own && r.top < 3000);
        fits[`${key}@${scale}`] = {
          count: rows.length, cut: rows.filter((r) => r.cut).map((r) => r.meta), metas: [...new Set(rows.map((r) => r.meta))].slice(0, 6),
          twoLines: rows.filter((r) => r.lines > 1).length,
        };
      }
      csp.push(...(await p.evaluate(() => window.__csp || []).catch(() => [])));
      await ctx.close();
    }
    const counted = ["alle@100", "transfer@100", "konto@100", "alle@130", "transfer@130", "konto@130"];
    check("transfer_meta_fits_390", counted.every((k) => fits[k].count > 0 && fits[k].cut.length === 0), fits);
    // At 130 % text the bank word gives way whole („Eigene Konten"); at 100 % it shows next to the usual amounts.
    check("transfer_meta_names_the_bank", fits["alle@100"].metas.some((m) => /^Eigene Konten · (DKB|TR)$/.test(m))
      && !Object.values(fits).some((f) => f.metas.some((m) => /Zwischen/.test(m))), fits);

    // ------------------------------------------------------------------ OWN-14: a tip on Einstellungen › Sicherheit
    const UPDATES = {
      id: "updates", status: "ok", title: "Updates", detail: "Seit 61 Tagen nicht nach Updates geschaut.",
      fix: "Schau am Mac nach einer neuen Version – am besten einmal im Monat.", command: "kassensturz update", details: "",
      effect: "warn", neutral: false,
    };
    const withRow = (tip) => (j) => ({ ...j, checks: [...(j?.checks || []).filter((c) => c.id !== "updates"), { ...UPDATES, tip }] });
    const readSecurity = (p) => p.evaluate(() => {
      const view = document.getElementById("view");
      const button = view.querySelector("[aria-controls=ms-oks]");
      if (button && button.getAttribute("aria-expanded") !== "true") button.click();
      const rows = [...view.querySelectorAll("#ms-oks .ms-check")];
      const row = rows.find((r) => r.querySelector(".title")?.firstChild?.textContent.trim() === "Updates");
      const plain = rows.find((r) => r.querySelector(".status-dot.good"));
      const looks = [...view.querySelectorAll(".ms-block")].find((b) => /Zum Ansehen/.test(b.querySelector(".group-head, h2, h3")?.textContent || ""));
      return {
        summary: view.querySelector(".ms-summary-title")?.textContent.trim(),
        meta: button?.querySelector(".meta")?.textContent.trim(),
        first: rows[0] === row,
        dot: row?.querySelector(".status-dot")?.className, dotText: row?.querySelector(".status-dot")?.textContent.trim(),
        word: row?.querySelector(".sr-only")?.textContent.trim(),
        fix: row?.querySelector(".ms-fix")?.textContent.replace(/\s+/g, " ").trim(),
        command: row?.querySelector(".cmd-text")?.textContent.replace(/\s+/g, " ").trim(),
        copy: row?.querySelector(".cmd-copy")?.getAttribute("data-cmd-copy"),
        inLooks: Boolean(looks && [...looks.querySelectorAll(".ms-check .title")].some((t) => /Updates/.test(t.textContent))),
        plain: plain ? { word: plain.querySelector(".sr-only")?.textContent.trim(), fix: Boolean(plain.querySelector(".ms-fix")), cmd: Boolean(plain.querySelector(".cmd-text")) } : null,
        cut: row ? [...row.querySelectorAll(".ms-fix, .title, .cmd-text")].filter((el) => el.scrollWidth > el.clientWidth + 1).length : -1,
      };
    }).then(norm);
    let unroute = await rewrite(page, "/api/security/status", withRow(true));
    await open(page, "#/einstellungen/sicherheit", ".ms-summary");
    await page.waitForTimeout(400);
    const tipShown = await readSecurity(page);
    await unroute();
    unroute = await rewrite(page, "/api/security/status", withRow(false));
    await open(page, "#/einstellungen/sicherheit", ".ms-summary");
    await page.waitForTimeout(400);
    const tipOff = await readSecurity(page);
    await unroute();
    unroute = await rewrite(page, "/api/security/status", (j) => ({ ...j, checks: [...(j?.checks || []).filter((c) => c.id !== "updates"), UPDATES] }));
    await open(page, "#/einstellungen/sicherheit", ".ms-summary");
    await page.waitForTimeout(400);
    const tipMissing = await readSecurity(page);
    await unroute();
    check("tip_row_shows_info_tipp_fix_command", /ms-dot-tip/.test(tipShown.dot || "") && tipShown.dotText === "i" && tipShown.word === ": Tipp"
      && tipShown.fix === `Tipp: ${UPDATES.fix}` && tipShown.command === "kassensturz update" && tipShown.copy === "kassensturz update"
      && tipShown.first && !tipShown.inLooks && tipShown.cut === 0 && / · 1 Tipp$/.test(tipShown.meta || ""), tipShown);
    check("tip_count_unchanged", tipShown.summary === tipOff.summary && tipShown.meta === `${tipOff.meta} · 1 Tipp` && !tipOff.inLooks, { tipShown, tipOff });
    check("tip_without_field_keeps_the_row", /\bgood\b/.test(tipMissing.dot || "") && tipMissing.word === ": In Ordnung" && !tipMissing.fix && !tipMissing.command
      && /\bgood\b/.test(tipOff.dot || "") && !tipOff.fix && tipShown.plain?.word === ": In Ordnung" && !tipShown.plain?.fix && !tipShown.plain?.cmd, { tipMissing, tipOff });

    // ------------------------------------------------------------------ OWN-02 and OWN-17: the ended link, one name
    await open(page, "#/einstellungen/sicherheit", "[data-action=ms-everywhere]");
    await page.click("#view [data-action=ms-everywhere]");
    await page.waitForSelector(".overlay .sheet input[name=rotate]", { timeout: 8000 });
    await page.waitForTimeout(400);
    const everywhere = norm(await page.evaluate(() => {
      const s = [...document.querySelectorAll(".overlay .sheet")].pop();
      const input = s.querySelector("input[name=rotate]");
      const row = input.closest(".item, .form-row, label");
      return { text: row?.innerText.replace(/\s+/g, " ").trim(), checked: input.checked, whole: s.innerText.replace(/\s+/g, " ") };
    }));
    await closeSheet(page);
    const steps = norm(await page.evaluate(async () => {
      const { emergencyStepItems } = await import("/app.js");
      return [emergencyStepItems({ wallet: "rotated" })[0]?.text, emergencyStepItems({ wallet: "failed" })[0]?.text];
    }));
    check("everywhere_switch_ends_the_link", /Apple-Pay-Link beenden/.test(everywhere.text) && everywhere.checked
      && /Der alte Link im Kurzbefehl funktioniert dann nicht mehr\. Einen neuen erstellst du unter Apple Pay mit „Link erstellen“\./.test(everywhere.text)
      && !/erneuer/.test(everywhere.whole), everywhere);
    check("emergency_says_the_link_ended", steps[0] === "Apple-Pay-Link beendet (der alte funktioniert nicht mehr)" && steps[1] === "Apple-Pay-Link ließ sich nicht beenden", steps);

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
