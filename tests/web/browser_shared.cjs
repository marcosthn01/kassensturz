// Browser test of the shared shell pieces in Chromium with the server's real CSP:
//   1. page lifetime: with view transitions on, exactly the previous page's cleanup runs exactly once
//      when its view leaves (sequential tab switches, fast double taps, a page shown before its render
//      finished, skipped transitions, no transitions, refresh, wipe);
//   2. a menu() popover opened inside a sheet lies above the topmost sheet and below toasts;
//   3. sheets: a 44 × 44 grabber that leaves the lead/trail buttons alone, a long title that wraps (never „…")
//      and never runs into the buttons (also at 130 % text);
//   4. dom.js / charts.js / shared.js helpers: searchField target, copyText result, removable chips,
//      lazy „Als Tabelle", attention rows, booking rows and the receipts in the booking sheet.
// Started by tests/test_web_shell.py:  node tests/web/browser_shared.cjs <port> <password>
// Prints one JSON object {checks: {name: true|"reason"}, csp: [...], errors: [...]} and exits 0.
const { chromium } = require("playwright");

const [port, password] = process.argv.slice(2);
const base = `http://localhost:${port}`;
const checks = {};
const csp = [];
const errors = [];

const DEBUG = Boolean(process.env.KS_DEBUG);
function check(name, ok, detail = "") {
  if (DEBUG) process.stderr.write(`${name}: ${ok ? "ok" : detail}\n`);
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
  // Count view transitions; optionally skip each one right after it started.
  window.__ks = { log: [], delay: {}, vt: 0, skip: false, clicks: [] };
  const proto = Document.prototype;
  const original = proto.startViewTransition;
  if (typeof original === "function") {
    proto.startViewTransition = function startViewTransition(callback) {
      window.__ks.vt += 1;
      const transition = original.call(this, callback);
      if (window.__ks.skip) transition.skipTransition();
      return transition;
    };
    window.__ks.restoreVT = () => (proto.startViewTransition = original);
  }
};

// A stand-in page module: logs render, ready and cleanup (with where its view is at that moment).
const fakePage = (name) => `export const shell = 2;
let n = 0;
export async function render(view) {
  const k = window.__ks;
  const id = "${name}#" + (++n);
  k.log.push("render " + id);
  view.dataset.fake = id;
  const h = document.createElement("h1");
  h.textContent = id;
  h.style.minHeight = "60px";
  view.append(h);
  const delay = k.delay["${name}"] || 0;
  if (delay) await new Promise((resolve) => setTimeout(resolve, delay));
  k.log.push("ready " + id);
  const onClick = () => k.clicks.push(id);
  view.addEventListener("click", onClick);
  return () => {
    const where = view.isConnected ? (view.id === "view" ? "on-screen" : "pending") : "gone";
    k.log.push("cleanup " + id + " " + where);
    view.removeEventListener("click", onClick);
  };
}
`;
// tab → the page module behind it (the fake ids start with the module name, e.g. „analyse#3")
const TAB_MODULE = { start: "start", buchungen: "buchungen", ausgaben: "analyse", vertraege: "vertraege", konten: "vermoegen" };
const FAKES = Object.values(TAB_MODULE);

async function newPage(browser, { fakes = false, options = {} } = {}) {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true, reducedMotion: "no-preference", ...options });
  await context.addInitScript(INIT);
  const page = await context.newPage();
  if (fakes) {
    for (const module of FAKES) {
      await page.route(`**/pages/${module}.js`, (route) => route.fulfill({ status: 200, contentType: "text/javascript; charset=utf-8", body: fakePage(module) }));
    }
  }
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

const log = (page) => page.evaluate(() => window.__ks.log.slice());

/** Every page id that rendered, with its cleanups: {id: ["gone", …]}. */
function lifetimes(entries) {
  const out = {};
  for (const line of entries) {
    const [kind, id, where] = line.split(" ");
    if (kind === "render") out[id] = out[id] || [];
    if (kind === "cleanup") (out[id] = out[id] || []).push(where);
  }
  return out;
}

/** All pages but the one on screen cleaned up exactly once, after their view had left; the shown one never. */
async function lifetimeProblems(page) {
  const entries = await log(page);
  const shown = await page.evaluate(() => document.getElementById("view")?.dataset.fake || null);
  const problems = [];
  for (const [id, cleanups] of Object.entries(lifetimes(entries))) {
    if (id === shown) {
      if (cleanups.length) problems.push(`${id} (auf dem Bildschirm) aufgeräumt: ${cleanups.join(",")}`);
    } else if (cleanups.length !== 1 || cleanups[0] !== "gone") {
      problems.push(`${id}: ${cleanups.length ? cleanups.join(",") : "nie aufgeräumt"}`);
    }
    const ready = entries.indexOf(`ready ${id}`);
    const cleaned = entries.findIndex((l) => l.startsWith(`cleanup ${id} `));
    if (cleaned >= 0 && ready >= 0 && cleaned < ready) problems.push(`${id}: aufgeräumt vor dem Ende von render`);
  }
  const pages = await page.evaluate(() => document.querySelectorAll("#main > .page").length);
  if (pages !== 1) problems.push(`${pages} Seiten in #main`);
  return { problems, shown, entries };
}

const tab = (page, key) => page.click(`.tabbar a[data-nav="${key}"]`);
const settled = (page, prefix) => page.waitForFunction((p) => {
  const view = document.getElementById("view");
  return view && view.dataset.fake && view.dataset.fake.startsWith(p) && !document.querySelector("#main > .page.is-pending")
    && !document.documentElement.dataset.nav;
}, prefix, { timeout: 8000 });

(async () => {
  const browser = await chromium.launch();
  try {
    // ------------------------------------------------------------------ 1. page lifetime
    let { context, page } = await newPage(browser, { fakes: true });
    await login(page);
    await settled(page, "start#");
    const order = ["buchungen", "ausgaben", "vertraege", "konten", "start"];
    for (let round = 0; round < 2; round += 1) {
      for (const key of order) {
        await tab(page, key);
        await settled(page, `${TAB_MODULE[key]}#`);
      }
    }
    let result = await lifetimeProblems(page);
    const vt = await page.evaluate(() => window.__ks.vt);
    check("lifetime_view_transitions_used", vt >= 8, `vt ${vt}`);
    check("lifetime_sequential_tabs", result.problems.length === 0, JSON.stringify(result));

    // the page on screen still reacts (its listener was not removed by a stray cleanup)
    await page.click("#view h1");
    const clicks = await page.evaluate(() => window.__ks.clicks.slice());
    check("lifetime_page_still_reacts", clicks.length === 1 && clicks[0] === result.shown, JSON.stringify({ clicks, shown: result.shown }));

    // fast double tap: the first page is still rendering when the second tab is tapped
    await page.evaluate(() => (window.__ks.delay.buchungen = 200));
    await tab(page, "buchungen");
    await page.waitForTimeout(40);
    await tab(page, "ausgaben");
    await settled(page, "analyse#");
    await page.waitForTimeout(400);
    result = await lifetimeProblems(page);
    check("lifetime_double_tap_before_render", result.problems.length === 0, JSON.stringify(result));

    // a slow page is put on screen by the 300 ms timer, then the next tab wins before its render ends
    await page.evaluate(() => (window.__ks.delay.vertraege = 900));
    await tab(page, "vertraege");
    await page.waitForFunction(() => document.getElementById("view")?.dataset.fake?.startsWith("vertraege#"), null, { timeout: 5000 });
    await tab(page, "konten");
    await settled(page, "vermoegen#");
    await page.waitForTimeout(1100);
    result = await lifetimeProblems(page);
    check("lifetime_shown_before_render_finished", result.problems.length === 0, JSON.stringify(result));

    // a tap during the running transition
    await page.evaluate(() => {
      window.__ks.delay = {};
    });
    await tab(page, "start");
    await page.waitForTimeout(60);
    await tab(page, "buchungen");
    await settled(page, "buchungen#");
    await page.waitForTimeout(400);
    result = await lifetimeProblems(page);
    check("lifetime_tap_during_transition", result.problems.length === 0, JSON.stringify(result));

    // skipped transitions
    await page.evaluate(() => (window.__ks.skip = true));
    for (const key of ["ausgaben", "vertraege", "start"]) {
      await tab(page, key);
      await settled(page, `${TAB_MODULE[key]}#`);
    }
    await tab(page, "konten");
    await page.waitForTimeout(20);
    await tab(page, "buchungen");
    await settled(page, "buchungen#");
    await page.waitForTimeout(400);
    result = await lifetimeProblems(page);
    check("lifetime_skipped_transitions", result.problems.length === 0, JSON.stringify(result));

    // no view transitions at all (older Safari)
    await page.evaluate(() => {
      window.__ks.skip = false;
      Document.prototype.startViewTransition = undefined;
    });
    const before = await page.evaluate(() => window.__ks.vt);
    for (const key of ["ausgaben", "start", "vertraege"]) {
      await tab(page, key);
      await settled(page, `${TAB_MODULE[key]}#`);
    }
    await page.evaluate(() => (window.__ks.delay.start = 100));
    await tab(page, "start");
    await page.waitForTimeout(20);
    await tab(page, "konten");
    await settled(page, "vermoegen#");
    await page.waitForTimeout(300);
    result = await lifetimeProblems(page);
    check("lifetime_without_transitions", result.problems.length === 0 && (await page.evaluate(() => window.__ks.vt)) === before, JSON.stringify(result));
    await page.evaluate(() => window.__ks.restoreVT?.());

    // refresh: the old view of the same page leaves once the new one is on screen
    await page.evaluate(() => import("/app.js").then((m) => m.app.refresh()));
    await page.waitForTimeout(400);
    result = await lifetimeProblems(page);
    check("lifetime_refresh", result.problems.length === 0 && /^vermoegen#\d+$/.test(result.shown || "") && result.shown !== "vermoegen#1", JSON.stringify(result));

    // wipe (idle lock, logout): the page on screen is cleaned up once, after its view is gone
    const onScreen = result.shown;
    await page.evaluate(() => import("/lib/api.js").then((m) => m.endEpoch()));
    await page.waitForTimeout(100);
    const wiped = lifetimes(await log(page))[onScreen] || [];
    check("lifetime_wipe", wiped.length === 1 && wiped[0] === "gone", JSON.stringify({ onScreen, wiped }));
    await collectCsp(page);
    await context.close();

    // ------------------------------------------------------------------ 2.–4. shared components (real pages)
    ({ context, page } = await newPage(browser, { options: { permissions: ["clipboard-read", "clipboard-write"] } }));
    await login(page);

    // 2. popover inside a sheet: above the topmost sheet, below toasts; a real tap picks the item
    await page.evaluate(async () => {
      const dom = await import("/lib/dom.js");
      window.__s1 = dom.sheet("Erstes Blatt", dom.html`<p>Text</p>`, {});
      window.__s2 = dom.sheet("Vertrag", dom.html`<button type="button" class="btn" id="t-anchor">Rhythmus</button>`, { lead: { label: "Abbrechen" }, trail: { label: "Sichern", strong: true, action: () => {} } });
    });
    await page.waitForTimeout(600);
    await page.evaluate(async () => {
      const dom = await import("/lib/dom.js");
      window.__menu = "pending";
      dom.menu(document.getElementById("t-anchor"), [{ value: "m", label: "Monatlich" }, { value: "j", label: "Jährlich" }]).then((v) => (window.__menu = v ?? "none"));
      dom.toast("Probe");
    });
    await page.waitForSelector(".popover.is-open");
    await page.waitForTimeout(250);
    const layers = await page.evaluate(() => {
      const z = (el) => Number(getComputedStyle(el).zIndex) || 0;
      const pop = document.querySelector(".popover");
      const item = [...pop.querySelectorAll(".menu-item")].find((b) => b.textContent.includes("Jährlich"));
      const r = item.getBoundingClientRect();
      const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      return {
        pop: z(pop), sheets: [...document.querySelectorAll(".overlay")].map(z), toast: z(document.querySelector(".toast-host")),
        hitInside: Boolean(hit && pop.contains(hit)),
      };
    });
    check("popover_above_sheets", layers.hitInside && layers.pop > Math.max(...layers.sheets), JSON.stringify(layers));
    check("popover_below_toasts", layers.toast > layers.pop, JSON.stringify(layers));
    await page.click(".popover .menu-item:has-text('Jährlich')");
    await page.waitForFunction(() => window.__menu !== "pending");
    check("popover_tap_in_sheet_picks", (await page.evaluate(() => window.__menu)) === "j");

    // 3. sheet head: grabber 44 × 44 that leaves lead/trail alone, a long title wraps (never „…")
    const head = async () => page.evaluate(() => {
      const sheetEl = window.__s2.element;
      const grab = sheetEl.querySelector(".sheet-grabber");
      const g = grab.getBoundingClientRect();
      const after = getComputedStyle(grab, "::after");
      const area = { w: g.width - parseFloat(after.left) - parseFloat(after.right), h: g.height - parseFloat(after.top) - parseFloat(after.bottom) };
      const s = sheetEl.getBoundingClientRect();
      const top = g.top + parseFloat(after.top);
      const centre = (el) => {
        const r = el.getBoundingClientRect();
        return document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
      };
      const lead = sheetEl.querySelector("[data-sheet-lead]");
      const trail = sheetEl.querySelector("[data-sheet-trail]");
      const title = sheetEl.querySelector(".sheet-title");
      const t = title.getBoundingClientRect();
      const l = lead.getBoundingClientRect();
      const tr = trail.getBoundingClientRect();
      return {
        area, insideSheet: top >= s.top - 0.5,
        grabberHit: document.elementFromPoint(g.left + g.width / 2, g.top + 30) === grab,
        leadHit: lead.contains(centre(lead)), trailHit: trail.contains(centre(trail)),
        // a long title is never cut: it wraps onto more lines between lead and trail
        wraps: title.scrollWidth <= title.clientWidth + 1 && title.scrollHeight <= title.clientHeight + 1 && t.height > parseFloat(getComputedStyle(title).lineHeight) * 1.5,
        apart: t.left >= l.right - 0.5 && t.right <= tr.left + 0.5,
        // W13: when even its longest word does not fit between them, the title takes its own row under them
        stacked: sheetEl.querySelector(".sheet-head").classList.contains("stacked") && t.top >= Math.max(l.bottom, tr.bottom) - 0.5
          && t.left >= s.left && t.right <= s.right + 0.5 && title.scrollWidth <= title.clientWidth + 1,
      };
    });
    await page.evaluate(() => {
      document.querySelectorAll(".toast-host").forEach((el) => el.remove()); // the toast above would cover the sheet
      window.__s2.setTitle("Geschenke & Spenden für die ganze Familie und Freunde");
    });
    await page.waitForTimeout(200);
    let h = await head();
    check("sheet_grabber_44", h.area.w >= 44 && h.area.h >= 44 && h.insideSheet && h.grabberHit, JSON.stringify(h));
    check("sheet_grabber_leaves_buttons", h.leadHit && h.trailHit, JSON.stringify(h));
    check("sheet_long_title", h.wraps && h.apart, JSON.stringify(h));
    await page.addStyleTag({ content: "html { font-size: 130% !important; }" });
    await page.waitForTimeout(100);
    h = await head();
    check("sheet_long_title_text130", ((h.wraps && h.apart) || h.stacked) && h.leadHit && h.trailHit, JSON.stringify(h));
    await page.evaluate(() => {
      document.querySelectorAll("style").forEach((s) => s.textContent.includes("130%") && s.remove());
      window.__s2.close();
      window.__s1.close();
    });
    await page.waitForTimeout(400);

    // 4. helpers
    const helpers = await page.evaluate(async () => {
      const dom = await import("/lib/dom.js");
      const charts = await import("/lib/charts.js");
      const shared = await import("/lib/shared.js");
      const out = {};
      const box = document.createElement("div");
      box.style.cssText = "position:fixed;left:0;top:0;width:390px;padding:0 16px;";
      document.body.append(box);

      dom.mount(box, dom.searchField({ name: "q", placeholder: "Suchen" }));
      const input = box.querySelector("input");
      const label = input.closest("label");
      out.searchLabel = label ? Math.round(label.getBoundingClientRect().height) : 0;
      const clear = box.querySelector(".search-clear");
      box.querySelector(".search-wrap").classList.add("has-value");
      const ca = getComputedStyle(clear, "::after");
      out.clearArea = Math.round(clear.getBoundingClientRect().width - parseFloat(ca.left) - parseFloat(ca.right));

      dom.mount(box, dom.chips([{ label: "Lidl", value: "lidl", removable: true }], { name: "t", wrap: true }));
      const chip = box.querySelector(".chip.removable");
      const x = box.querySelector(".chip-x");
      const xa = getComputedStyle(x, "::after");
      out.chip = {
        active: chip.classList.contains("active"), bg: getComputedStyle(chip).backgroundColor, ink: getComputedStyle(chip).color,
        main: Math.round(box.querySelector(".chip-main").getBoundingClientRect().width),
        x: Math.round(x.getBoundingClientRect().width - parseFloat(xa.left) - parseFloat(xa.right)),
      };
      out.gear = [dom.gearLabel(1), dom.gearLabel(2), dom.gearLabel(0)];

      dom.mount(box, charts.tableView(["Monat", "Betrag"], [["Jan.", "1 €"], ["Feb.", "2 €"]], [1]));
      const details = box.querySelector("details");
      out.tableClosed = details.querySelectorAll("tbody tr").length;
      details.open = true;
      await new Promise((r) => setTimeout(r, 50));
      out.tableOpen = [...details.querySelectorAll("tbody tr")].map((tr) => tr.textContent.trim());

      const rows = shared.attentionRows([
        { id: 3, name: "DKB <b>x</b>", status_kind: "auth_needed", error: "Lesezugriff bei der Bank erlauben." },
        { id: 4, name: "TR", status_kind: "error", error_text: "Abruf fehlgeschlagen." },
        { id: 5, bank: "Sparkasse", status_kind: "setup" },
        { id: 6, name: "Ok", status_kind: "ok" },
        { id: "x", name: "Kaputt", status_kind: "error" },
      ]);
      dom.mount(box, rows);
      out.attention = [...box.querySelectorAll(".item")].map((item) => ({
        title: item.querySelector(".title").textContent, meta: item.querySelector(".meta")?.textContent || "",
        button: item.querySelector(".btn").textContent, href: item.querySelector(".btn").getAttribute("href"),
      }));
      out.attentionHtml = box.innerHTML.includes("<b>");

      // settings row: a long value gives way, the title stays whole
      dom.mount(box, dom.group([dom.row({ title: "Berechnung", value: "Gehaltsmonat ab dem 27. eines jeden Monats mit Puffer", href: "#/x", kind: "setting" })]));
      const st = box.querySelector(".item.setting .title");
      out.settingTitle = { cut: st.scrollWidth > st.clientWidth, value: box.querySelector(".item.setting .value").getBoundingClientRect().width };

      // line chart across a year boundary: no year but on the last label, labels never touch
      const lc = document.createElement("div");
      lc.style.width = "326px";
      box.replaceChildren(lc);
      const days = Array.from({ length: 121 }, (_, i) => {
        const d = new Date(2026, 11, 1 + i);
        return { x: `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`, y: 500000 - i * 1000 };
      });
      charts.lineChart(lc, { points: days, height: 200, axis: "right" });
      const xl = [...lc.querySelectorAll("text.tick-label.x")];
      const boxes = xl.map((t) => t.getBBox());
      out.lineLabels = { texts: xl.map((t) => t.textContent), touch: boxes.some((b, i) => i && b.x < boxes[i - 1].x + boxes[i - 1].width + 2) };

      // column chart: a tight top and the „Ø" label away from the selected value label
      const cc = document.createElement("div");
      cc.style.width = "326px";
      box.replaceChildren(cc);
      const values = [380000, 385000, 400000, 370000, 406600, 355000];
      charts.columnChart(cc, { data: values.map((v, i) => ({ label: `M${i}`, title: `Monat ${i}`, value: v })), selected: 5, average: { value: 352000 }, height: 160 });
      const val = cc.querySelector("text.value-label");
      const avg = cc.querySelector("text.mark-label");
      const vb = val.getBBox();
      const ab = avg.getBBox();
      const order = [...cc.querySelectorAll("svg > *")];
      out.columns = {
        ticks: [...cc.querySelectorAll("text.tick-label:not(.x)")].map((t) => t.textContent),
        overlap: !(ab.x + ab.width < vb.x || vb.x + vb.width < ab.x || ab.y + ab.height < vb.y || vb.y + vb.height < ab.y),
        lineUnderLabel: order.indexOf(cc.querySelector("line.avg-line")) < order.indexOf(val),
      };

      dom.mount(box, dom.html`${shared.txRow({ id: 1, merchant: "Rewe", amount_cents: -1234, emails: 2 })}${shared.txRow({ id: 2, merchant: "Umbuchung", amount_cents: 115000, is_transfer: true })}${shared.txRow({ id: 3, merchant: "Gehalt", amount_cents: 300000 })}`);
      const tx = [...box.querySelectorAll(".tx-row")];
      out.tx = tx.map((r) => ({ amount: r.querySelector(".amount").textContent, receipt: r.querySelector(".end [aria-label='Beleg vorhanden'] svg") ? "ja" : "nein" }));
      box.remove();
      return out;
    });
    check("search_field_target_44", helpers.searchLabel >= 44 && helpers.clearArea >= 44, JSON.stringify(helpers));
    check("removable_chip_calm", !helpers.chip.active && helpers.chip.main >= 44 && helpers.chip.x >= 44 && helpers.chip.bg !== helpers.chip.ink, JSON.stringify(helpers.chip));
    check("gear_label", helpers.gear[0] === "Einstellungen – 1 Bankverbindung braucht deine Aufmerksamkeit"
      && helpers.gear[1] === "Einstellungen – 2 Bankverbindungen brauchen deine Aufmerksamkeit" && helpers.gear[2] === "Einstellungen", JSON.stringify(helpers.gear));
    check("table_rows_lazy", helpers.tableClosed === 0 && helpers.tableOpen.length === 2 && helpers.tableOpen[1].startsWith("Feb."), JSON.stringify(helpers));
    const att = helpers.attention;
    check("attention_rows", att.length === 3 && !helpers.attentionHtml
      && att[0].title === "DKB <b>x</b>: Freigabe nötig" && att[0].meta === "Lesezugriff bei der Bank erlauben." && att[0].href === "#/konten/verbindungen?login=3"
      && att[1].title === "TR: Abruf fehlgeschlagen" && att[1].meta === "Abruf fehlgeschlagen."
      && att[2].title === "Sparkasse: Einrichtung fehlt" && att.every((a) => a.button === "Ansehen"), JSON.stringify(att));
    check("setting_row_title_whole", !helpers.settingTitle.cut, JSON.stringify(helpers.settingTitle));
    const lt = helpers.lineLabels.texts;
    check("line_axis_labels", lt.length >= 2 && !helpers.lineLabels.touch && lt.slice(0, -1).every((t) => !/\d{4}/.test(t)) && /2027$/.test(lt[lt.length - 1]), JSON.stringify(helpers.lineLabels));
    check("column_chart_axis_and_average", helpers.columns.ticks.includes("5.000\u00a0€") && !helpers.columns.overlap && helpers.columns.lineUnderLabel, JSON.stringify(helpers.columns));
    check("tx_rows", helpers.tx[0].receipt === "ja" && helpers.tx[1].receipt === "nein" && !helpers.tx[1].amount.includes("+")
      && helpers.tx[2].amount.startsWith("+"), JSON.stringify(helpers.tx));

    // copyText: true and the text on the clipboard; false (and an error toast, never „Kopiert.") when it fails
    const copied = await page.evaluate(async () => {
      const dom = await import("/lib/dom.js");
      document.querySelectorAll(".toast-host").forEach((el) => el.remove());
      const ok = await dom.copyText("kassensturz check");
      const text = await navigator.clipboard.readText().catch(() => null);
      const firstToast = document.querySelector(".toast-host .toast-text")?.textContent || "";
      document.querySelectorAll(".toast-host").forEach((el) => el.remove());
      const clip = navigator.clipboard.writeText;
      const exec = document.execCommand;
      navigator.clipboard.writeText = () => Promise.reject(new Error("nein"));
      document.execCommand = () => false;
      const bad = await dom.copyText("x", { message: "Kopiert." });
      navigator.clipboard.writeText = clip;
      document.execCommand = exec;
      const toasts = [...document.querySelectorAll(".toast")].map((t) => ({ text: t.textContent, error: t.classList.contains("error") }));
      return { ok, text, firstToast, bad, toasts };
    });
    check("copy_text_success", copied.ok === true && copied.text === "kassensturz check" && copied.firstToast === "Kopiert.", JSON.stringify(copied));
    check("copy_text_failure", copied.bad === false && copied.toasts.length === 1 && copied.toasts[0].error && !copied.toasts[0].text.includes("Kopiert."), JSON.stringify(copied));

    // the booking sheet shows linked receipts as third-party text under its label
    const tx = await page.evaluate(async () => {
      const list = await (await import("/lib/api.js")).api.get("/api/transactions?limit=200");
      return (list.items || []).map((t) => t.id);
    });
    let sheetInfo = null;
    await page.route(/\/api\/transactions\/\d+$/, async (route) => {
      if (route.request().method() !== "GET") return route.continue();
      const response = await route.fetch();
      const body = await response.json();
      body.emails = [{ id: 9, date: "2026-11-20", sender_domain: "amazon.de", subject_text: "Ihre Bestellung <img src=x> bei Amazon", amounts: [1234], kind: "receipt" }];
      await route.fulfill({ response, json: body });
    });
    if (tx.length) {
      await page.evaluate((id) => {
        import("/lib/shared.js").then((m) => m.openTransaction(id)); // resolves only when the sheet closes
      }, tx[0]);
      await page.waitForSelector(".tx-receipts .receipt-row");
      sheetInfo = await page.evaluate(() => {
        const group = document.querySelector(".tx-receipts");
        const row = group.querySelector(".receipt-row");
        const order = [...document.querySelectorAll(".tx-sheet > *")].map((el) => el.className.split(" ")[0]);
        return {
          head: group.querySelector(".group-head").textContent.trim(),
          label: row.querySelector(".receipt-label")?.textContent,
          subject: row.querySelector(".receipt-subject")?.textContent,
          meta: row.querySelector(".meta")?.textContent,
          img: Boolean(group.querySelector("img")),
          order,
        };
      });
    }
    check("booking_sheet_receipts", sheetInfo && sheetInfo.head === "Belege aus dem Postfach" && sheetInfo.label === "Betreff (Text des Absenders)"
      && sheetInfo.subject === "Ihre Bestellung <img src=x> bei Amazon" && !sheetInfo.img && /^E[-\u2011]Mail von amazon\.de · 20\.[ \u00a0]Nov\.([ \u00a0]2026)?$/.test(sheetInfo.meta || ""), JSON.stringify(sheetInfo));
    await collectCsp(page);
    await context.close();

    // desktop sidebar: „Automatisch" is not cut at 1360 px; settings cells at 160 % text neither
    ({ context, page } = await newPage(browser, { options: { viewport: { width: 1360, height: 900 }, isMobile: false, hasTouch: false } }));
    await login(page, "#/einstellungen");
    // W48: one menu row „Darstellung  Automatisch ⌄" (no 3-segment control that shrinks to 11 px)
    const sidebar = await page.evaluate(() => {
      const row = document.querySelector(".sidebar [data-side-theme]");
      if (!row) return null;
      const box = row.getBoundingClientRect();
      return { text: row.textContent.replace(/\s+/g, " ").trim(), cut: [...row.querySelectorAll("span")].some((s) => s.scrollWidth > s.clientWidth + 1), height: box.height,
        segments: document.querySelectorAll('.sidebar [data-seg="theme"]').length };
    });
    let options = [];
    if (sidebar) {
      await page.click(".sidebar [data-side-theme]");
      await page.waitForSelector(".popover .menu-item");
      options = await page.evaluate(() => [...document.querySelectorAll(".popover .menu-item")].map((b) => b.textContent.trim()));
      await page.keyboard.press("Escape");
    }
    check("sidebar_theme_not_cut", Boolean(sidebar) && /^Darstellung ?(Automatisch|Hell|Dunkel)$/.test(sidebar.text) && !sidebar.cut && sidebar.height >= 44
      && sidebar.segments === 0 && options.join("|") === "Automatisch|Hell|Dunkel", JSON.stringify({ sidebar, options }));
    await collectCsp(page);
    await context.close();
    ({ context, page } = await newPage(browser));
    await login(page, "#/einstellungen");
    await page.addStyleTag({ content: "html { font-size: 160% !important; }" });
    await page.waitForTimeout(200);
    // W21: „Darstellung" is one plain menu row in the „App" group, like the sidebar's.
    const cell = await page.evaluate(() => [...document.querySelectorAll('#view [data-action="ms-theme"]')].map((b) => ({
      text: b.textContent.replace(/\s+/g, " ").trim(), cut: [...b.querySelectorAll(".title, .value")].some((s) => s.scrollWidth > s.clientWidth + 1),
    })));
    check("settings_theme_not_cut_text160", cell.length === 1 && /^Darstellung ?(Automatisch|Hell|Dunkel)$/.test(cell[0].text) && !cell[0].cut, JSON.stringify(cell));
    await collectCsp(page);
    await context.close();
  } catch (error) {
    errors.push(`script: ${error && error.stack ? error.stack : error}`);
  } finally {
    await browser.close();
  }
  process.stdout.write(JSON.stringify({ checks, csp, errors }));
})();
